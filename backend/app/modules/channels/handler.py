"""Channel-agnostic inbound message handling: allow-list, commands, agent run, reply."""
from __future__ import annotations

import asyncio
import logging
import re
from collections import defaultdict

from sqlalchemy import select

from ...kernel.context import Ctx
from ..approvals.service import decide_approval, describe
from ..chat.agent import add_user_message, continue_after_approvals, run_agent
from ..chat.models import Conversation
from .models import ChannelConfig

log = logging.getLogger("autobot.channels")
_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

HELP = ("Commands:\n/new - start a fresh conversation\n/web on|off - let this chat search and browse the web\n/approve <id> - approve a pending action\n"
        "/reject <id> - reject it\n/whoami - show your sender id")


async def _get_or_create_conv(ctx: Ctx, channel: str, chat_id: str, new: bool = False) -> int:
    async with ctx.sessionmaker() as db:
        conv = None
        if not new:
            conv = (await db.execute(select(Conversation).where(
                Conversation.channel == channel, Conversation.external_id == chat_id)
                .order_by(Conversation.id.desc()))).scalars().first()
        if not conv:
            conv = Conversation(channel=channel, external_id=chat_id, title="New chat")
            db.add(conv)
            await db.commit()
        return conv.id


async def handle_inbound(ctx: Ctx, adapter, chat_id: str, sender_id: str, name: str, text: str) -> None:
    kind = adapter.kind
    text = text.strip()
    async with ctx.sessionmaker() as db:
        cfg = await db.get(ChannelConfig, kind)
        allowed = bool(cfg) and sender_id in (cfg.allow_list or [])
        if not allowed and cfg:
            pend = list(cfg.pending or [])
            if not any(p["id"] == sender_id for p in pend):
                pend.append({"id": sender_id, "name": name, "chat_id": chat_id})
                cfg.pending = pend[-20:]
                await db.commit()

    if not allowed:
        log.info("%s: ignored message from unlisted sender %s", kind, sender_id)
        if kind == "telegram":  # WhatsApp: stay silent to strangers (avoids spam-flagging the number)
            await adapter.send_text(chat_id, f"Not authorized yet. Ask the admin to approve sender id {sender_id}.")
        return

    cmd, _, arg = text.partition(" ")
    cmd = cmd.lower().split("@")[0]
    if cmd in ("/start", "/help"):
        return await adapter.send_text(chat_id, HELP)
    if cmd == "/whoami":
        return await adapter.send_text(chat_id, f"Sender id: {sender_id}")
    if cmd == "/new":
        await _get_or_create_conv(ctx, kind, chat_id, new=True)
        return await adapter.send_text(chat_id, "Started a new conversation.")
    if cmd == "/web":
        on = arg.strip().lower() in ("on", "yes", "1", "enable")
        if arg.strip().lower() not in ("on", "off", "yes", "no", "1", "0", "enable", "disable"):
            return await adapter.send_text(chat_id, "Usage: /web on  or  /web off")
        conv_id = await _get_or_create_conv(ctx, kind, chat_id)
        async with ctx.sessionmaker() as db:
            (await db.get(Conversation, conv_id)).web_enabled = on
            await db.commit()
        return await adapter.send_text(chat_id, "Web search is on for this chat." if on else "Web search is off for this chat.")
    if cmd in ("/approve", "/reject"):
        try:
            ap = await decide_approval(ctx, int(arg.strip().lstrip("#")), cmd == "/approve")
            return await adapter.send_text(chat_id, f"Request #{ap.id}: {ap.status} ({ap.result})")
        except (ValueError, LookupError) as exc:
            return await adapter.send_text(chat_id, f"Cannot do that: {exc}")

    async with _locks[f"{kind}:{chat_id}"]:  # one turn at a time per chat
        conv_id = await _get_or_create_conv(ctx, kind, chat_id)
        await add_user_message(ctx, conv_id, text)
        await _reply(adapter, chat_id, run_agent(ctx, conv_id))


async def resume(ctx: Ctx, kind: str, chat_id: str, conversation_id: int) -> None:
    """Approvals of this chat were decided: let the model answer their outcomes here (same lock as messages)."""
    adapter = ctx.channels.adapters.get(kind)
    if not adapter:
        return
    async with _locks[f"{kind}:{chat_id}"]:
        await _reply(adapter, chat_id, continue_after_approvals(ctx, conversation_id))


async def _reply(adapter, chat_id: str, agent_events) -> None:
    """Send one agent run as chat messages: the answer, then approval requests and errors."""
    await adapter.typing(chat_id)
    reply: list[str] = []
    notes: list[str] = []
    async for ev in agent_events:
        if ev["type"] == "delta":
            reply.append(ev["text"])
        elif ev["type"] == "tool_call":
            reply.append("")  # keeps text of separate model turns apart
        elif ev["type"] == "approval":
            action = "mail_send" if ev["action"] == "mail_send" else "connector_tool"
            notes.append(f"Approval needed #{ev['id']}: {describe(action, ev['payload'], 300)}\n"
                         f"Reply /approve {ev['id']} or /reject {ev['id']}")
        elif ev["type"] == "error":
            notes.append(f"Error: {ev['message']}")
    body = "\n".join(p for p in ("".join(reply).strip(),) if p)
    try:
        for out in ([body] if body else []) + notes:
            await adapter.send_text(chat_id, out)
    except Exception as exc:
        log.warning("%s: failed to send reply (%s)", adapter.kind, type(exc).__name__)


async def handle_callback(ctx: Ctx, adapter, chat_id: str, sender_id: str, data: str, cb_id: str, message_id) -> None:
    """Approve / Reject button taps. Only allow-listed senders may decide."""
    try:
        async with ctx.sessionmaker() as db:
            cfg = await db.get(ChannelConfig, adapter.kind)
        if not cfg or sender_id not in (cfg.allow_list or []):
            return await adapter.answer_callback(cb_id, "Not authorized")
        m = re.fullmatch(r"ap:(\d+):([yn])", data or "")
        if not m:
            return await adapter.answer_callback(cb_id, "Unknown action")
        try:
            ap = await decide_approval(ctx, int(m[1]), m[2] == "y")
        except (ValueError, LookupError) as exc:
            return await adapter.answer_callback(cb_id, str(exc))
        await adapter.answer_callback(cb_id, ap.status.capitalize())
        await adapter.edit_text(chat_id, message_id, f"Request #{ap.id}: {ap.status} ({ap.result})")
    except Exception as exc:
        log.warning("%s: callback failed (%s)", adapter.kind, type(exc).__name__)
