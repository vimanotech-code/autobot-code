"""Approve (and execute) or reject a pending request. Only called from trusted code paths: the web UI
button and the /approve command of an allow-listed sender - never from model output."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import select, update

from ...kernel.context import Ctx
from ...kernel.events import APPROVAL_DECIDED
from ..connectors.service import execute, recheck_approval
from ..mail.factory import mail_client
from ..mail.models import MailAccount
from .models import Approval


def describe(action: str, payload: dict, limit: int = 700) -> str:
    """One readable description of a request, for chat channels and phone notifications."""
    if action == "connector_tool":
        args = json.dumps(payload.get("arguments") or {}, ensure_ascii=False, indent=1)
        return (f"Run {payload.get('connector')} → {payload.get('tool')}\n"
                f"Arguments: {args[:limit]}{'…' if len(args) > limit else ''}")
    body = (payload.get("body") or "").strip()
    return (f"Send email to: {payload.get('to')}\nSubject: {payload.get('subject')}\n\n"
            f"{body[:limit]}{'…' if len(body) > limit else ''}")


async def decide_approval(ctx: Ctx, approval_id: int, approve: bool) -> Approval:
    """Decide a pending request. Every entry point (web, API, Telegram, WhatsApp) comes through here.

    The decision is claimed with one conditional UPDATE (pending -> running / rejected), so of any number of
    concurrent decisions exactly one wins and the action runs at most once. Statuses: pending -> running ->
    approved | failed | unknown (the action may have run but its reply was lost) | invalidated (the configuration
    changed after the request, so it no longer authorizes the action), or pending -> rejected."""
    claimed = "running" if approve else "rejected"
    async with ctx.sessionmaker() as db:
        res = await db.execute(
            update(Approval).where(Approval.id == approval_id, Approval.status == "pending")
            .values(status=claimed, decided_at=datetime.now(timezone.utc),
                    result=None if approve else "Rejected by user"))
        await db.commit()
        ap = await db.get(Approval, approval_id, populate_existing=True)
        if not ap:
            raise LookupError("Approval not found")
        if res.rowcount != 1:
            raise ValueError(f"Approval #{ap.id} is already {ap.status}")
    if approve:
        status, result = await _run(ctx, ap)
        async with ctx.sessionmaker() as db:
            await db.execute(update(Approval).where(Approval.id == approval_id, Approval.status == "running")
                             .values(status=status, result=result))
            await db.commit()
            ap = await db.get(Approval, approval_id, populate_existing=True)
    # Whoever cares (chat records the outcome in the conversation) subscribes; a failing listener never undoes it.
    await ctx.events.emit(APPROVAL_DECIDED, approval_id=ap.id, conversation_id=ap.conversation_id, status=ap.status,
                          result=ap.result or "", action=ap.action, payload=dict(ap.payload or {}))
    return ap


async def _run(ctx: Ctx, ap: Approval) -> tuple[str, str]:
    """Execute a claimed request once. Returns (final status, result text)."""
    if ap.action == "connector_tool":
        if reason := await recheck_approval(ctx, ap.payload or {}):
            return "invalidated", f"Not run: {reason}."
        try:
            o = await execute(ctx, int(ap.payload["connector_id"]), ap.payload["tool"],
                              ap.payload.get("arguments") or {}, idempotency_key=f"vrik-approval-{ap.id}",
                              expect_uid=ap.payload.get("connector_uid"))
        except Exception as exc:
            return "unknown", f"{type(exc).__name__}: {exc}"[:500]
        return ("unknown" if o.uncertain else "failed" if o.is_error else "approved"), o.text[:4000]
    async with ctx.sessionmaker() as db:
        acc = (await db.execute(select(MailAccount).where(MailAccount.email == ap.account_email))).scalars().first()
    if not acc:
        return "failed", "Mailbox no longer connected"
    try:
        await mail_client(ctx, acc).send(ap.payload["to"], ap.payload["subject"], ap.payload["body"])
        return "approved", "Sent"
    except Exception as exc:
        return "failed", f"{type(exc).__name__}: {exc}"[:500]
