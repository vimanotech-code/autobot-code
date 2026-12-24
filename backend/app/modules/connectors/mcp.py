"""A small Model Context Protocol client: JSON-RPC 2.0 over Streamable HTTP or a local process's stdio.

Only what Autobot needs as a host: initialize, tools/list (with pagination), tools/call, and polite answers to
the few requests a server may send back (ping; everything else is declined)."""
from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
import os
import shutil
from typing import Any

import httpx

from .sandbox import SandboxError, SandboxPolicy, prepare_workdir, wrap

log = logging.getLogger("autobot.mcp")

PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "autobot", "version": "0.1.0"}
INIT_TIMEOUT = 60  # first start of an `npx …` server may download packages
CALL_TIMEOUT = 120
# Variables a stdio server inherits from Autobot. Everything else (AUTOBOT_SECRET_KEY, cloud credentials…) stays
# private unless the connector's own environment sets it.
INHERITED_ENV = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "SHELL", "TERM", "NVM_DIR",
                 "SYSTEMROOT", "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "USERPROFILE")


class MCPError(Exception):
    pass


def _result(msg: dict) -> Any:
    if "error" in msg:
        err = msg["error"] or {}
        raise MCPError(f"{err.get('message') or 'server error'} (code {err.get('code')})")
    return msg.get("result")


