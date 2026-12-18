from __future__ import annotations

import asyncio
import secrets

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..approvals import notify_approval
from ..channels.manager import PUBLIC_FIELDS, SECRET_FIELDS, parse_targets
from ..context import AGENT_DEFAULTS
from ..llm.base import LLMError
from ..llm.registry import PROVIDER_KINDS, build_client
from ..mail.base import MailError
from ..mail.factory import mail_client
from ..mail.oauth import PROVIDERS as OAUTH_PROVIDERS, build_auth_url, get_app_creds, redirect_uri
from ..models import Approval, ChannelConfig, MailAccount, Provider
from ..security import AdminDep, mask_hint
from ..tools import decide_approval

router = APIRouter(prefix="/api", dependencies=[AdminDep])


def ctx_of(request: Request):
    return request.app.state.ctx


@router.get("/auth/check")
async def auth_check():
    return {"ok": True}


# ---------------- providers ----------------
class ProviderIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: str
    base_url: str | None = None
    api_key: str | None = None  # None = keep existing, "" = clear
    default_model: str | None = None
    enabled: bool = True


def _prov(ctx, p: Provider) -> dict:
    key = ctx.vault.decrypt(p.api_key_enc) if p.api_key_enc else None
    return {"id": p.id, "name": p.name, "kind": p.kind, "base_url": p.base_url,
            "default_model": p.default_model, "enabled": p.enabled,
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
        p = Provider(name=body.name, kind=body.kind, base_url=body.base_url or None,
                     default_model=body.default_model or None, enabled=body.enabled,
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


# ---------------- agent settings ----------------
class AgentSettingsIn(BaseModel):
    system_prompt: str = Field(max_length=20000)
    default_provider_id: int | None = None
    default_model: str | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=4096, ge=1, le=200000)
    mail_tools_enabled: bool = True
    notify_new_mail: bool = False
    notify_channel: str = "telegram"
    notify_chat_id: str = ""


@router.get("/settings/agent")
async def get_agent_settings(request: Request):
    return await ctx_of(request).agent_settings()


@router.put("/settings/agent")
async def put_agent_settings(body: AgentSettingsIn, request: Request):
    data = {k: v for k, v in body.model_dump().items() if k in AGENT_DEFAULTS}
    await ctx_of(request).set_setting("agent", data)
    return data


# ---------------- channels ----------------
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


# ---------------- mail ----------------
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


# ---------------- approvals ----------------
def _ap(a: Approval) -> dict:
    return {"id": a.id, "conversation_id": a.conversation_id, "action": a.action, "account": a.account_email,
            "payload": a.payload, "status": a.status, "result": a.result, "created_at": a.created_at.isoformat()}


@router.get("/approvals")
async def list_approvals(request: Request, status: str | None = None):
    async with ctx_of(request).sessionmaker() as db:
        q = select(Approval).order_by(Approval.id.desc()).limit(100)
        if status:
            q = q.where(Approval.status == status)
        return [_ap(a) for a in (await db.execute(q)).scalars()]


@router.post("/approvals/{aid}/notify")
async def notify_pending(aid: int, request: Request):
    """Re-send a pending approval to the owner's phone (Telegram buttons / WhatsApp text)."""
    ctx = ctx_of(request)
    async with ctx.sessionmaker() as db:
        ap = await db.get(Approval, aid)
    if not ap:
        raise HTTPException(404, "Approval not found")
    if ap.status != "pending":
        raise HTTPException(409, f"Approval #{aid} is already {ap.status}")
    try:
        sent = await notify_approval(ctx, aid, ap.payload, ap.conversation_id, force=True)
    except Exception as exc:
        raise HTTPException(502, f"{type(exc).__name__}: {str(exc)[:200]}")
    if not sent:
        raise HTTPException(409, "No running channel with an allow-listed sender. Enable Telegram and allow your user ID in Settings > Channels.")
    return {"ok": True}


@router.post("/approvals/{aid}/{decision}")
async def decide(aid: int, decision: str, request: Request):
    if decision not in ("approve", "reject"):
        raise HTTPException(404)
    try:
        return _ap(await decide_approval(ctx_of(request), aid, decision == "approve"))
    except LookupError:
        raise HTTPException(404, "Approval not found")
    except ValueError as exc:
        raise HTTPException(409, str(exc))
