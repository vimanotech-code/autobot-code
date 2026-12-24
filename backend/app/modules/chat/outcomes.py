"""Approval outcomes go back into the conversation that asked for them.

The approvals module announces every decision (kernel event approval.decided); this module records it in that
conversation as an automated notice the model will read next turn, then announces chat.resumable once nothing in
the conversation is waiting any more. The web chat then calls /continue; the channels module continues
Telegram/WhatsApp chats. Tool output stays wrapped as untrusted."""
from __future__ import annotations

from sqlalchemy import select

from ...kernel.context import Ctx
from ...kernel.db import utcnow
from ...kernel.events import APPROVAL_DECIDED, CONVERSATION_RESUMABLE
from .agent import open_approvals
from .models import Conversation, Message
from .tools import wrap_untrusted

HEADER = "[Automated notice, not written by the user]"


def _what(action: str, payload: dict) -> str:
    if action == "connector_tool":
        return f"run {payload.get('connector')} → {payload.get('tool')}"
    return f"send an email to {payload.get('to')} (subject: {payload.get('subject')})"


def notice(approval_id: int, status: str, result: str, action: str, payload: dict) -> str:
    head = f"{HEADER} Approval request #{approval_id} to {_what(action, payload)}:"
    tool = action == "connector_tool"
    if status == "approved":
        body = ("The user approved it and it ran. Its result (tool output):\n" + wrap_untrusted("tool", result)) \
            if tool else "The user approved it and the email was sent."
    elif status == "rejected":
        body = "The user rejected it. It did not run. Do not request it again unless the user asks."
    elif status == "invalidated":
        body = f"The user approved it, but it was not run because the connector or tool changed. {result}"
    elif status == "unknown":
        body = ("The user approved it, but the outcome is unknown: the reply was lost, so it may or may not have run. "
                "Do not request it again automatically; tell the user to check.")
    else:
        body = "The user approved it, but it failed:\n" + (wrap_untrusted("tool", result) if tool else result)
    return f"{head} {body}"


async def record_outcome(ctx: Ctx, approval_id: int, conversation_id: int | None, status: str, result: str,
                         action: str, payload: dict) -> bool:
    """Add the notice to the request's own conversation, once. Returns True when it was added."""
    if not conversation_id:
        return False
    marker = f"approval-{approval_id}"
    async with ctx.sessionmaker() as db:
        conv = await db.get(Conversation, conversation_id)
        if not conv:
            return False
        seen = (await db.execute(select(Message.id).where(Message.conversation_id == conversation_id,
                                                          Message.kind == "event",
                                                          Message.tool_call_id == marker))).first()
        if seen:
            return False
        db.add(Message(conversation_id=conversation_id, role="user", kind="event", tool_call_id=marker,
                       content=notice(approval_id, status, result, action, payload)))
        conv.updated_at = utcnow()
        await db.commit()
    return True


def register(ctx: Ctx) -> None:
    async def on_decided(approval_id: int, conversation_id: int | None, status: str, result: str, action: str,
                         payload: dict) -> None:
        if await record_outcome(ctx, approval_id, conversation_id, status, result, action, payload) \
                and not await open_approvals(ctx, conversation_id):
            await ctx.events.emit(CONVERSATION_RESUMABLE, conversation_id=conversation_id)

    ctx.events.subscribe(APPROVAL_DECIDED, on_decided)
