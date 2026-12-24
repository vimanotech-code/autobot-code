from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from ...kernel.security import AdminDep
from .models import Connector
from .service import (NAME_RE, POLICIES, blocked_tools, drop, mark_reviewed, policy_of, qualified_name, refresh,
                      secrets_of)

router = APIRouter(prefix="/api", dependencies=[AdminDep])
ENV_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
HEADER_KEY = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]+$")


class ConnectorIn(BaseModel):
    name: str = Field(min_length=1, max_length=30)
    transport: str = "http"
    url: str | None = Field(default=None, max_length=500)
    command: str | None = Field(default=None, max_length=500)
    args: list[str] = Field(default_factory=list, max_length=50)
    headers: dict[str, str] | None = None  # None = keep the saved ones
    env: dict[str, str] | None = None  # None = keep the saved ones
    enabled: bool = True
    default_policy: str = "ask"


class PolicyIn(BaseModel):
    default_policy: str | None = None
    tool_policy: dict[str, str] = Field(default_factory=dict)


def _check(body: ConnectorIn) -> None:
    if not NAME_RE.match(body.name):
        raise HTTPException(422, "Name: lowercase letters, digits, - and _ (no double __, not ending in _); it prefixes "
                                 "the tool names the model sees")
    if body.transport not in ("http", "stdio"):
        raise HTTPException(422, "transport must be http or stdio")
    if body.default_policy not in POLICIES:
        raise HTTPException(422, "default_policy must be auto, ask or off")
    if body.transport == "http" and not re.match(r"^https?://\S+$", body.url or ""):
        raise HTTPException(422, "Enter the server URL (http:// or https://)")
    if body.transport == "stdio" and not (body.command or "").strip():
        raise HTTPException(422, "Enter the command that starts the server, e.g. npx")
    for k in (body.headers or {}):
        if not HEADER_KEY.match(k):
            raise HTTPException(422, f"Invalid header name '{k}'")
    for k in (body.env or {}):
        if not ENV_KEY.match(k):
            raise HTTPException(422, f"Invalid environment variable name '{k}'")


def _out(ctx, c: Connector, blocked: dict | None = None) -> dict:
    sec = secrets_of(ctx, c)
    blocked = blocked_tools([c]) if blocked is None else blocked
    return {"id": c.id, "name": c.name, "transport": c.transport, "url": c.url, "command": c.command,
            "args": c.args or [], "header_names": sorted(sec["headers"]), "env_names": sorted(sec["env"]),
            "enabled": c.enabled, "default_policy": c.default_policy, "config_version": c.config_version or 1,
            "server_info": c.server_info or {},
            "last_error": c.last_error, "refreshed_at": c.refreshed_at.isoformat() if c.refreshed_at else None,
            "tools": [{"name": t["name"], "model_name": qualified_name(c.name, t["name"]), "title": t.get("title"),
                       "description": t.get("description", ""), "read_only": t.get("read_only", False),
                       "policy": policy_of(c, t["name"]), "blocked": blocked.get((c.id, t["name"])),
                       "needs_review": bool(t.get("needs_review")), "auto_revoked": bool(t.get("auto_revoked")),
                       "changed_at": t.get("changed_at")}
                      for t in c.tools or []]}


def _identity(ctx, c: Connector) -> tuple:
    """What the connector connects to and as whom; a change bumps config_version."""
    return (c.name, c.transport, c.url, c.command, list(c.args or []), secrets_of(ctx, c))


def _apply(ctx, c: Connector, body: ConnectorIn) -> None:
    c.name, c.transport, c.enabled, c.default_policy = body.name, body.transport, body.enabled, body.default_policy
    c.url = ((body.url or "").strip() or None) if body.transport == "http" else None
    c.command = ((body.command or "").strip() or None) if body.transport == "stdio" else None
    c.args = [a for a in body.args if a != ""] if body.transport == "stdio" else []
    sec = secrets_of(ctx, c)
    if body.headers is not None:
        sec["headers"] = {k.strip(): v for k, v in body.headers.items() if k.strip()}
    if body.env is not None:
        sec["env"] = {k.strip(): v for k, v in body.env.items() if k.strip()}
    c.secrets_enc = ctx.vault.encrypt_json(sec) if (sec["headers"] or sec["env"]) else None


