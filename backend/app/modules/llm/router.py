from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from ...kernel.security import AdminDep, mask_hint
from .base import LLMError
from .models import Provider
from .registry import PROVIDER_KINDS, build_client

router = APIRouter(prefix="/api", dependencies=[AdminDep])


def ctx_of(request: Request):
    return request.app.state.ctx


class ProviderIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: str
    base_url: str | None = None
    api_key: str | None = None  # None = keep existing, "" = clear
    default_model: str | None = None
    enabled: bool = True
    max_connector_tools: int | None = Field(default=None, ge=0, le=128)  # None = use the assistant setting
    fallback_provider_id: int | None = None  # None = never switch to another provider
    fallback_after_seconds: int | None = Field(default=None, ge=10, le=900)  # None = runtime.DEFAULT_FALLBACK_SECONDS


SWITCH_FIELDS = ("max_connector_tools", "fallback_provider_id", "fallback_after_seconds")


async def _check_fallback(db, body: ProviderIn, pid: int | None) -> None:
    fid = body.fallback_provider_id
    if fid is None:
        return
    if fid == pid:
        raise HTTPException(422, "A provider cannot switch to itself")
    if not await db.get(Provider, fid):
        raise HTTPException(422, "The provider to switch to does not exist")


def _prov(ctx, p: Provider) -> dict:
    key = ctx.vault.decrypt(p.api_key_enc) if p.api_key_enc else None
    return {"id": p.id, "name": p.name, "kind": p.kind, "base_url": p.base_url,
            "default_model": p.default_model, "enabled": p.enabled, "max_connector_tools": p.max_connector_tools,
            "fallback_provider_id": p.fallback_provider_id, "fallback_after_seconds": p.fallback_after_seconds,
            "has_api_key": bool(key), "api_key_hint": mask_hint(key)}


@router.get("/provider-kinds")
async def provider_kinds():
    return [{"kind": k, **v} for k, v in PROVIDER_KINDS.items()]


@router.get("/providers")
async def list_providers(request: Request):
    ctx = ctx_of(request)
    async with ctx.sessionmaker() as db:
        return [_prov(ctx, p) for p in (await db.execute(select(Provider).order_by(Provider.id))).scalars()]


@router.post("/providers", status_code=201)
async def create_provider(body: ProviderIn, request: Request):
    ctx = ctx_of(request)
    if body.kind not in PROVIDER_KINDS:
        raise HTTPException(422, f"Unknown kind '{body.kind}'")
    async with ctx.sessionmaker() as db:
        if (await db.execute(select(Provider).where(Provider.name == body.name))).scalar_one_or_none():
            raise HTTPException(409, "A provider with that name already exists")
        await _check_fallback(db, body, None)
        p = Provider(name=body.name, kind=body.kind, base_url=body.base_url or None,
                     default_model=body.default_model or None, enabled=body.enabled,
                     max_connector_tools=body.max_connector_tools,
                     fallback_provider_id=body.fallback_provider_id,
                     fallback_after_seconds=body.fallback_after_seconds,
                     api_key_enc=ctx.vault.encrypt(body.api_key) if body.api_key else None)
        db.add(p)
        await db.commit()
        return _prov(ctx, p)


@router.put("/providers/{pid}")
async def update_provider(pid: int, body: ProviderIn, request: Request):
    ctx = ctx_of(request)
    async with ctx.sessionmaker() as db:
        p = await db.get(Provider, pid)
        if not p:
            raise HTTPException(404, "Provider not found")
        p.name, p.kind, p.base_url = body.name, body.kind, body.base_url or None
        p.default_model, p.enabled = body.default_model or None, body.enabled
        await _check_fallback(db, body, pid)
        for field in SWITCH_FIELDS:  # left out (e.g. an older client) = keep the saved value
            if field in body.model_fields_set:
                setattr(p, field, getattr(body, field))
        if body.api_key is not None:
            p.api_key_enc = ctx.vault.encrypt(body.api_key) if body.api_key else None
        await db.commit()
        return _prov(ctx, p)


