"""Shared application context (one per app instance, so tests can build isolated ones)."""
from __future__ import annotations

import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .config import Settings
from .db import Setting
from .events import Events
from .security import Vault


DEFAULT_SYSTEM_PROMPT = (
    "You are Autobot, a helpful personal automation assistant. Be concise and accurate. "
    "You can reach the user through a web chat, Telegram and WhatsApp, and you may be able to "
    "read and send email through connected mailboxes and search and browse the web using tools."
)

AGENT_DEFAULTS: dict[str, Any] = {
    "system_prompt": DEFAULT_SYSTEM_PROMPT,
    "default_provider_id": None,
    "default_model": None,
    "temperature": None,
    "max_tokens": 4096,
    "mail_tools_enabled": True,
    "web_tools_enabled": True,
    "connector_tools_enabled": True,
    "max_connector_calls_per_turn": 20,  # connector tool calls (run or sent for approval) per message
    "max_connector_tools": 40,  # connector tools offered per turn (the provider's own limit also applies)
    # After approvals decided for a Telegram/WhatsApp chat, let the assistant reply there on its own. Off: the
    # outcome is in the chat's history and the assistant sees it with the next message (approving never calls the LLM).
    "resume_channel_chats": False,
    "notify_new_mail": False,
    "notify_channel": "telegram",
    "notify_chat_id": "",
}


@dataclass
class Ctx:
    settings: Settings
    vault: Vault
    sessionmaker: async_sessionmaker[AsyncSession]
    http: httpx.AsyncClient
    admin_token: str
    events: Events = field(default_factory=Events)
    channels: Any = None  # set by the channels module (ChannelManager); kernel must not import feature modules
    oauth_states: dict[str, dict] = field(default_factory=dict)
    seen_messages: "OrderedDict[str, None]" = field(default_factory=OrderedDict)  # webhook retry dedupe
    state: dict[str, Any] = field(default_factory=dict)  # runtime state of feature modules, keyed "<module>.<name>"

    async def get_setting(self, key: str, default: dict | None = None) -> dict:
        async with self.sessionmaker() as db:
            row = await db.get(Setting, key)
            return dict(row.value) if row else dict(default or {})

    async def set_setting(self, key: str, value: dict) -> None:
        async with self.sessionmaker() as db:
            row = await db.get(Setting, key)
            if row:
                row.value = value
            else:
                db.add(Setting(key=key, value=value))
            await db.commit()

    async def agent_settings(self) -> dict:
        return {**AGENT_DEFAULTS, **await self.get_setting("agent")}

    def purge_oauth_states(self) -> None:
        now = time.time()
        for k in [k for k, v in self.oauth_states.items() if v["exp"] < now]:
            self.oauth_states.pop(k, None)
