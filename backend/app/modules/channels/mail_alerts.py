"""Optional background watcher: notifies a chat when new unread mail arrives (sender + subject only,
never the body, so a hostile email cannot reach the model through this path)."""
from __future__ import annotations

import asyncio
import logging

from ...kernel.context import Ctx
from ..mail.accounts import list_accounts
from ..mail.factory import mail_client
from .notify import notify_target

log = logging.getLogger("autobot.mail")


async def run_poller(ctx: Ctx) -> None:
    seen: dict[int, set[str]] = {}
    while True:
        await asyncio.sleep(ctx.settings.mail_poll_seconds)
        try:
            s = await ctx.agent_settings()
            target = await notify_target(ctx) if s.get("notify_new_mail") and ctx.channels else None
            if not target:
                continue
            for acc in await list_accounts(ctx):
                msgs = await mail_client(ctx, acc).list_messages(None, 10, True)
                ids = {m.id for m in msgs}
                first = acc.id not in seen
                new = [m for m in msgs if m.id not in seen.get(acc.id, set())]
                seen[acc.id] = ids | seen.get(acc.id, set())
                if first:  # don't announce the backlog on startup
                    continue
                for m in new[:5]:
                    await ctx.channels.send(target[0], target[1],
                                            f"New mail on {acc.email}\nFrom: {m.sender}\nSubject: {m.subject}")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("mail poll failed: %s", type(exc).__name__)