@router.delete("/providers/{pid}", status_code=204)
async def delete_provider(pid: int, request: Request):
    async with ctx_of(request).sessionmaker() as db:
        p = await db.get(Provider, pid)
        if p:
            await db.delete(p)
            for other in (await db.execute(select(Provider).where(Provider.fallback_provider_id == pid))).scalars():
                other.fallback_provider_id = None  # nothing to switch to any more
            await db.commit()


async def _client_for(ctx, pid: int):
    async with ctx.sessionmaker() as db:
        p = await db.get(Provider, pid)
    if not p:
        raise HTTPException(404, "Provider not found")
    try:
        key = ctx.vault.decrypt(p.api_key_enc) if p.api_key_enc else None
        return build_client(ctx.http, p, key)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


class ProbeIn(BaseModel):
    kind: str
    base_url: str | None = None
    api_key: str | None = None   # blank + provider_id -> use the stored key
    provider_id: int | None = None


@router.post("/providers/probe-models")
async def probe_models(body: ProbeIn, request: Request):
    """List models for a provider config that may not be saved yet (the add/edit form)."""
    ctx = ctx_of(request)
    key = (body.api_key or "").strip() or None
    if key is None and body.provider_id:
        async with ctx.sessionmaker() as db:
            stored = await db.get(Provider, body.provider_id)
        if stored and stored.api_key_enc:
            key = ctx.vault.decrypt(stored.api_key_enc)
    spec = PROVIDER_KINDS.get(body.kind)
    if not spec:
        raise HTTPException(422, f"Unknown provider kind: {body.kind}")
    if spec["needs_key"] and not key:
        raise HTTPException(422, "Enter the API key first")
    try:
        client = build_client(ctx.http, Provider(name="probe", kind=body.kind, base_url=(body.base_url or "").strip() or None), key)
        return {"models": await asyncio.wait_for(client.list_models(), 25)}
    except asyncio.TimeoutError:
        raise HTTPException(502, "Timed out after 25s")
    except LLMError as exc:
        raise HTTPException(502, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.post("/providers/refresh-models")
async def refresh_all_models(request: Request):
    """Fetch the live model list from every enabled provider at once (newest first where known)."""
    ctx = ctx_of(request)
    async with ctx.sessionmaker() as db:
        provs = (await db.execute(select(Provider).where(Provider.enabled.is_(True)).order_by(Provider.id))).scalars().all()

    async def one(p: Provider) -> dict:
        row = {"id": p.id, "name": p.name, "kind": p.kind, "default_model": p.default_model,
               "ok": False, "models": [], "error": None, "default_listed": None}
        try:
            key = ctx.vault.decrypt(p.api_key_enc) if p.api_key_enc else None
            row["models"] = await asyncio.wait_for(build_client(ctx.http, p, key).list_models(), 25)
            row["ok"] = True
            if p.default_model:
                row["default_listed"] = p.default_model in row["models"]
        except asyncio.TimeoutError:
            row["error"] = "Timed out after 25s"
        except (LLMError, ValueError) as exc:
            row["error"] = str(exc)
        return row

    return {"providers": await asyncio.gather(*(one(p) for p in provs))}


@router.get("/providers/{pid}/models")
async def provider_models(pid: int, request: Request):
    client = await _client_for(ctx_of(request), pid)
    try:
        return {"models": await client.list_models()}
    except LLMError as exc:
        raise HTTPException(502, str(exc))


@router.post("/providers/{pid}/test")
async def test_provider(pid: int, request: Request):
    client = await _client_for(ctx_of(request), pid)
    try:
        models = await client.list_models()
        return {"ok": True, "message": f"Connected - {len(models)} models available"}
    except LLMError as exc:
        return {"ok": False, "message": str(exc)}
