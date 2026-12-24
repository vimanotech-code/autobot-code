"""Approve (and execute) or reject a pending request. Only called from trusted code paths: the web UI
button and the /approve command of an allow-listed sender - never from model output."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import select

from ...kernel.context import Ctx
from ..connectors.service import call_tool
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
    async with ctx.sessionmaker() as db:
        ap = await db.get(Approval, approval_id)
        if not ap:
            raise LookupError("Approval not found")
        if ap.status != "pending":
            raise ValueError(f"Approval #{ap.id} is already {ap.status}")
        ap.decided_at = datetime.now(timezone.utc)
        if not approve:
            ap.status, ap.result = "rejected", "Rejected by user"
        elif ap.action == "connector_tool":
            try:
                text, is_error = await call_tool(ctx, int(ap.payload["connector_id"]), ap.payload["tool"],
                                                 ap.payload.get("arguments") or {})
                ap.status, ap.result = ("failed" if is_error else "approved"), text[:4000]
            except Exception as exc:
                ap.status, ap.result = "failed", f"{type(exc).__name__}: {exc}"[:500]
        else:
            acc = (await db.execute(select(MailAccount).where(
                MailAccount.email == ap.account_email))).scalars().first()
            if not acc:
                ap.status, ap.result = "failed", "Mailbox no longer connected"
            else:
                try:
                    await mail_client(ctx, acc).send(ap.payload["to"], ap.payload["subject"], ap.payload["body"])
                    ap.status, ap.result = "approved", "Sent"
                except Exception as exc:
                    ap.status, ap.result = "failed", f"{type(exc).__name__}: {exc}"[:500]
        await db.commit()
        await db.refresh(ap)
        return ap
