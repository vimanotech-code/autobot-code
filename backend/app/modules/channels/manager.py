from __future__ import annotations

import logging
import re

from ...kernel.context import Ctx
from .models import ChannelConfig
from .base import ChannelAdapter
from .handler import handle_callback, handle_inbound
from .telegram import TelegramAdapter
from .whatsapp import WhatsAppAdapter

log = logging.getLogger("autobot.channels")

# Secret fields are write-only through the API (never returned).
SECRET_FIELDS = {"telegram": ["bot_token"], "whatsapp": ["access_token", "app_secret", "verify_token"]}
PUBLIC_FIELDS = {"telegram": ["broadcast_channels"], "whatsapp": ["phone_number_id", "api_version"]}


_USERNAME = re.compile(r"^@[A-Za-z][A-Za-z0-9_]{3,31}$")


def parse_targets(raw: str | None) -> list[str]:
    """Telegram channel targets: '@name' or a numeric id like -1001234567890 (comma/space/newline separated)."""
    out: list[str] = []
    for tok in re.split(r"[\s,;]+", (raw or "").strip()):
        if not tok:
            continue
        tok = tok.removeprefix("https://t.me/").removeprefix("t.me/")
        if re.fullmatch(r"-?\d+", tok) or _USERNAME.match(tok):
            out.append(tok)
        elif _USERNAME.match("@" + tok):
            out.append("@" + tok)
        else:
            raise ValueError(f"'{tok}' is not a valid channel. Use @channelname or a numeric id like -1001234567890.")
    return list(dict.fromkeys(out))


class ChannelManager:
    def __init__(self, ctx: Ctx):
        self.ctx = ctx
        self.adapters: dict[str, ChannelAdapter] = {}
        self.start_errors: dict[str, str] = {}

    async def _on_message(self, adapter, chat_id, sender_id, name, text):
        try:
            await handle_inbound(self.ctx, adapter, chat_id, sender_id, name, text)
        except Exception:
            log.exception("inbound handler failed")

    async def _on_callback(self, adapter, chat_id, sender_id, data, cb_id, message_id):
        await handle_callback(self.ctx, adapter, chat_id, sender_id, data, cb_id, message_id)

    def build(self, kind: str, cfg: dict) -> ChannelAdapter:
        if kind == "telegram":
            return TelegramAdapter(self.ctx.http, cfg["bot_token"], self._on_message, on_callback=self._on_callback)
        if kind == "whatsapp":
            return WhatsAppAdapter(self.ctx.http, cfg)
        raise ValueError(kind)

    async def reload(self) -> None:
        await self.stop()
        self.start_errors.clear()
        async with self.ctx.sessionmaker() as db:
            from sqlalchemy import select
            rows = list((await db.execute(select(ChannelConfig))).scalars())
        for row in rows:
            if not row.enabled or not row.config_enc:
                continue
            cfg = self.ctx.vault.decrypt_json(row.config_enc)
            try:
                ad = self.build(row.kind, cfg)
                await ad.start()
                self.adapters[row.kind] = ad
            except Exception as exc:
                log.warning("Could not start %s: %s", row.kind, type(exc).__name__)
                self.start_errors[row.kind] = f"{type(exc).__name__}: {str(exc)[:200]}"

    async def stop(self) -> None:
        for ad in self.adapters.values():
            await ad.stop()
        self.adapters.clear()

    async def send(self, kind: str, chat_id: str, text: str) -> None:
        ad = self.adapters.get(kind)
        if ad:
            await ad.send_text(chat_id, text)
