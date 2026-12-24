from __future__ import annotations

import json
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from ...kernel.context import AGENT_DEFAULTS
from ...kernel.db import utcnow
from ...kernel.security import AdminDep
from . import browser, web_settings
from .agent import add_user_message, continue_after_approvals, run_agent
from .models import Conversation, Message

router = APIRouter(prefix="/api", dependencies=[AdminDep])


# ---------------- assistant settings ----------------
class AgentSettingsIn(BaseModel):
    system_prompt: str = Field(max_length=20000)
    default_provider_id: int | None = None
    default_model: str | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=4096, ge=1, le=200000)
    mail_tools_enabled: bool = True
    web_tools_enabled: bool = True
    connector_tools_enabled: bool = True
    max_connector_tools: int = Field(default=40, ge=0, le=128)
    max_connector_calls_per_turn: int = Field(default=20, ge=1, le=100)
    resume_channel_chats: bool = False
    notify_new_mail: bool = False
    notify_channel: str = "telegram"
    notify_chat_id: str = ""


@router.get("/settings/agent")
async def get_agent_settings(request: Request):
    return await request.app.state.ctx.agent_settings()


@router.put("/settings/agent")
async def put_agent_settings(body: AgentSettingsIn, request: Request):
    data = {k: v for k, v in body.model_dump().items() if k in AGENT_DEFAULTS}
    await request.app.state.ctx.set_setting("agent", data)
    return data


# ---------------- web search settings ----------------
class WebSettingsIn(BaseModel):
    engine: str = "bing"
    custom_url: str = Field(default="", max_length=500)
    fallback: bool = True
    safe_search: str = "moderate"
    locale: str = "en-US"
    pages_to_read: int = Field(default=2, ge=0, le=5)
    show_window: bool = False


class WebTestIn(BaseModel):
    query: str = Field(default="latest news", min_length=1, max_length=200)
    settings: WebSettingsIn | None = None  # test unsaved settings from the form


def _check_web(body: WebSettingsIn) -> None:
    if body.engine != "custom" and body.engine not in web_settings.ENGINES:
        raise HTTPException(422, f"Unknown search engine '{body.engine}'")
    if body.engine == "custom" and (err := web_settings.validate_custom_url(body.custom_url)):
        raise HTTPException(422, err)
    if body.safe_search not in web_settings.SAFE_LEVELS:
        raise HTTPException(422, "safe_search must be strict, moderate or off")
    if body.locale not in web_settings.LOCALES:
        raise HTTPException(422, f"Unsupported language/region '{body.locale}'")


@router.get("/settings/web")
async def get_web_settings(request: Request):
    return {"settings": await web_settings.load(request.app.state.ctx), "available": browser.available(),
            "engines": [{"id": k, "label": v["label"]} for k, v in web_settings.ENGINES.items()]
            + [{"id": "custom", "label": "Custom (your own search URL)"}],
            "locales": web_settings.LOCALES, "safe_levels": web_settings.SAFE_LEVELS}


@router.put("/settings/web")
async def put_web_settings(body: WebSettingsIn, request: Request):
    _check_web(body)
    data = body.model_dump()
    data["custom_url"] = data["custom_url"].strip()
    await request.app.state.ctx.set_setting(web_settings.SETTINGS_KEY, data)
    return data


@router.post("/settings/web/test")
async def test_web_search(body: WebTestIn, request: Request):
    """Run a real search with the given (or saved) settings, without reading the result pages."""
    ctx = request.app.state.ctx
    if body.settings:
        _check_web(body.settings)
    steps: list[dict] = []

    async def collect(ev: dict) -> None:
        steps.append({k: v for k, v in ev.items() if k != "shot"})

    started = time.monotonic()
    try:
        await browser.run(ctx, "settings-test", collect, "search", query=body.query, pages_to_read=0,
                          overrides=body.settings.model_dump() if body.settings else None)
    except browser.BrowserError as exc:
        return {"ok": False, "message": str(exc), "results": [], "steps": steps}
    found = next((s for s in reversed(steps) if s.get("results")), None)
    tried = [s["step"] for s in steps if s["status"] == "error"]
    return {"ok": bool(found), "seconds": round(time.monotonic() - started, 1),
            "message": found["step"] if found else "No engine returned results",
            "results": found["results"] if found else [], "tried": tried}


