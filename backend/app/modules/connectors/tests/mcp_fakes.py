"""A configurable Streamable HTTP MCP server for tests (served through httpx.MockTransport at https://mcp.test/<name>).

Every tools/call is recorded in `calls` BEFORE `on_call` runs, so tests can tell whether a tool really executed."""
from __future__ import annotations

import asyncio
import json
from typing import Awaitable, Callable

import httpx


def tool(name: str, schema: dict | None = None, description: str = "", **extra) -> dict:
    return {"name": name, "description": description or name,
            "inputSchema": schema if schema is not None else {"type": "object", "properties": {}}, **extra}


class FakeMCP:
    def __init__(self, tools: list[dict], name: str = "srv"):
        self.tools, self.name = tools, name
        self.calls: list[tuple[str, dict]] = []
        self.metas: list[dict] = []
        self.notifications: list[dict] = []
        self.sessions = 0
        self.session_id = ""
        # on_call(name, args) -> result dict; may sleep, raise httpx errors (dropped connection) etc.
        self.on_call: Callable[[str, dict], Awaitable[dict] | dict] | None = None
        self.expire_session_once = False

    @property
    def url(self) -> str:
        return f"https://mcp.test/{self.name}"

    async def __call__(self, req: httpx.Request) -> httpx.Response:
        if req.method == "DELETE":
            return httpx.Response(200)
        msg = json.loads(req.content)
        if msg.get("method") == "initialize":
            self.sessions += 1
            self.session_id = f"s{self.sessions}"
            return httpx.Response(200, headers={"mcp-session-id": self.session_id}, json={
                "jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                              "serverInfo": {"name": self.name}}})
        if req.headers.get("mcp-session-id") != self.session_id or self.expire_session_once:
            self.expire_session_once = False
            self.session_id = "expired"
            return httpx.Response(404)  # spec: an unknown/expired session is answered with 404, request not processed
        if "id" not in msg:
            self.notifications.append(msg)
            return httpx.Response(202)
        if msg["method"] == "tools/list":
            return self._ok(msg, {"tools": self.tools})
        name, args = msg["params"]["name"], msg["params"].get("arguments") or {}
        self.calls.append((name, args))
        self.metas.append(msg["params"].get("_meta") or {})
        result = {"content": [{"type": "text", "text": f"ran {name}"}]}
        if self.on_call:
            r = self.on_call(name, args)
            result = (await r) if asyncio.iscoroutine(r) else r
        return self._ok(msg, result)

    @staticmethod
    def _ok(msg: dict, result: dict) -> httpx.Response:
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": msg["id"], "result": result})


def install(client, llm, *servers: FakeMCP) -> None:
    """Route https://mcp.test/<name> to the fake servers and everything else to the fake LLM."""
    by_path = {f"/{s.name}": s for s in servers}

    async def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "mcp.test":
            return await by_path[req.url.path](req)
        return llm(req)
    client.ctx.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))


def add(client, server: FakeMCP, name: str | None = None, **body) -> dict:
    r = client.post("/api/connectors", json={"name": name or server.name, "transport": "http", "url": server.url, **body})
    assert r.status_code == 201, r.text
    return r.json()
