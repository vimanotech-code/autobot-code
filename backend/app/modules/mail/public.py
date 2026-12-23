"""The OAuth redirect cannot carry the admin token (the provider's browser redirect hits it), so it lives
on its own router with no auth dependency; the signed, expiring `state` is its protection."""
from __future__ import annotations

from html import escape

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from .base import MailError
from .oauth import finish_auth

router = APIRouter()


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