# ---------------- conversations & chat ----------------
class ChatIn(BaseModel):
    conversation_id: int | None = None
    content: str = Field(min_length=1, max_length=50000)
    provider_id: int | None = None
    model: str | None = None
    web_enabled: bool | None = None  # set the chat's web switch with this message (None = keep)


class ConvPatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    provider_id: int | None = None
    model: str | None = None
    web_enabled: bool | None = None


def _conv(c: Conversation) -> dict:
    return {"id": c.id, "title": c.title, "channel": c.channel, "provider_id": c.provider_id,
            "model": c.model, "web_enabled": bool(c.web_enabled), "updated_at": c.updated_at.isoformat()}


@router.get("/conversations")
async def list_conversations(request: Request):
    async with request.app.state.ctx.sessionmaker() as db:
        rows = (await db.execute(select(Conversation).order_by(Conversation.updated_at.desc()).limit(300))).scalars()
        return [_conv(c) for c in rows]


@router.get("/conversations/{cid}")
async def get_conversation(cid: int, request: Request):
    async with request.app.state.ctx.sessionmaker() as db:
        c = await db.get(Conversation, cid)
        if not c:
            raise HTTPException(404, "Conversation not found")
        msgs = (await db.execute(select(Message).where(Message.conversation_id == cid).order_by(Message.id))).scalars()
        return {**_conv(c), "messages": [
            {"id": m.id, "role": m.role, "content": m.content, "tool_calls": m.tool_calls,
             "tool_call_id": m.tool_call_id, "tool_name": m.tool_name, "kind": m.kind or "chat"} for m in msgs]}


@router.patch("/conversations/{cid}")
async def patch_conversation(cid: int, body: ConvPatch, request: Request):
    async with request.app.state.ctx.sessionmaker() as db:
        c = await db.get(Conversation, cid)
        if not c:
            raise HTTPException(404, "Conversation not found")
        for k, v in body.model_dump(exclude_unset=True).items():
            setattr(c, k, v)
        await db.commit()
        return _conv(c)


@router.delete("/conversations/{cid}", status_code=204)
async def delete_conversation(cid: int, request: Request):
    async with request.app.state.ctx.sessionmaker() as db:
        c = await db.get(Conversation, cid)
        if c:
            await db.delete(c)
            await db.commit()


@router.post("/chat")
async def chat(body: ChatIn, request: Request):
    """Server-Sent Events stream. Events: conversation, delta, tool_call, tool_result, approval, done, error."""
    ctx = request.app.state.ctx
    async with ctx.sessionmaker() as db:
        if body.conversation_id:
            conv = await db.get(Conversation, body.conversation_id)
            if not conv:
                raise HTTPException(404, "Conversation not found")
        else:
            conv = Conversation(channel="web")
            db.add(conv)
        if body.provider_id:
            conv.provider_id, conv.model = body.provider_id, body.model
        if body.web_enabled is not None:
            conv.web_enabled = body.web_enabled
        conv.updated_at = utcnow()
        await db.commit()
        cid = conv.id
    await add_user_message(ctx, cid, body.content)

    async def events():
        async with ctx.sessionmaker() as db:
            title = (await db.get(Conversation, cid)).title
        yield f"data: {json.dumps({'type': 'conversation', 'id': cid, 'title': title})}\n\n"
        async for ev in run_agent(ctx, cid, provider_id=body.provider_id, model=body.model):
            yield f"data: {json.dumps(ev)}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/conversations/{cid}/continue")
async def continue_conversation(cid: int, request: Request):
    """After approvals are decided: let the model respond to their outcomes (SSE, like /chat). Does nothing when a
    request is still open or the outcomes were already answered, so calling it twice never runs the model twice."""
    ctx = request.app.state.ctx
    async with ctx.sessionmaker() as db:
        if not await db.get(Conversation, cid):
            raise HTTPException(404, "Conversation not found")

    async def events():
        async for ev in continue_after_approvals(ctx, cid):
            yield f"data: {json.dumps(ev)}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})
