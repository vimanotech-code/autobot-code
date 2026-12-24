"""Connector sessions and the module's public API (used by chat and approvals).

Sessions stay open between calls (a stdio server is one long-lived process) and are dropped when the connector
is changed, deleted or disabled, or when Autobot stops."""
from __future__ import annotations

import asyncio
import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select

from ...kernel.context import Ctx
from .mcp import HttpSession, MCPError, Session, StdioSession, result_text
from .models import Connector
from .sandbox import policy_for

POLICIES = ("auto", "ask", "off")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,29}$")
_POOL = "connectors.sessions"
_LOCKS = "connectors.locks"


@dataclass
class ConnectorTool:
    name: str  # what the model calls, e.g. github__create_issue
    connector_id: int
    connector: str
    tool: str  # the server's own tool name
    description: str
    parameters: dict
    policy: str  # auto | ask


def qualified_name(connector: str, tool: str) -> str:
    """Providers accept ^[a-zA-Z0-9_-]{1,64}$ for tool names."""
    base = re.sub(r"[^a-zA-Z0-9_-]", "_", f"{connector}__{tool}")
    if len(base) <= 64:
        return base
    return base[:55] + "_" + hashlib.sha1(base.encode()).hexdigest()[:8]


def clean_schema(schema: object) -> dict:
    """Keep tool schemas to the JSON Schema subset every provider accepts."""
    def strip(node):
        if isinstance(node, dict):
            return {k: strip(v) for k, v in node.items() if k not in ("$schema", "$id", "additionalProperties")}
        if isinstance(node, list):
            return [strip(x) for x in node]
        return node
    s = strip(schema) if isinstance(schema, dict) else {}
    s["type"] = "object"
    s.setdefault("properties", {})
    return s


def policy_of(c: Connector, tool: str) -> str:
    p = (c.tool_policy or {}).get(tool, c.default_policy)
    return p if p in POLICIES else "ask"


def secrets_of(ctx: Ctx, c: Connector) -> dict:
    s = ctx.vault.decrypt_json(c.secrets_enc) or {}
    return {"headers": dict(s.get("headers") or {}), "env": dict(s.get("env") or {})}


# ---------------- sessions ----------------
def _pool(ctx: Ctx) -> dict[int, Session]:
    return ctx.state.setdefault(_POOL, {})


def _lock(ctx: Ctx, cid: int) -> asyncio.Lock:
    return ctx.state.setdefault(_LOCKS, {}).setdefault(cid, asyncio.Lock())


async def _open(ctx: Ctx, c: Connector) -> Session:
    sec = secrets_of(ctx, c)
    if c.transport == "http":
        if not c.url:
            raise MCPError("no server URL is set")
        session: Session = HttpSession(ctx.http, c.url, sec["headers"])
    elif c.transport == "stdio":
        if not c.command:
            raise MCPError("no command is set")
        session = StdioSession(c.command, list(c.args or []), sec["env"], policy_for(ctx.settings, c.name))
        await session.start()
    else:
        raise MCPError(f"unknown transport '{c.transport}'")
    try:
        await session.initialize()
    except BaseException:
        await session.close()
        raise
    return session


async def _session(ctx: Ctx, c: Connector) -> Session:
    async with _lock(ctx, c.id):
        s = _pool(ctx).get(c.id)
        if s and isinstance(s, StdioSession) and not s.alive:
            await drop(ctx, c.id)
            s = None
        if not s:
            s = await _open(ctx, c)
            _pool(ctx)[c.id] = s
        return s


async def drop(ctx: Ctx, cid: int) -> None:
    """Close a connector's session (it reopens on next use)."""
    s = _pool(ctx).pop(cid, None)
    if s:
        await s.close()


async def close_all(ctx: Ctx) -> None:
    for cid in list(_pool(ctx)):
        await drop(ctx, cid)


# ---------------- public API ----------------
async def refresh(ctx: Ctx, cid: int) -> Connector:
    """Connect (fresh session), fetch the tool list and cache it. Errors are stored in last_error, not raised."""
    async with ctx.sessionmaker() as db:
        c = await db.get(Connector, cid)
        if not c:
            raise LookupError("Connector not found")
        await drop(ctx, cid)
        try:
            s = await _session(ctx, c)
            raw = await s.list_tools()
            c.tools = [{"name": str(t.get("name")), "title": t.get("title") or (t.get("annotations") or {}).get("title"),
                        "description": str(t.get("description") or "")[:2000],
                        "input_schema": t.get("inputSchema") or {},
                        "read_only": bool((t.get("annotations") or {}).get("readOnlyHint"))}
                       for t in raw if t.get("name")]
            c.server_info = s.server_info
            c.last_error = None
        except MCPError as exc:
            c.last_error = str(exc)[:1000]
            await drop(ctx, cid)
        except Exception as exc:  # anything unexpected is shown to the admin, never crashes the API
            c.last_error = f"{type(exc).__name__}: {exc}"[:1000]
            await drop(ctx, cid)
        c.refreshed_at = datetime.now(timezone.utc)
        await db.commit()
        await db.refresh(c)
        return c


async def available_tools(ctx: Ctx) -> list[ConnectorTool]:
    """Tools of enabled connectors whose policy is not 'off', from the cached tool lists."""
    async with ctx.sessionmaker() as db:
        rows = list((await db.execute(select(Connector).where(Connector.enabled.is_(True))
                                      .order_by(Connector.id))).scalars())
    out: list[ConnectorTool] = []
    for c in rows:
        for t in c.tools or []:
            pol = policy_of(c, t["name"])
            if pol == "off":
                continue
            desc = t.get("description") or t.get("title") or t["name"]
            out.append(ConnectorTool(qualified_name(c.name, t["name"]), c.id, c.name, t["name"],
                                     f"[{c.name} connector] {desc}"[:1024], clean_schema(t.get("input_schema")), pol))
    return out


async def find_tool(ctx: Ctx, name: str) -> ConnectorTool | None:
    return next((t for t in await available_tools(ctx) if t.name == name), None)


async def call_tool(ctx: Ctx, connector_id: int, tool: str, arguments: dict) -> tuple[str, bool]:
    """Run one tool. Returns (text, is_error). Reconnects once if the session went away."""
    async with ctx.sessionmaker() as db:
        c = await db.get(Connector, connector_id)
    if not c or not c.enabled:
        return "The connector is no longer connected or is disabled.", True
    for attempt in (1, 2):
        try:
            s = await _session(ctx, c)
            return result_text(await s.call_tool(tool, arguments))
        except MCPError as exc:
            await drop(ctx, connector_id)
            if attempt == 2 or "timed out" in str(exc):
                return f"Connector '{c.name}' failed: {exc}", True
    return "unreachable", True  # pragma: no cover
