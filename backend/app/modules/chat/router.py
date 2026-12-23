from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from ...kernel.context import AGENT_DEFAULTS
from ...kernel.db import utcnow
from ...kernel.security import AdminDep
from .agent import add_user_message, run_agent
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


# ---------------- conversations & chat ----------------
class ChatIn(BaseModel):
    conversation_id: int | None = None
    content: str = Field(min_length=1, max_length=50000)
    provider_id: int | None = None
    model: str | None = None


class ConvPatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    provider_id: int | None = None
    model: str | None = None


def _conv(c: Conversation) -> dict:
    return {"id": c.id, "title": c.title, "channel": c.channel, "provider_id": c.provider_id,
            "model": c.model, "updated_at": c.updated_at.isoformat()}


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
             "tool_call_id": m.tool_call_id, "tool_name": m.tool_name} for m in msgs]}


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
