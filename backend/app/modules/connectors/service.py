"""Connector sessions and the module's public API (used by chat and approvals).

Sessions stay open between calls (a stdio server is one long-lived process) and are dropped when the connector
is changed, deleted or disabled, or when Autobot stops."""
from __future__ import annotations

import asyncio
import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select

from ...kernel.context import Ctx
from .mcp import HttpSession, MCPError, Session, StdioSession, result_text
from .metadata import model_description, model_schema, schema_problem, tool_entry, tool_hash
from .models import Connector
from .sandbox import policy_for
from .validation import argument_errors

POLICIES = ("auto", "ask", "off")
# Connector names prefix the tool names the model sees, "<connector>__<tool>". A name may not contain "__" or end
# with "_", so the first "__" in a model-facing name always ends the connector part: two connectors can never
# produce the same tool name.
NAME_RE = re.compile(r"^(?!.*__)[a-z0-9][a-z0-9_-]{0,29}(?<!_)$")
TOOL_NAME_MAX = 128  # MCP: tool names are 1-128 characters
_BAD_TOOL_NAME = re.compile(r"[\x00-\x20\x7f]")
_POOL = "connectors.sessions"
_LOCKS = "connectors.locks"


@dataclass
class ToolOutcome:
    text: str
    is_error: bool
    uncertain: bool = False  # the call may or may not have run on the server (e.g. the reply was lost)


@dataclass
class ConnectorTool:
    name: str  # what the model calls, e.g. github__create_issue
    connector_id: int
    connector: str
    tool: str  # the server's own tool name
    description: str
    parameters: dict
    policy: str  # auto | ask
    config_version: int = 1
    tool_hash: str = ""
    connector_uid: str = ""
    input_schema: dict = field(default_factory=dict)  # as the server sent it: what arguments are checked against

    def argument_problem(self, arguments: object) -> str | None:
        errors = argument_errors(arguments, self.input_schema)
        return "; ".join(errors) if errors else None



def qualified_name(connector: str, tool: str) -> str:
    """The deterministic name the model sees. Providers accept ^[a-zA-Z0-9_-]{1,64}$.

    A tool name that is already safe and short is used as is. Otherwise (it had other characters, e.g. "x.y", or it
    was too long) a hash of the ORIGINAL name is appended, so "x.y" and "x_y" stay different tools."""
    safe = re.sub(r"[^a-zA-Z0-9_-]", "_", tool)
    name = f"{connector}__{safe}"
    if safe == tool and len(name) <= 64:
        return name
    digest = hashlib.sha256(tool.encode()).hexdigest()[:8]
    room = max(1, 64 - len(connector) - 2 - 9)
    return f"{connector}__{safe[:room]}_{digest}"[:64]


def tool_name_problem(tool: object) -> str | None:
    """Why a server-provided tool name is unusable, or None."""
    if not isinstance(tool, str) or not tool:
        return "the tool has no name"
    if len(tool) > TOOL_NAME_MAX:
        return f"the tool name is longer than {TOOL_NAME_MAX} characters"
    if _BAD_TOOL_NAME.search(tool):
        return "the tool name contains spaces or control characters"
    return None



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
    session.init_timeout, session.call_timeout = ctx.settings.mcp_init_timeout, ctx.settings.mcp_call_timeout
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
            c.tools, c.tool_policy = _review_changes(c, [tool_entry(t) for t in raw if isinstance(t, dict)])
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


def _review_changes(c: Connector, tools: list[dict]) -> tuple[list[dict], dict]:
    """Compare a fresh tool list with the cached one. A tool whose description, schema or annotations changed is
    flagged for review, and if it ran automatically it goes back to "ask" until the user sets its policy again."""
    previous = {t.get("name"): t for t in c.tools or []}
    policy = dict(c.tool_policy or {})
    now = datetime.now(timezone.utc).isoformat()
    for t in tools:
        t["hash"] = tool_hash(t)
        old = previous.get(t["name"])
        if old is None:
            continue  # new tool: the connector's default policy applies, as before
        if (old.get("hash") or tool_hash(old)) != t["hash"]:
            t["needs_review"], t["changed_at"] = True, now
            if policy_of(c, t["name"]) == "auto":
                policy[t["name"]] = "ask"
                t["auto_revoked"] = True
        else:
            for k in ("needs_review", "changed_at", "auto_revoked"):
                if old.get(k):
                    t[k] = old[k]
    return tools, policy


def mark_reviewed(c: Connector, names: list[str]) -> None:
    """The user set these tools' policy explicitly: that is the review of their changed metadata."""
    c.tools = [{k: v for k, v in t.items() if k not in ("needs_review", "auto_revoked")} if t.get("name") in names
               else t for t in c.tools or []]


def blocked_tools(connectors: list[Connector]) -> dict[tuple[int, str], str]:
    """(connector id, tool) -> why it may not be offered or run: an unusable name, or a model-facing name that more
    than one tool maps to. Ambiguous tools are all blocked; none of them "wins"."""
    owners: dict[str, list[tuple[int, str]]] = {}
    blocked: dict[tuple[int, str], str] = {}
    for c in connectors:
        for t in c.tools or []:
            key = (c.id, t.get("name"))
            if problem := tool_name_problem(t.get("name")) or schema_problem(t.get("input_schema")):
                blocked[key] = problem
                continue
            owners.setdefault(qualified_name(c.name, t["name"]), []).append(key)
    for name, keys in owners.items():
        if len(keys) > 1:
            for key in keys:
                blocked[key] = f"its tool name '{name}' is not unique, so it is blocked to avoid running the wrong tool"
    return blocked


