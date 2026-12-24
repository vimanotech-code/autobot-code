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
import signal
from typing import Any

import httpx

from .sandbox import SandboxError, SandboxPolicy, prepare_workdir, wrap

log = logging.getLogger("autobot.mcp")

PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "autobot", "version": "0.1.0"}
INIT_TIMEOUT = 60  # first start of an `npx …` server may download packages
CALL_TIMEOUT = 120
MAX_MESSAGE_BYTES = 4 * 1024 * 1024  # one reply (HTTP body or stdio line); larger ones are refused
STDERR_LINES, STDERR_LINE_CHARS = 20, 300
# Variables a stdio server inherits from Autobot. Everything else (AUTOBOT_SECRET_KEY, cloud credentials…) stays
# private unless the connector's own environment sets it.
INHERITED_ENV = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "SHELL", "TERM", "NVM_DIR",
                 "SYSTEMROOT", "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "USERPROFILE")


class MCPError(Exception):
    """`kind` says whether the request can have had an effect on the server:
    not_sent  - it never reached the server (safe to retry);
    answered  - the server replied with an error (it handled the request; do not retry);
    uncertain - it may have reached the server and run (never retry a tool call automatically)."""

    def __init__(self, message: str, kind: str = "uncertain") -> None:
        super().__init__(message)
        self.kind = kind


def _result(msg: dict) -> Any:
    if "error" in msg:
        err = msg["error"] or {}
        raise MCPError(f"{err.get('message') or 'server error'} (code {err.get('code')})", "answered")
    return msg.get("result")


