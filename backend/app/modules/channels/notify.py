"""Push pending-approval requests to the owner's phone (Telegram buttons, or /approve text elsewhere)."""
from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select

from ...kernel.context import Ctx
from ...kernel.events import APPROVAL_REQUESTED, CONVERSATION_RESUMABLE
from ..approvals.service import describe
from ..chat.models import Conversation
from .models import ChannelConfig

log = logging.getLogger("autobot.notify")


async def notify_target(ctx: Ctx) -> tuple[str, str] | None:
    """Where alerts go: the configured notify channel/chat if that channel is running, otherwise the
    first allow-listed sender of any running channel (Telegram first)."""
    s = await ctx.agent_settings()
    kind, chat = s.get("notify_channel"), (s.get("notify_chat_id") or "").strip()
    if kind in ctx.channels.adapters and chat:
        return kind, chat
    async with ctx.sessionmaker() as db:
        rows = {r.kind: r for r in (await db.execute(select(ChannelConfig))).scalars()}
    for k in ("telegram", "whatsapp"):
        row = rows.get(k)
        if k in ctx.channels.adapters and row:
            ids = [a for a in (row.allow_list or []) if a.isdigit()]
            if ids:
                return k, ids[0]
    return None


async def notify_approval(ctx: Ctx, approval_id: int, payload: dict, conversation_id: int, force: bool = False,
                          action: str = "mail_send") -> bool:
    """Called when the agent queues an email for approval. Chats that came from Telegram/WhatsApp already
    get the request in their own reply, so only web chats are pushed here."""
    async with ctx.sessionmaker() as db:
        conv = await db.get(Conversation, conversation_id)
    if conv and conv.channel != "web" and not force:
        return False
    target = await notify_target(ctx)
    if not target:
        return False
    kind, chat = target
    text = f"Approval needed #{approval_id}\n{describe(action, payload)}"
    await ctx.channels.adapters[kind].send_approval(chat, approval_id, text)
    return True


def register(ctx: Ctx) -> None:
    """Subscribe to events from other modules. Called once at startup by the channels module."""
    async def on_approval_requested(approval_id: int, payload: dict, conversation_id: int,
                                    action: str = "mail_send") -> None:
        await notify_approval(ctx, approval_id, payload, conversation_id, action=action)

    ctx.events.subscribe(APPROVAL_REQUESTED, on_approval_requested)

    async def on_resumable(conversation_id: int) -> None:
        """A Telegram/WhatsApp chat got the outcome of its approvals: continue it there, in the background so
        the approve button / command answers right away."""
        if not (await ctx.agent_settings()).get("resume_channel_chats"):
            return  # default: approving never calls the LLM; the outcome waits in the chat's history
        async with ctx.sessionmaker() as db:
            conv = await db.get(Conversation, conversation_id)
        if not conv or not conv.external_id or conv.channel not in ctx.channels.adapters:
            return  # web chats continue from the browser
        from .handler import resume
        task = asyncio.create_task(resume(ctx, conv.channel, conv.external_id, conv.id))
        tasks = ctx.state.setdefault("channels.resume_tasks", set())
        tasks.add(task)

        def done(t: asyncio.Task) -> None:
            tasks.discard(t)
            if not t.cancelled() and t.exception():
                log.warning("continuing %s chat failed (%s)", conv.channel, type(t.exception()).__name__)
        task.add_done_callback(done)

    ctx.events.subscribe(CONVERSATION_RESUMABLE, on_resumable)