async def _enabled_connectors(ctx: Ctx) -> list[Connector]:
    async with ctx.sessionmaker() as db:
        return list((await db.execute(select(Connector).where(Connector.enabled.is_(True))
                                      .order_by(Connector.id))).scalars())


def _tools_of(connectors: list[Connector]) -> list[ConnectorTool]:
    blocked = blocked_tools(connectors)
    out: list[ConnectorTool] = []
    for c in connectors:
        for t in c.tools or []:
            if (c.id, t.get("name")) in blocked:
                continue
            pol = policy_of(c, t["name"])  # the policy of this exact connector/tool pair
            if pol == "off":
                continue
            out.append(ConnectorTool(qualified_name(c.name, t["name"]), c.id, c.name, t["name"],
                                     model_description(c.name, t, pol), model_schema(t.get("input_schema")), pol,
                                     c.config_version or 1, tool_hash(t), c.uid or "", t.get("input_schema") or {}))
    return out


async def available_tools(ctx: Ctx) -> list[ConnectorTool]:
    """Tools of enabled connectors whose policy is not 'off' and whose name is valid and unique."""
    return _tools_of(await _enabled_connectors(ctx))


async def find_tool(ctx: Ctx, name: str) -> ConnectorTool | None:
    """Resolve a model-facing name to exactly one connector/tool binding. Names are unique among offered tools
    (blocked_tools removes duplicates), but a second match is still treated as "no tool", never as the first."""
    matches = [t for t in await available_tools(ctx) if t.name == name]
    return matches[0] if len(matches) == 1 else None


async def recheck_approval(ctx: Ctx, payload: dict) -> str | None:
    """Authorize an approved request again, right before it runs, against the CURRENT configuration.
    Returns why it must not run, or None. Nothing cached in the request grants permission by itself."""
    if not (await ctx.agent_settings()).get("connector_tools_enabled", True):
        return "connector tools are switched off in the assistant settings"
    if not all(payload.get(k) for k in ("config_version", "tool_hash", "connector_uid")):
        return "the request was made before approvals were re-checked; ask the assistant again"
    connectors = await _enabled_connectors(ctx)
    c = next((x for x in connectors if x.id == payload.get("connector_id") and x.uid == payload["connector_uid"]), None)
    if not c:
        async with ctx.sessionmaker() as db:
            exists = await db.get(Connector, payload.get("connector_id"))
        same = exists is not None and exists.uid == payload["connector_uid"]
        return "the connector is disabled" if same else "the connector was deleted"
    if (c.config_version or 1) != payload["config_version"]:
        return "the connector's settings (address, command or credentials) changed after the request"
    t = next((x for x in c.tools or [] if x.get("name") == payload.get("tool")), None)
    if not t:
        return "the server no longer offers this tool"
    if reason := blocked_tools(connectors).get((c.id, t["name"])):
        return f"the tool is blocked: {reason}"
    if policy_of(c, t["name"]) == "off":
        return "the tool was switched off"
    if tool_hash(t) != payload["tool_hash"]:
        return "the server changed the tool's description or parameters after the request"
    if errors := argument_errors(payload.get("arguments") or {}, t.get("input_schema") or {}):
        return "its arguments do not match the tool's current parameters (" + "; ".join(errors) + ")"
    return None


async def execute(ctx: Ctx, connector_id: int, tool: str, arguments: dict,
                  idempotency_key: str | None = None, expect_uid: str | None = None) -> ToolOutcome:
    """Run one tool at most once. A failure is retried (once, on a fresh session) only when the request certainly
    did not reach the server; if it may have run, the outcome is reported as unknown instead of retrying."""
    async with ctx.sessionmaker() as db:
        c = await db.get(Connector, connector_id)
    if not c or not c.enabled or (expect_uid is not None and c.uid != expect_uid):
        return ToolOutcome("The connector is no longer connected or is disabled.", True)
    # Last gate on every path (auto, approved, direct): the arguments must fit the tool's current schema.
    entry = next((t for t in c.tools or [] if t.get("name") == tool), None)
    if entry is None:
        return ToolOutcome(f"'{tool}' is not in the tool list of connector '{c.name}'. Nothing was run.", True)
    if errors := argument_errors(arguments, entry.get("input_schema") or {}):
        return ToolOutcome(f"The arguments do not match the parameters of '{tool}': {'; '.join(errors)}. "
                           "Nothing was run.", True)
    meta = {"io.vrik/idempotency-key": idempotency_key} if idempotency_key else None
    for attempt in (1, 2):
        try:
            s = await _session(ctx, c)  # connecting sends no tool call: always safe to retry
        except MCPError as exc:
            await drop(ctx, connector_id)
            if attempt == 2:
                return ToolOutcome(f"Connector '{c.name}' failed: {exc}", True)
            continue
        try:
            return ToolOutcome(*result_text(await s.call_tool(tool, arguments, meta)))
        except MCPError as exc:
            await drop(ctx, connector_id)
            if exc.kind == "uncertain":
                return ToolOutcome(f"Connector '{c.name}' failed and the outcome is unknown: {exc}. The request may "
                                   "have reached the server and run, so it was not retried.", True, uncertain=True)
            if exc.kind == "answered" or attempt == 2:
                return ToolOutcome(f"Connector '{c.name}' failed: {exc}", True)
    return ToolOutcome("unreachable", True)  # pragma: no cover


async def call_tool(ctx: Ctx, connector_id: int, tool: str, arguments: dict) -> tuple[str, bool]:
    """Run one tool. Returns (text, is_error). See execute() for the retry rules."""
    o = await execute(ctx, connector_id, tool, arguments)
    return o.text, o.is_error
