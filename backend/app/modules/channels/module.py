"""Telegram and WhatsApp: inbound handling, allow-lists, push notifications and the new-mail watcher."""
import asyncio

from . import models  # noqa: F401
from .mail_alerts import run_poller
from .manager import ChannelManager
from .notify import register as register_notifications
from .router import router
from .webhooks import router as webhooks_router

# The channels router must come before the approvals router: it owns /approvals/{id}/notify, which the
# approvals module's /approvals/{id}/{decision} would otherwise swallow.
routers = [webhooks_router, router]


def register(ctx) -> None:
    ctx.channels = ChannelManager(ctx)
    register_notifications(ctx)


async def start(ctx) -> list[asyncio.Task]:
    await ctx.channels.reload()
    return [asyncio.create_task(run_poller(ctx))]


async def stop(ctx, tasks: list[asyncio.Task]) -> None:
    for t in tasks:
        t.cancel()
    await ctx.channels.stop()