class Session:
    """Base: request ids, the handshake and the tool calls. Subclasses move the bytes."""

    def __init__(self) -> None:
        self._ids = itertools.count(1)
        self.server_info: dict = {}
        self.instructions: str = ""

    async def _request(self, method: str, params: dict | None, timeout: float) -> Any:
        raise NotImplementedError

    async def _notify(self, method: str, params: dict | None = None) -> None:
        raise NotImplementedError

    async def close(self) -> None:
        pass

    async def initialize(self) -> None:
        res = await self._request("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                                 "clientInfo": CLIENT_INFO}, INIT_TIMEOUT) or {}
        self.server_info = {**(res.get("serverInfo") or {}), "protocolVersion": res.get("protocolVersion")}
        self.instructions = res.get("instructions") or ""
        await self._notify("notifications/initialized")

    async def list_tools(self) -> list[dict]:
        tools, cursor = [], None
        for _ in range(50):  # pages; a server that never stops paginating is cut off
            res = await self._request("tools/list", {"cursor": cursor} if cursor else {}, INIT_TIMEOUT) or {}
            tools += res.get("tools") or []
            cursor = res.get("nextCursor")
            if not cursor:
                break
        return tools

    async def call_tool(self, name: str, arguments: dict) -> dict:
        return await self._request("tools/call", {"name": name, "arguments": arguments}, CALL_TIMEOUT) or {}


class HttpSession(Session):
    """Streamable HTTP transport: every message is a POST; the reply is JSON or a short SSE stream."""

    def __init__(self, http: httpx.AsyncClient, url: str, headers: dict[str, str]) -> None:
        super().__init__()
        self.http, self.url, self.headers = http, url, dict(headers)
        self.session_id: str | None = None

    def _headers(self) -> dict[str, str]:
        h = {**self.headers, "Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        if self.session_id:
            h["Mcp-Session-Id"] = self.session_id
        if self.server_info.get("protocolVersion"):
            h["MCP-Protocol-Version"] = self.server_info["protocolVersion"]
        return h

    async def _notify(self, method: str, params: dict | None = None) -> None:
        msg = {"jsonrpc": "2.0", "method": method, **({"params": params} if params else {})}
        r = await self.http.post(self.url, json=msg, headers=self._headers(), timeout=30)
        if r.status_code >= 400:
            raise MCPError(f"HTTP {r.status_code} from server")

    async def _request(self, method: str, params: dict | None, timeout: float) -> Any:
        rid = next(self._ids)
        msg = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}
        try:
            return await asyncio.wait_for(self._post(msg, rid), timeout)
        except asyncio.TimeoutError:
            raise MCPError(f"'{method}' timed out after {timeout:.0f}s") from None
        except httpx.HTTPError as exc:
            raise MCPError(f"cannot reach the server ({type(exc).__name__})") from None

    async def _post(self, msg: dict, rid: int) -> Any:
        async with self.http.stream("POST", self.url, json=msg, headers=self._headers()) as r:
            if r.status_code in (401, 403):
                raise MCPError(f"HTTP {r.status_code}: the server refused the credentials (check the headers)")
            if r.status_code == 404 and self.session_id:
                raise MCPError("the server ended the session (HTTP 404); it will reconnect on the next call")
            if r.status_code >= 400:
                body = (await r.aread()).decode(errors="replace")[:300]
                raise MCPError(f"HTTP {r.status_code}: {body}")
            if sid := r.headers.get("mcp-session-id"):
                self.session_id = sid
            if "text/event-stream" in r.headers.get("content-type", ""):
                data: list[str] = []
                async for line in r.aiter_lines():
                    if line.startswith("data:"):
                        data.append(line[5:].lstrip())
                    elif line == "" and data:
                        found = self._match("\n".join(data), rid)
                        data = []
                        if found is not None:
                            return _result(found)
                if data and (found := self._match("\n".join(data), rid)) is not None:
                    return _result(found)
                raise MCPError("the server closed the stream without a reply")
            return _result(json.loads(await r.aread()))

    @staticmethod
    def _match(payload: str, rid: int) -> dict | None:
        try:
            msg = json.loads(payload)
        except ValueError:
            return None
        for m in msg if isinstance(msg, list) else [msg]:
            if isinstance(m, dict) and m.get("id") == rid and ("result" in m or "error" in m):
                return m
        return None  # a notification or a server request: Autobot asks for nothing, so it is ignored

    async def close(self) -> None:
        if self.session_id:
            with contextlib.suppress(Exception):
                await self.http.delete(self.url, headers=self._headers(), timeout=5)


class StdioSession(Session):
    """A local server process speaking newline-delimited JSON-RPC on stdin/stdout, started inside the sandbox
    described by `policy` (see sandbox.py)."""

    def __init__(self, command: str, args: list[str], env: dict[str, str], policy: SandboxPolicy) -> None:
        super().__init__()
        self.command, self.args, self.env, self.policy = command, args, env, policy
        self.proc: asyncio.subprocess.Process | None = None
        self._pending: dict[int, asyncio.Future] = {}
        self._tasks: list[asyncio.Task] = []
        self.stderr_tail: list[str] = []
        self._write_lock = asyncio.Lock()

    async def start(self) -> None:
        env = {k: os.environ[k] for k in INHERITED_ENV if k in os.environ}
        env.update(self.env)
        # Resolve the program here: inside the sandbox a missing command would only show up as a bwrap error.
        exe = shutil.which(self.command, path=env.get("PATH"))
        if not exe:
            raise MCPError(f"command not found: {self.command}")
        try:
            argv = wrap(self.policy, [exe, *self.args])
            prepare_workdir(self.policy.workdir)
        except (SandboxError, OSError) as exc:
            raise MCPError(str(exc)) from None
        try:
            self.proc = await asyncio.create_subprocess_exec(
                *argv, env=env, cwd=str(self.policy.workdir), stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=16 * 1024 * 1024)
        except FileNotFoundError:
            raise MCPError(f"command not found: {self.command}") from None
        except OSError as exc:
            raise MCPError(f"cannot start {self.command}: {exc}") from None
        self._tasks = [asyncio.create_task(self._read_stdout()), asyncio.create_task(self._read_stderr())]

    @property
    def alive(self) -> bool:
        return bool(self.proc and self.proc.returncode is None)

    async def _send(self, msg: dict) -> None:
        if not self.alive:
            raise MCPError(self._exit_text())
        async with self._write_lock:
            self.proc.stdin.write((json.dumps(msg) + "\n").encode())
            await self.proc.stdin.drain()

    def _exit_text(self) -> str:
        tail = " | ".join(self.stderr_tail[-3:])
        code = self.proc.returncode if self.proc else None
        return f"the server process is not running (exit code {code})" + (f": {tail}" if tail else "")

    async def _notify(self, method: str, params: dict | None = None) -> None:
        await self._send({"jsonrpc": "2.0", "method": method, **({"params": params} if params else {})})

    async def _request(self, method: str, params: dict | None, timeout: float) -> Any:
        rid = next(self._ids)
        fut = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        try:
            await self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
            return _result(await asyncio.wait_for(fut, timeout))
        except asyncio.TimeoutError:
            raise MCPError(f"'{method}' timed out after {timeout:.0f}s") from None
        except (BrokenPipeError, ConnectionResetError):
            raise MCPError(self._exit_text()) from None
        finally:
            self._pending.pop(rid, None)

    async def _read_stdout(self) -> None:
        try:
            while line := await self.proc.stdout.readline():
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue  # servers sometimes print banners to stdout; not a protocol message
                for m in msg if isinstance(msg, list) else [msg]:
                    if not isinstance(m, dict):
                        continue
                    if "method" in m and "id" in m:  # a request from the server
                        reply = {"result": {}} if m["method"] == "ping" else \
                            {"error": {"code": -32601, "message": "Method not supported by this client"}}
                        with contextlib.suppress(Exception):
                            await self._send({"jsonrpc": "2.0", "id": m["id"], **reply})
                    elif (fut := self._pending.get(m.get("id"))) and not fut.done():
                        fut.set_result(m)
        except (asyncio.CancelledError, ValueError):  # ValueError: a line over the 16 MiB limit
            pass
        finally:
            await asyncio.sleep(0.05)  # let stderr finish so the error text includes the cause
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(MCPError(self._exit_text()))

    async def _read_stderr(self) -> None:
        with contextlib.suppress(asyncio.CancelledError):
            while line := await self.proc.stderr.readline():
                text = line.decode(errors="replace").rstrip()
                if text:
                    self.stderr_tail = (self.stderr_tail + [text[:300]])[-20:]

    async def close(self) -> None:
        if self.proc and self.proc.returncode is None:
            with contextlib.suppress(Exception):
                self.proc.stdin.close()
            try:
                await asyncio.wait_for(self.proc.wait(), 3)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    self.proc.terminate()
                try:
                    await asyncio.wait_for(self.proc.wait(), 3)
                except asyncio.TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        self.proc.kill()
                    await self.proc.wait()
        for t in self._tasks:
            t.cancel()


def result_text(result: dict, limit: int = 20000) -> tuple[str, bool]:
    """Flatten a tools/call result into text for the model. Returns (text, is_error)."""
    parts: list[str] = []
    for c in result.get("content") or []:
        kind = c.get("type")
        if kind == "text":
            parts.append(str(c.get("text", "")))
        elif kind == "resource":
            res = c.get("resource") or {}
            parts.append(str(res.get("text")) if res.get("text") is not None else f"[resource {res.get('uri', '')}]")
        elif kind == "resource_link":
            parts.append(f"[link {c.get('name') or ''} {c.get('uri', '')}]".replace("  ", " "))
        else:
            parts.append(f"[{kind or 'unknown'} content omitted]")
    if not parts and result.get("structuredContent") is not None:
        parts.append(json.dumps(result["structuredContent"], ensure_ascii=False))
    text = "\n".join(parts).strip() or "(the tool returned no content)"
    if len(text) > limit:
        text = text[:limit] + f"\n… [truncated, {len(text) - limit} more characters]"
    return text, bool(result.get("isError"))