class Session:
    """Base: request ids, timeouts and cancellation, the handshake and the tool calls. Subclasses move the bytes."""

    def __init__(self) -> None:
        self._ids = itertools.count(1)
        self.server_info: dict = {}
        self.instructions: str = ""
        self.init_timeout: float = INIT_TIMEOUT
        self.call_timeout: float = CALL_TIMEOUT
        self.secrets: list[str] = []  # values (tokens, keys) never to show in an error message

    def redact(self, text: str) -> str:
        for v in sorted(self.secrets, key=len, reverse=True):
            if v and len(v) >= 4:
                text = text.replace(v, "••••")
        return text

    async def _exchange(self, rid: int, msg: dict) -> Any:
        """Send one request and return its result; raise MCPError (with the right kind) on failure."""
        raise NotImplementedError

    async def _notify(self, method: str, params: dict | None = None) -> None:
        raise NotImplementedError

    async def close(self) -> None:
        pass

    async def _request(self, method: str, params: dict | None, timeout: float) -> Any:
        rid = next(self._ids)
        msg = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}
        try:
            return await asyncio.wait_for(self._exchange(rid, msg), timeout)
        except asyncio.TimeoutError:
            await self._cancel(rid, "timed out")
            raise MCPError(f"'{method}' timed out after {timeout:.0f}s") from None
        except asyncio.CancelledError:  # the user pressed Stop: tell the server, without delaying the stop
            task = asyncio.ensure_future(self._cancel(rid, "cancelled by the user"))
            _BACKGROUND.add(task)
            task.add_done_callback(_BACKGROUND.discard)
            raise
        except MCPError as exc:
            exc.args = (self.redact(str(exc)),)
            raise

    async def _cancel(self, rid: int, reason: str) -> None:
        """Best effort: ask the server to stop working on a request we no longer wait for."""
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self._notify("notifications/cancelled", {"requestId": rid, "reason": reason}), 5)

    async def initialize(self) -> None:
        res = await self._request("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                                 "clientInfo": CLIENT_INFO}, self.init_timeout) or {}
        self.server_info = {**(res.get("serverInfo") or {}), "protocolVersion": res.get("protocolVersion")}
        self.instructions = res.get("instructions") or ""
        await self._notify("notifications/initialized")

    async def list_tools(self) -> list[dict]:
        tools, cursor = [], None
        for _ in range(50):  # pages; a server that never stops paginating is cut off
            res = await self._request("tools/list", {"cursor": cursor} if cursor else {}, self.init_timeout) or {}
            tools += res.get("tools") or []
            cursor = res.get("nextCursor")
            if not cursor:
                break
        return tools

    async def call_tool(self, name: str, arguments: dict, meta: dict | None = None) -> dict:
        params: dict = {"name": name, "arguments": arguments}
        if meta:
            params["_meta"] = meta  # e.g. an idempotency key; servers that do not know it ignore it
        return await self._request("tools/call", params, self.call_timeout) or {}


_BACKGROUND: set[asyncio.Task] = set()


class HttpSession(Session):
    """Streamable HTTP transport: every message is a POST; the reply is JSON or a short SSE stream."""

    def __init__(self, http: httpx.AsyncClient, url: str, headers: dict[str, str]) -> None:
        super().__init__()
        self.http, self.url, self.headers = http, url, dict(headers)
        self.session_id: str | None = None
        self.secrets = [v for v in headers.values() if v]

    def _headers(self) -> dict[str, str]:
        h = {**self.headers, "Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        if self.session_id:
            h["Mcp-Session-Id"] = self.session_id
        if self.server_info.get("protocolVersion"):
            h["MCP-Protocol-Version"] = self.server_info["protocolVersion"]
        return h

    async def _notify(self, method: str, params: dict | None = None) -> None:
        msg = {"jsonrpc": "2.0", "method": method, **({"params": params} if params else {})}
        r = await self.http.post(self.url, json=msg, headers=self._headers(), timeout=10)
        if r.status_code >= 400:
            raise MCPError(f"HTTP {r.status_code} from server")

    async def _exchange(self, rid: int, msg: dict) -> Any:
        try:
            return await self._post(msg, rid)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            raise MCPError(f"cannot reach the server ({type(exc).__name__})", "not_sent") from None
        except httpx.HTTPError as exc:  # the request may have been delivered before the connection broke
            raise MCPError(f"the connection to the server broke ({type(exc).__name__})") from None

    @staticmethod
    async def _read(r: httpx.Response, limit: int) -> bytes:
        """The body, refusing (instead of buffering) anything over `limit` bytes."""
        out = bytearray()
        async for chunk in r.aiter_bytes():
            out += chunk
            if len(out) > limit:
                raise MCPError(f"the server's reply is larger than {limit // (1024 * 1024)} MiB")
        return bytes(out)

    async def _post(self, msg: dict, rid: int) -> Any:
        async with self.http.stream("POST", self.url, json=msg, headers=self._headers()) as r:
            if r.status_code in (401, 403):
                raise MCPError(f"HTTP {r.status_code}: the server refused the credentials (check the headers)",
                               "answered")
            if r.status_code == 404 and self.session_id:  # spec: a request on an expired session is not processed
                raise MCPError("the server ended the session (HTTP 404); it will reconnect on the next call",
                               "not_sent")
            if r.status_code >= 400:
                body = bytearray()
                async for chunk in r.aiter_bytes():
                    body += chunk
                    if len(body) >= 300:
                        break
                raise MCPError(f"HTTP {r.status_code}: {bytes(body[:300]).decode(errors='replace')}",
                               "answered" if r.status_code < 500 else "uncertain")
            if sid := r.headers.get("mcp-session-id"):
                self.session_id = sid
            if "text/event-stream" not in r.headers.get("content-type", ""):
                try:
                    return _result(json.loads(await self._read(r, MAX_MESSAGE_BYTES)))
                except ValueError:
                    raise MCPError("the server sent a reply that is not valid JSON") from None
            # SSE: split lines ourselves so one endless line cannot grow without bound.
            total, buf, data = 0, bytearray(), []
            async for chunk in r.aiter_bytes():
                total += len(chunk)
                if total > MAX_MESSAGE_BYTES:
                    raise MCPError(f"the server's reply is larger than {MAX_MESSAGE_BYTES // (1024 * 1024)} MiB")
                buf += chunk
                while (i := buf.find(b"\n")) >= 0:
                    line, buf = bytes(buf[:i]).decode(errors="replace").rstrip("\r"), buf[i + 1:]
                    if line.startswith("data:"):
                        data.append(line[5:].lstrip())
                    elif line == "" and data:
                        found = self._match("\n".join(data), rid)
                        data = []
                        if found is not None:
                            return _result(found)
            tail = bytes(buf).decode(errors="replace").strip()
            if tail.startswith("data:"):
                data.append(tail[5:].lstrip())
            if data and (found := self._match("\n".join(data), rid)) is not None:
                return _result(found)
            raise MCPError("the server closed the stream without a reply")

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
    described by `policy` (see sandbox.py), as the leader of its own process group so it can be stopped with
    everything it started."""

    def __init__(self, command: str, args: list[str], env: dict[str, str], policy: SandboxPolicy) -> None:
        super().__init__()
        self.command, self.args, self.env, self.policy = command, args, env, policy
        self.proc: asyncio.subprocess.Process | None = None
        self._pending: dict[int, asyncio.Future] = {}
        self._tasks: list[asyncio.Task] = []
        self.stderr_tail: list[str] = []
        self._fatal: str | None = None
        self._write_lock = asyncio.Lock()
        self.secrets = [v for v in env.values() if v]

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
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=MAX_MESSAGE_BYTES,
                start_new_session=True)
        except FileNotFoundError:
            raise MCPError(f"command not found: {self.command}") from None
        except OSError as exc:
            raise MCPError(f"cannot start {self.command}: {exc}") from None
        self._tasks = [asyncio.create_task(self._read_stdout()), asyncio.create_task(self._read_stderr())]

    @property
    def alive(self) -> bool:
        return bool(self.proc and self.proc.returncode is None and not self._fatal)

    async def _send(self, msg: dict) -> None:
        if not self.alive:
            raise MCPError(self._exit_text(), "not_sent")
        async with self._write_lock:
            self.proc.stdin.write((json.dumps(msg) + "\n").encode())
            await self.proc.stdin.drain()

    def _exit_text(self) -> str:
        if self._fatal:
            return self._fatal
        tail = " | ".join(self.stderr_tail[-3:])
        code = self.proc.returncode if self.proc else None
        return self.redact(f"the server process is not running (exit code {code})" + (f": {tail}" if tail else ""))

    async def _notify(self, method: str, params: dict | None = None) -> None:
        await self._send({"jsonrpc": "2.0", "method": method, **({"params": params} if params else {})})

    async def _exchange(self, rid: int, msg: dict) -> Any:
        fut = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        try:
            await self._send(msg)
            return _result(await fut)
        except (BrokenPipeError, ConnectionResetError):  # the process was gone before it could read the request
            raise MCPError(self._exit_text(), "not_sent") from None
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
        except asyncio.CancelledError:
            pass
        except ValueError:  # one message over the limit: the stream cannot be trusted any more, stop the server
            self._fatal = f"the server sent a message larger than {MAX_MESSAGE_BYTES // (1024 * 1024)} MiB"
            self._kill_group(signal.SIGKILL)
        finally:
            await asyncio.sleep(0.05)  # let stderr finish so the error text includes the cause
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(MCPError(self._exit_text()))

    async def _read_stderr(self) -> None:
        """Keep the last lines of stderr for error messages, in bounded chunks (no unbounded line buffering)."""
        partial = ""
        with contextlib.suppress(asyncio.CancelledError):
            while chunk := await self.proc.stderr.read(4096):
                partial += chunk.decode(errors="replace")
                *lines, partial = partial.split("\n")
                partial = partial[-STDERR_LINE_CHARS:]
                for text in (x.rstrip() for x in lines):
                    if text:
                        self.stderr_tail = (self.stderr_tail + [self.redact(text[:STDERR_LINE_CHARS])])[-STDERR_LINES:]

    def _kill_group(self, sig: int) -> None:
        """Signal the server's own process group (it leads a new session, so its group id is its pid). Never the
        group Autobot itself is in."""
        if not self.proc:
            return
        pgid = self.proc.pid
        if pgid <= 1 or pgid == os.getpgrp():
            return
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(pgid, sig)

    async def close(self) -> None:
        if self.proc and self.proc.returncode is None:
            with contextlib.suppress(Exception):
                self.proc.stdin.close()
            try:
                await asyncio.wait_for(self.proc.wait(), 3)
            except asyncio.TimeoutError:
                self._kill_group(signal.SIGTERM)
                try:
                    await asyncio.wait_for(self.proc.wait(), 3)
                except asyncio.TimeoutError:
                    self._kill_group(signal.SIGKILL)
                    await self.proc.wait()
        self._kill_group(signal.SIGKILL)  # whatever the server started and left behind in its group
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
