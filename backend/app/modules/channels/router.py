from __future__ import annotations

import secrets

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from ...kernel.security import AdminDep
from ..approvals.models import Approval
from .manager import PUBLIC_FIELDS, SECRET_FIELDS, parse_targets
from .models import ChannelConfig
from .notify import notify_approval

router = APIRouter(prefix="/api", dependencies=[AdminDep])


def ctx_of(request: Request):
    return request.app.state.ctx


class ChannelIn(BaseModel):
    enabled: bool = False
    config: dict[str, str | None] = {}  # secret fields: omit/None keeps stored value, "" clears
    allow_list: list[str] = []


def _channel_view(ctx, kind: str, row: ChannelConfig | None) -> dict:
    cfg = ctx.vault.decrypt_json(row.config_enc) if row and row.config_enc else {}
    view = {"kind": kind, "enabled": bool(row and row.enabled),
            "allow_list": list(row.allow_list or []) if row else [],
            "pending": list(row.pending or []) if row else [],
            "config": {f: cfg.get(f, "") for f in PUBLIC_FIELDS[kind]},
            "secrets_set": {f: bool(cfg.get(f)) for f in SECRET_FIELDS[kind]},
            "running": kind in ctx.channels.adapters,
            "error": ctx.channels.start_errors.get(kind) or getattr(ctx.channels.adapters.get(kind), "last_error", None)}
    if kind == "telegram":
        try:
            view["broadcast"] = parse_targets(cfg.get("broadcast_channels"))
        except ValueError:
            view["broadcast"] = []
    if kind == "whatsapp":
        view["webhook_url"] = f"{ctx.settings.public_url.rstrip('/')}/webhooks/whatsapp"
    return view


@router.get("/channels")
async def list_channels(request: Request):
    ctx = ctx_of(request)
    async with ctx.sessionmaker() as db:
        rows = {r.kind: r for r in (await db.execute(select(ChannelConfig))).scalars()}
    return [_channel_view(ctx, k, rows.get(k)) for k in SECRET_FIELDS]


@router.put("/channels/{kind}")
async def put_channel(kind: str, body: ChannelIn, request: Request):
    ctx = ctx_of(request)
    if kind not in SECRET_FIELDS:
        raise HTTPException(404, "Unknown channel")
    async with ctx.sessionmaker() as db:
        row = await db.get(ChannelConfig, kind)
        cfg = ctx.vault.decrypt_json(row.config_enc) if row and row.config_enc else {}
        for f in PUBLIC_FIELDS[kind] + SECRET_FIELDS[kind]:
            if f in body.config and body.config[f] is not None:
                cfg[f] = body.config[f].strip()
        if kind == "whatsapp" and not cfg.get("verify_token"):
            cfg["verify_token"] = secrets.token_urlsafe(18)  # Meta's webhook handshake token
        if kind == "telegram":
            try:  # normalise "name" -> "@name", reject junk before it is saved
                cfg["broadcast_channels"] = "\n".join(parse_targets(cfg.get("broadcast_channels")))
            except ValueError as exc:
                raise HTTPException(422, str(exc))
        allow = sorted({a.strip() for a in body.allow_list if a.strip()})
        if not row:
            row = ChannelConfig(kind=kind)
            db.add(row)
        row.enabled, row.config_enc, row.allow_list = body.enabled, ctx.vault.encrypt_json(cfg), allow
        row.pending = [p for p in (row.pending or []) if p["id"] not in allow]
        await db.commit()
        view = _channel_view(ctx, kind, row)
    await ctx.channels.reload()
    # the adapter only exists after the reload, so refresh the live-status fields
    view["running"] = kind in ctx.channels.adapters
    view["error"] = ctx.channels.start_errors.get(kind)
    return view


@router.post("/channels/{kind}/test")
async def test_channel(kind: str, request: Request):
    ctx = ctx_of(request)
    async with ctx.sessionmaker() as db:
        row = await db.get(ChannelConfig, kind)
    if not row or not row.config_enc:
        return {"ok": False, "message": "Not configured yet"}
    try:
        ad = ctx.channels.build(kind, ctx.vault.decrypt_json(row.config_enc))
        return {"ok": True, "message": f"Connected as {await ad.check()}"}
    except Exception as exc:
        return {"ok": False, "message": f"{type(exc).__name__}: {str(exc)[:300]}"}


class SendIn(BaseModel):
    chat_id: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=4000)


class CheckIn(BaseModel):
    chat_id: str = Field(min_length=1, max_length=64)


@router.post("/channels/{kind}/send")
async def send_channel_message(kind: str, body: SendIn, request: Request):
    """Send a message from the UI - only to chats on this channel's allow-list."""
    ctx = ctx_of(request)
    async with ctx.sessionmaker() as db:
        row = await db.get(ChannelConfig, kind)
    targets = list(row.allow_list or []) if row else []
    if row and row.config_enc and kind == "telegram":
        targets += parse_targets(ctx.vault.decrypt_json(row.config_enc).get("broadcast_channels"))
    if body.chat_id not in targets:
        raise HTTPException(403, "That chat is not on the allow-list or the broadcast channels")
    if kind not in ctx.channels.adapters:
        raise HTTPException(409, "Channel is not running - enable it and save first")
    try:
        await ctx.channels.send(kind, body.chat_id, body.text)
    except Exception as exc:
        raise HTTPException(502, f"{type(exc).__name__}: {str(exc)[:200]}")
    return {"ok": True}


@router.post("/channels/telegram/check-channel")
async def check_telegram_channel(body: CheckIn, request: Request):
    """Can the bot post to this channel? (reads settings; sends nothing)"""
    ctx = ctx_of(request)
    async with ctx.sessionmaker() as db:
        row = await db.get(ChannelConfig, "telegram")
    if not row or not row.config_enc:
        return {"ok": False, "message": "Save the bot token first"}
    cfg = ctx.vault.decrypt_json(row.config_enc)
    if body.chat_id not in parse_targets(cfg.get("broadcast_channels")):
        raise HTTPException(403, "Save the channel first, then check it")
    try:
        ad = ctx.channels.build("telegram", cfg)
        return {"ok": True, "message": f"Can post to {await ad.check_chat(body.chat_id)}"}
    except Exception as exc:
        return {"ok": False, "message": str(exc)[:300]}


@router.get("/channels/whatsapp/verify-token")
async def whatsapp_verify_token(request: Request):
    ctx = ctx_of(request)
    async with ctx.sessionmaker() as db:
        row = await db.get(ChannelConfig, "whatsapp")
    return {"verify_token": ctx.vault.decrypt_json(row.config_enc).get("verify_token") if row and row.config_enc else None}


@router.post("/approvals/{aid}/notify")
async def notify_pending(aid: int, request: Request):
    """Re-send a pending approval to the owner's phone (Telegram buttons / WhatsApp text).
    Registered before the approvals module's /approvals/{aid}/{decision} so "notify" is not read as a decision."""
    ctx = ctx_of(request)
    async with ctx.sessionmaker() as db:
        ap = await db.get(Approval, aid)
    if not ap:
        raise HTTPException(404, "Approval not found")
    if ap.status != "pending":
        raise HTTPException(409, f"Approval #{aid} is already {ap.status}")
    try:
        sent = await notify_approval(ctx, aid, ap.payload, ap.conversation_id, force=True, action=ap.action)
    except Exception as exc:
        raise HTTPException(502, f"{type(exc).__name__}: {str(exc)[:200]}")
    if not sent:
        raise HTTPException(409, "No running channel with an allow-listed sender. Enable Telegram and allow your user ID in Settings > Channels.")
    return {"ok": True}
