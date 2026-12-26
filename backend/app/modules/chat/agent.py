"""The agent loop: stream the model, run tools, persist everything, emit UI events."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import AsyncIterator

from sqlalchemy import select

from ...kernel.context import Ctx
from ...kernel.db import utcnow
from ...kernel.events import APPROVAL_REQUESTED
from ..llm.base import ChatMessage, Done, LLMError, TextDelta, ToolCall, ToolCallEvent
from ..llm.models import Provider
from ..llm.registry import build_client
from ..llm.runtime import estimate_tokens, ollama_runtime, read_speed, record_read_speed, switch_wait
from ..approvals.models import Approval
from .models import Conversation, Message
from .tools import ToolResult, TurnState, available_tools, execute_tool

CHANNEL_HINTS = {
    "telegram": "You are replying inside Telegram. Use short plain text; avoid markdown tables.",
    "whatsapp": "You are replying inside WhatsApp. Use short plain text; avoid markdown tables and headings.",
}


class ConfigError(Exception):
    pass

log = logging.getLogger("uvicorn.error")


async def resolve_llm(ctx: Ctx, conv: Conversation, provider_id: int | None = None, model: str | None = None):
    """Pick provider+model: explicit override > conversation > global default > first enabled provider."""
    s = await ctx.agent_settings()
    pid = provider_id or conv.provider_id or s.get("default_provider_id")
    async with ctx.sessionmaker() as db:
        prov = await db.get(Provider, pid) if pid else None
        if not prov or not prov.enabled:
            prov = (await db.execute(select(Provider).where(Provider.enabled.is_(True)).order_by(Provider.id))
                    ).scalars().first()
    if not prov:
        raise ConfigError("No LLM provider is configured. Add one in Settings → Providers.")
    use_model = model or (conv.model if conv.provider_id == prov.id else None) \
        or (s.get("default_model") if s.get("default_provider_id") == prov.id else None) or prov.default_model
    if not use_model:
        raise ConfigError(f"No model selected for provider '{prov.name}'.")
    key = ctx.vault.decrypt(prov.api_key_enc) if prov.api_key_enc else None
    return prov, build_client(ctx.http, prov, key), use_model, s


class NoAnswerYet(Exception):
    """The model produced nothing (no text, no tool call) within the switch-over wait."""


async def _first_output_within(stream, seconds: float | None):
    """Pass the model's events through; if neither text nor a tool call arrives within `seconds`, stop the request
    and raise NoAnswerYet. Once the model has started answering there is no time limit."""
    if seconds is None:
        async for ev in stream:
            yield ev
        return
    it = stream.__aiter__()
    deadline = time.monotonic() + seconds
    try:
        while True:
            try:
                ev = await asyncio.wait_for(it.__anext__(), max(0.0, deadline - time.monotonic()))
            except StopAsyncIteration:
                return
            except asyncio.TimeoutError:
                raise NoAnswerYet() from None
            yield ev
            if isinstance(ev, (TextDelta, ToolCallEvent)):
                break
        async for ev in it:
            yield ev
    finally:
        close = getattr(it, "aclose", None)
        if close:
            await close()


async def _fallback_for(ctx: Ctx, prov: Provider):
    """The enabled provider this one switches to, with its client and default model; None when there is none."""
    async with ctx.sessionmaker() as db:
        other = await db.get(Provider, prov.fallback_provider_id) if prov.fallback_provider_id else None
    if not other or other.id == prov.id or not other.enabled or not other.default_model:
        return None
    key = ctx.vault.decrypt(other.api_key_enc) if other.api_key_enc else None
    return other, build_client(ctx.http, other, key), other.default_model


def _history(rows: list[Message], limit: int) -> list[ChatMessage]:
    rows = rows[-limit:]
    # Never start mid tool-exchange: providers reject orphaned tool results.
    while rows and rows[0].role != "user":
        rows = rows[1:]
    out = []
    for r in rows:
        if r.kind == "event":  # an automated notice: plain user-role text, nothing tool-shaped
            out.append(ChatMessage("user", r.content or ""))
            continue
        calls = [ToolCall(c["id"], c["name"], c["arguments"], c.get("extra") or {}) for c in (r.tool_calls or [])]
        out.append(ChatMessage(r.role, r.content or "", calls, r.tool_call_id, r.tool_name))
    return out


async def run_agent(ctx: Ctx, conversation_id: int, *, provider_id: int | None = None,
                    model: str | None = None) -> AsyncIterator[dict]:
    """Run the model on the stored conversation (the latest user message is already saved)."""
    async with ctx.sessionmaker() as db:
        conv = await db.get(Conversation, conversation_id)
    try:
        prov, client, use_model, s = await resolve_llm(ctx, conv, provider_id, model)
    except ConfigError as exc:
        yield {"type": "error", "message": str(exc)}
        return

    turn = TurnState(max_connector_calls=int(s.get("max_connector_calls_per_turn", 20)))

    async def prepare(prov):
        """Tools, system prompt and runtime facts for one provider (they differ per provider: tool limits, kind)."""
        tools, addendum = await available_tools(ctx, s, bool(conv.web_enabled), prov.kind, prov.max_connector_tools)
        system = "\n\n".join(x for x in [s["system_prompt"], CHANNEL_HINTS.get(conv.channel), addendum] if x)
        return tools, system

    tools, system = await prepare(prov)
    turn.offered = {t.name for t in tools}
    runtime = await ollama_runtime(ctx, prov, use_model)
    switched = False  # at most one switch-over per turn, and never back
    for step in range(ctx.settings.max_agent_steps):
        async with ctx.sessionmaker() as db:
            rows = list((await db.execute(select(Message).where(
                Message.conversation_id == conversation_id).order_by(Message.id))).scalars())
        history = _history(rows, ctx.settings.history_messages)
        seen = rows[-1].id if rows else 0  # the model's view of the chat this round ends here
        while True:  # one request to the model; asked again (once) on the fallback provider if this one never answers
            # For the activity panel: the model is now reading round N (nothing else streams until it answers).
            # Sizes, the model's context and the expected wait let it warn about slow or overfull requests.
            size = estimate_tokens(system, history, tools)
            speed = await read_speed(ctx, prov.id, use_model)
            wait = None if switched else switch_wait(prov)
            yield {"type": "step", "phase": "thinking", "round": step + 1, "provider": prov.name, "model": use_model,
                   "tools": len(tools), "prompt_tokens": size, "context": runtime.get("context"),
                   "cpu_only": runtime.get("cpu_only"), "eta_seconds": round(size / speed) if speed else None,
                   "switch_after": wait}
            started, first_output = time.monotonic(), None

            text_parts: list[str] = []
            calls: list[ToolCall] = []
            reason = None
            try:
                stream = client.stream(model=use_model, messages=history, system=system, tools=tools or None,
                                       temperature=s.get("temperature"), max_tokens=s.get("max_tokens"))
                async for ev in _first_output_within(stream, wait):
                    if first_output is None and isinstance(ev, (TextDelta, ToolCallEvent)):
                        first_output = time.monotonic() - started
                        await record_read_speed(ctx, prov.id, use_model, size, first_output)
                    if isinstance(ev, TextDelta):
                        text_parts.append(ev.text)
                        yield {"type": "delta", "text": ev.text}
                    elif isinstance(ev, ToolCallEvent):
                        calls.append(ev.call)
                    elif isinstance(ev, Done):
                        pass
            except NoAnswerYet:
                reason = "slow"
                log.info("No answer from provider=%s model=%s after %ss", prov.name, use_model, wait)
            except LLMError as exc:
                log.warning("LLM error (provider=%s model=%s): %s", prov.name, use_model,
                            str(exc).replace("\n", " ")[:500])
                if wait is None or first_output is not None:  # no switch-over, or it had already started answering
                    await _save_assistant(ctx, conversation_id, "".join(text_parts), [])
                    yield {"type": "error", "message": str(exc)}
                    return
                reason, error = "error", str(exc)
            except asyncio.CancelledError:  # client pressed Stop: keep what was generated
                await _save_assistant(ctx, conversation_id, "".join(text_parts), [])
                raise
            if reason is None:
                break
            backup = await _fallback_for(ctx, prov)
            if not backup:
                yield {"type": "error", "message": error if reason == "error" else
                       f"{prov.name} ({use_model}) did not start answering within {wait} seconds, and the provider "
                       "set to take over is missing, turned off or has no default model."}
                return
            switch = {"type": "switch", "reason": reason, "after_seconds": wait, "from_provider": prov.name,
                      "from_model": use_model}
            if reason == "error":
                switch["error"] = error[:500]
            prov, client, use_model = backup
            tools, system = await prepare(prov)
            turn.offered = {t.name for t in tools}
            runtime = await ollama_runtime(ctx, prov, use_model)
            switched = True
            yield {**switch, "provider": prov.name, "model": use_model}

        msg_id = await _save_assistant(ctx, conversation_id, "".join(text_parts), calls)
        if not calls:
            if await _outcome_since(ctx, conversation_id, seen):
                continue  # an approval was decided while the model was answering: let it see the outcome
            yield {"type": "done", "message_id": msg_id}
            return

        for call in calls:
            yield {"type": "tool_call", "id": call.id, "name": call.name, "arguments": call.arguments}
            result = None
            async for item in _run_tool_live(ctx, call, conversation_id, turn):
                if isinstance(item, ToolResult):
                    result = item
                else:
                    yield item  # live progress, e.g. browser steps with screenshots
            async with ctx.sessionmaker() as db:
                db.add(Message(conversation_id=conversation_id, role="tool", content=result.text,
                               tool_call_id=call.id, tool_name=call.name))
                await db.commit()
            yield {"type": "tool_result", "id": call.id, "name": call.name, "content": result.text[:2000]}
            if result.approval_id:
                # Whoever cares (the channels module pushes it to the owner's phone) subscribes to this event.
                await ctx.events.emit(APPROVAL_REQUESTED, approval_id=result.approval_id,
                                      payload=result.approval_payload, conversation_id=conversation_id,
                                      action=call.name if call.name == "mail_send" else "connector_tool")
                yield {"type": "approval", "id": result.approval_id, "action": call.name,
                       "payload": result.approval_payload}
    yield {"type": "error", "message": f"Stopped after {ctx.settings.max_agent_steps} tool steps."}


async def _outcome_since(ctx: Ctx, conversation_id: int, after_id: int) -> bool:
    """Whether an approval outcome notice was added to the chat after the model's history was read."""
    async with ctx.sessionmaker() as db:
        return (await db.execute(select(Message.id).where(
            Message.conversation_id == conversation_id, Message.kind == "event", Message.id > after_id
        ).limit(1))).first() is not None


