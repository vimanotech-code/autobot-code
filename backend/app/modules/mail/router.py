from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select

from ...kernel.security import AdminDep
from .base import MailError
from .factory import mail_client
from .models import MailAccount
from .oauth import PROVIDERS as OAUTH_PROVIDERS, build_auth_url, get_app_creds, redirect_uri

router = APIRouter(prefix="/api", dependencies=[AdminDep])


def ctx_of(request: Request):
    return request.app.state.ctx


class OAuthAppIn(BaseModel):
    client_id: str
    client_secret: str | None = None
    tenant: str | None = None


@router.get("/mail")
async def mail_overview(request: Request):
    ctx = ctx_of(request)
    async with ctx.sessionmaker() as db:
        accounts = (await db.execute(select(MailAccount).order_by(MailAccount.id))).scalars().all()
    apps = {}
    for kind in OAUTH_PROVIDERS:
        c = await get_app_creds(ctx, kind)
        apps[kind] = {"client_id": c["client_id"] or "", "has_secret": bool(c["client_secret"]),
                      "tenant": c["tenant"], "redirect_uri": redirect_uri(ctx, kind)}
    return {"accounts": [{"id": a.id, "kind": a.kind, "email": a.email} for a in accounts], "apps": apps}


@router.put("/mail/apps/{kind}")
async def put_mail_app(kind: str, body: OAuthAppIn, request: Request):
    ctx = ctx_of(request)
    if kind not in OAUTH_PROVIDERS:
        raise HTTPException(404, "Unknown mail provider")
    cur = await ctx.get_setting(f"oauth.{kind}")
    data = {"client_id": body.client_id.strip(), "tenant": (body.tenant or "common").strip(),
            "client_secret_enc": cur.get("client_secret_enc")}
    if body.client_secret is not None:
        data["client_secret_enc"] = ctx.vault.encrypt(body.client_secret) if body.client_secret else None
    await ctx.set_setting(f"oauth.{kind}", data)
    return {"ok": True}


@router.post("/mail/{kind}/connect")
async def mail_connect(kind: str, request: Request):
    if kind not in OAUTH_PROVIDERS:
        raise HTTPException(404, "Unknown mail provider")
    try:
        return {"auth_url": await build_auth_url(ctx_of(request), kind)}
    except MailError as exc:
        raise HTTPException(422, str(exc))


@router.delete("/mail/accounts/{aid}", status_code=204)
async def mail_disconnect(aid: int, request: Request):
    async with ctx_of(request).sessionmaker() as db:
        a = await db.get(MailAccount, aid)
        if a:
            await db.delete(a)
            await db.commit()


@router.post("/mail/accounts/{aid}/test")
async def mail_test(aid: int, request: Request):
    ctx = ctx_of(request)
    async with ctx.sessionmaker() as db:
        a = await db.get(MailAccount, aid)
    if not a:
        raise HTTPException(404, "Account not found")
    try:
        msgs = await mail_client(ctx, a).list_messages(None, 1, False)
        return {"ok": True, "message": f"Connected - latest: {msgs[0].subject if msgs else 'inbox empty'}"}
    except Exception as exc:
        return {"ok": False, "message": f"{type(exc).__name__}: {str(exc)[:300]}"}