@router.get("/connectors")
async def list_connectors(request: Request):
    ctx = request.app.state.ctx
    async with ctx.sessionmaker() as db:
        rows = list((await db.execute(select(Connector).order_by(Connector.id))).scalars())
    blocked = blocked_tools([c for c in rows if c.enabled])  # duplicates across connectors only matter when enabled
    return [_out(ctx, c, {**blocked_tools([c]), **blocked}) for c in rows]


@router.post("/connectors", status_code=201)
async def create_connector(body: ConnectorIn, request: Request):
    ctx = request.app.state.ctx
    _check(body)
    async with ctx.sessionmaker() as db:
        if (await db.execute(select(Connector).where(Connector.name == body.name))).scalar_one_or_none():
            raise HTTPException(409, "A connector with that name already exists")
        c = Connector(tools=[], tool_policy={}, server_info={}, config_version=1)
        _apply(ctx, c, body)
        db.add(c)
        await db.commit()
        cid = c.id
    # Connect right away so the admin sees the tools (or the error) immediately.
    return _out(ctx, await refresh(ctx, cid) if body.enabled else c)


@router.put("/connectors/{cid}")
async def update_connector(cid: int, body: ConnectorIn, request: Request):
    ctx = request.app.state.ctx
    _check(body)
    async with ctx.sessionmaker() as db:
        c = await db.get(Connector, cid)
        if not c:
            raise HTTPException(404, "Connector not found")
        clash = (await db.execute(select(Connector).where(Connector.name == body.name, Connector.id != cid))
                 ).scalar_one_or_none()
        if clash:
            raise HTTPException(409, "A connector with that name already exists")
        before = _identity(ctx, c)
        _apply(ctx, c, body)
        if _identity(ctx, c) != before:
            c.config_version = (c.config_version or 1) + 1
        await db.commit()
    await drop(ctx, cid)
    if body.enabled:
        return _out(ctx, await refresh(ctx, cid))
    async with ctx.sessionmaker() as db:
        return _out(ctx, await db.get(Connector, cid))


@router.put("/connectors/{cid}/policy")
async def set_policy(cid: int, body: PolicyIn, request: Request):
    """Change which tools run automatically, need approval or are hidden. Does not reconnect."""
    ctx = request.app.state.ctx
    if body.default_policy is not None and body.default_policy not in POLICIES:
        raise HTTPException(422, "default_policy must be auto, ask or off")
    if any(p not in POLICIES for p in body.tool_policy.values()):
        raise HTTPException(422, "each tool policy must be auto, ask or off")
    async with ctx.sessionmaker() as db:
        c = await db.get(Connector, cid)
        if not c:
            raise HTTPException(404, "Connector not found")
        if body.default_policy is not None:
            c.default_policy = body.default_policy
        c.tool_policy = {**(c.tool_policy or {}), **body.tool_policy}
        mark_reviewed(c, list(body.tool_policy))
        await db.commit()
        return _out(ctx, c)


@router.post("/connectors/{cid}/refresh")
async def refresh_connector(cid: int, request: Request):
    ctx = request.app.state.ctx
    try:
        c = await refresh(ctx, cid)
    except LookupError:
        raise HTTPException(404, "Connector not found")
    return {**_out(ctx, c), "ok": c.last_error is None}


@router.delete("/connectors/{cid}", status_code=204)
async def delete_connector(cid: int, request: Request):
    ctx = request.app.state.ctx
    await drop(ctx, cid)
    async with ctx.sessionmaker() as db:
        c = await db.get(Connector, cid)
        if not c:
            raise HTTPException(404, "Connector not found")
        await db.delete(c)
        await db.commit()