async def open_approvals(ctx: Ctx, conversation_id: int) -> int:
    """Requests of this conversation that are still waiting for a decision or still running."""
    async with ctx.sessionmaker() as db:
        return len((await db.execute(select(Approval.id).where(
            Approval.conversation_id == conversation_id, Approval.status.in_(("pending", "running"))))).all())


async def continue_after_approvals(ctx: Ctx, conversation_id: int) -> AsyncIterator[dict]:
    """Let the model continue once the approvals it asked for are decided. Runs at most once per batch of outcomes:
    one run at a time per conversation, and only while the last message is an outcome notice nobody answered yet."""
    locks = ctx.state.setdefault("chat.resume_locks", {})
    async with locks.setdefault(conversation_id, asyncio.Lock()):
        if await open_approvals(ctx, conversation_id):
            yield {"type": "done", "message_id": None, "waiting": True}
            return
        async with ctx.sessionmaker() as db:
            last = (await db.execute(select(Message).where(Message.conversation_id == conversation_id)
                                     .order_by(Message.id.desc()).limit(1))).scalars().first()
        if not last or last.kind != "event":
            yield {"type": "done", "message_id": None}  # nothing new to respond to (or already answered)
            return
        async for ev in run_agent(ctx, conversation_id):
            yield ev


async def _run_tool_live(ctx: Ctx, call: ToolCall, conversation_id: int, turn: TurnState | None = None):
    """Run a tool in the background and yield its progress events as they happen, then its ToolResult."""
    queue: asyncio.Queue[dict] = asyncio.Queue()

    async def emit(ev: dict) -> None:
        await queue.put({**ev, "type": "browser", "call_id": call.id})

    task = asyncio.create_task(execute_tool(ctx, call, conversation_id, emit, turn))
    try:
        while not task.done() or not queue.empty():
            try:
                yield await asyncio.wait_for(queue.get(), 0.25)
            except asyncio.TimeoutError:
                pass
        yield task.result()
    finally:
        if not task.done():  # the client pressed Stop: stop the tool too
            task.cancel()


async def _save_assistant(ctx: Ctx, conv_id: int, text: str, calls: list[ToolCall]) -> int | None:
    if not text and not calls:
        return None
    async with ctx.sessionmaker() as db:
        m = Message(conversation_id=conv_id, role="assistant", content=text, tool_calls=[
            {"id": c.id, "name": c.name, "arguments": c.arguments, "extra": c.extra} for c in calls] or None)
        db.add(m)
        await db.commit()
        return m.id


async def add_user_message(ctx: Ctx, conv_id: int, text: str) -> None:
    async with ctx.sessionmaker() as db:
        conv = await db.get(Conversation, conv_id)
        db.add(Message(conversation_id=conv_id, role="user", content=text))
        conv.updated_at = utcnow()
        if conv.title == "New chat":
            conv.title = " ".join(text.split())[:60] or "New chat"
        await db.commit()
