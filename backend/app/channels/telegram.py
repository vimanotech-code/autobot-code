"""Telegram via the Bot API using long polling (no public URL needed)."""
from __future__ import annotations

import asyncio
import logging

import httpx

from .base import ChannelAdapter, chunk_text

log = logging.getLogger("autobot.telegram")


class TelegramAdapter(ChannelAdapter):
    kind = "telegram"

    def __init__(self, http: httpx.AsyncClient, token: str, on_message, api_base: str = "https://api.telegram.org",
                 on_callback=None):
        self.http, self.token, self.on_message, self.on_callback = http, token, on_message, on_callback
        self.base = f"{api_base}/bot{token}"
        self._task: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()
        self.last_error: str | None = None  # shown on the Channels page; never contains the token

    async def _call(self, method: str, _http_timeout: float = 20, **params) -> dict:
        params = {k: v for k, v in params.items() if v is not None}
        r = await self.http.post(f"{self.base}/{method}", json=params, timeout=_http_timeout)
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram {method}: {data.get('description', r.status_code)}")
        return data["result"]

    async def check(self) -> str:
        me = await self._call("getMe")
        return f"@{me.get('username')}"

    async def check_chat(self, chat_id: str) -> str:
        """Verify the bot can post in a channel/group; raise with a plain-language reason otherwise."""
        try:
            chat = await self._call("getChat", chat_id=chat_id)
        except RuntimeError as exc:
            raise RuntimeError("Channel not found. Check the @name, and add the bot to the channel as an administrator.") from exc
        me = await self._call("getMe")
        member = await self._call("getChatMember", chat_id=chat_id, user_id=me["id"])
        title = chat.get("title") or chat_id
        if chat.get("type") == "channel":
            if member.get("status") != "administrator" or not member.get("can_post_messages"):
                raise RuntimeError(f"'{title}' found, but the bot is not an administrator with the 'Post messages' right.")
        elif member.get("status") in ("left", "kicked"):
            raise RuntimeError(f"'{title}' found, but the bot is not a member.")
        return f"{title} ({chat.get('type')})"

    async def start(self) -> None:
        self._task = asyncio.create_task(self._poll(), name="telegram-poll")

    async def stop(self) -> None:
        for t in [self._task, *self._tasks]:
            if t:
                t.cancel()
        await asyncio.gather(*[t for t in [self._task, *self._tasks] if t], return_exceptions=True)

    async def _poll(self) -> None:
        offset, backoff = None, 1
        try:
            await self._call("deleteWebhook")  # polling and webhooks are mutually exclusive
        except Exception as exc:
            log.warning("deleteWebhook failed: %s", exc)
        while True:
            try:
                updates = await self._call("getUpdates", _http_timeout=45, offset=offset, timeout=30,
                                           allowed_updates=["message", "callback_query"])
                backoff = 1
                self.last_error = None
                for u in updates:
                    offset = u["update_id"] + 1
                    cb = u.get("callback_query")
                    if cb and self.on_callback:  # a tap on an Approve / Reject button
                        cmsg = cb.get("message") or {}
                        t = asyncio.create_task(self.on_callback(
                            self, str((cmsg.get("chat") or {}).get("id")), str((cb.get("from") or {}).get("id")),
                            cb.get("data") or "", cb["id"], cmsg.get("message_id")))
                        self._tasks.add(t)
                        t.add_done_callback(self._tasks.discard)
                        continue
                    msg = u.get("message") or {}
                    if msg.get("text") and msg.get("chat", {}).get("type") == "private":
                        sender = msg.get("from", {})
                        t = asyncio.create_task(self.on_message(
                            self, str(msg["chat"]["id"]), str(sender.get("id")),
                            sender.get("first_name") or sender.get("username") or "", msg["text"]))
                        self._tasks.add(t)
                        t.add_done_callback(self._tasks.discard)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # Never log self.base: it contains the bot token.
                log.warning("Telegram poll error (%s); retrying in %ss", type(exc).__name__, backoff)
                self.last_error = (f"{type(exc).__name__}: {str(exc)[:150]}" if isinstance(exc, RuntimeError)
                                   else f"{type(exc).__name__} (network)")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    async def send_text(self, chat_id: str, text: str) -> None:
        for part in chunk_text(text, 4000):
            await self._call("sendMessage", chat_id=chat_id, text=part, disable_web_page_preview=True)

    async def send_approval(self, chat_id: str, approval_id: int, text: str) -> None:
        keyboard = {"inline_keyboard": [[
            {"text": "✅ Approve & send", "callback_data": f"ap:{approval_id}:y"},
            {"text": "❌ Reject", "callback_data": f"ap:{approval_id}:n"}]]}
        await self._call("sendMessage", chat_id=chat_id, text=text[:4000], reply_markup=keyboard,
                         disable_web_page_preview=True)

    async def answer_callback(self, callback_id: str, text: str) -> None:
        await self._call("answerCallbackQuery", callback_query_id=callback_id, text=text[:190])

    async def edit_text(self, chat_id: str, message_id: int | None, text: str) -> None:
        if message_id is not None:  # also drops the buttons
            await self._call("editMessageText", chat_id=chat_id, message_id=message_id, text=text[:4000],
                             reply_markup={"inline_keyboard": []})

    async def typing(self, chat_id: str) -> None:
        try:
            await self._call("sendChatAction", chat_id=chat_id, action="typing")
        except Exception:
            pass
