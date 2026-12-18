"""WhatsApp via the official Meta Cloud API (webhook in, Graph API out).

Deliberately NOT using unofficial WhatsApp-Web libraries (Baileys / whatsapp-web.js): they violate
WhatsApp's terms and accounts get banned. Add a different ChannelAdapter if you accept that risk."""
from __future__ import annotations

import hashlib
import hmac

import httpx

from .base import ChannelAdapter, chunk_text


def verify_signature(app_secret: str, body: bytes, header: str | None) -> bool:
    if not app_secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[7:])


def parse_webhook(payload: dict) -> list[dict]:
    """Return [{id, from, name, text}] for inbound text messages."""
    out = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            v = change.get("value", {})
            names = {c.get("wa_id"): (c.get("profile") or {}).get("name", "") for c in v.get("contacts", [])}
            for m in v.get("messages", []):
                if m.get("type") == "text":
                    out.append({"id": m["id"], "from": m["from"], "name": names.get(m["from"], ""),
                                "text": m["text"]["body"]})
    return out


class WhatsAppAdapter(ChannelAdapter):
    kind = "whatsapp"

    def __init__(self, http: httpx.AsyncClient, cfg: dict, graph_base: str = "https://graph.facebook.com"):
        self.http, self.cfg = http, cfg
        v = cfg.get("api_version") or "v23.0"
        self.base = f"{graph_base}/{v}"

    @property
    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.cfg.get('access_token', '')}"}

    async def start(self) -> None:  # webhook-driven; nothing to run
        return None

    async def stop(self) -> None:
        return None

    async def check(self) -> str:
        r = await self.http.get(f"{self.base}/{self.cfg.get('phone_number_id')}",
                                params={"fields": "display_phone_number,verified_name"}, headers=self.headers)
        if r.status_code >= 400:
            raise RuntimeError(f"WhatsApp API {r.status_code}: {r.text[:300]}")
        d = r.json()
        return f"{d.get('verified_name', '')} {d.get('display_phone_number', '')}".strip()

    async def send_text(self, chat_id: str, text: str) -> None:
        for part in chunk_text(text, 3900):
            r = await self.http.post(f"{self.base}/{self.cfg['phone_number_id']}/messages", headers=self.headers,
                                     json={"messaging_product": "whatsapp", "to": chat_id, "type": "text",
                                           "text": {"body": part, "preview_url": False}})
            if r.status_code >= 400:
                raise RuntimeError(f"WhatsApp send failed {r.status_code}: {r.text[:300]}")
