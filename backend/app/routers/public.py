"""Endpoints that cannot carry the admin token: Meta webhook and OAuth redirect."""
from __future__ import annotations

import asyncio
import json
import logging
import secrets
from html import escape

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, RedirectResponse
from sqlalchemy import select

from ..channels.handler import handle_inbound
from ..channels.whatsapp import WhatsAppAdapter, parse_webhook, verify_signature
from ..mail.base import MailError
from ..mail.oauth import finish_auth
from ..models import ChannelConfig

router = APIRouter()
log = logging.getLogger("autobot.public")
_bg: set[asyncio.Task] = set()


async def _wa_config(request: Request) -> tuple[ChannelConfig | None, dict]:
    ctx = request.app.state.ctx
    async with ctx.sessionmaker() as db:
        row = await db.get(ChannelConfig, "whatsapp")
    return row, (ctx.vault.decrypt_json(row.config_enc) if row and row.config_enc else {})


@router.get("/webhooks/whatsapp")
async def whatsapp_verify(request: Request, mode: str = Query(None, alias="hub.mode"),
                          token: str = Query(None, alias="hub.verify_token"),
                          challenge: str = Query(None, alias="hub.challenge")):
    _, cfg = await _wa_config(request)
    expected = cfg.get("verify_token") or ""
    if mode == "subscribe" and token and expected and secrets.compare_digest(token, expected):
        return PlainTextResponse(challenge or "")
    raise HTTPException(403, "Verification failed")


@router.post("/webhooks/whatsapp")
async def whatsapp_inbound(request: Request):
    ctx = request.app.state.ctx
    raw = await request.body()
    row, cfg = await _wa_config(request)
    # Unsigned/forged payloads are rejected: the app secret is mandatory for this channel.
    if not row or not row.enabled or not verify_signature(
            cfg.get("app_secret", ""), raw, request.headers.get("x-hub-signature-256")):
        raise HTTPException(403, "Invalid signature")
    adapter = WhatsAppAdapter(ctx.http, cfg)
    for m in parse_webhook(json.loads(raw or b"{}")):
        if m["id"] in ctx.seen_messages:
            continue
        ctx.seen_messages[m["id"]] = None
        while len(ctx.seen_messages) > 2000:
            ctx.seen_messages.popitem(last=False)
        t = asyncio.create_task(handle_inbound(ctx, adapter, m["from"], m["from"], m["name"], m["text"]))
        _bg.add(t)
        t.add_done_callback(_bg.discard)
    return {"ok": True}  # answer fast; Meta retries slow webhooks


@router.get("/api/oauth/{kind}/callback")
async def oauth_callback(kind: str, request: Request, code: str | None = None, state: str | None = None,
                         error: str | None = None):
    ctx = request.app.state.ctx
    base = ctx.settings.public_url.rstrip("/")
    if error or not code or not state:
        return RedirectResponse(f"{base}/settings/mail?error={escape(error or 'cancelled')}")
    try:
        acc = await finish_auth(ctx, code, state)
    except MailError as exc:
        return RedirectResponse(f"{base}/settings/mail?error={escape(str(exc)[:150])}")
    return RedirectResponse(f"{base}/settings/mail?connected={escape(acc.email)}")
