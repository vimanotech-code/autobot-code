"""Approve (and execute) or reject a pending request. Only called from trusted code paths: the web UI
button and the /approve command of an allow-listed sender - never from model output."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from ...kernel.context import Ctx
from ..mail.factory import mail_client
from ..mail.models import MailAccount
from .models import Approval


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
