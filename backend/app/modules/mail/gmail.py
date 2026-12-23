from __future__ import annotations

import asyncio
import base64
import re
from email.message import EmailMessage
from html import unescape
from typing import Awaitable, Callable

import httpx

from .base import MailClient, MailError, MailMessage

API = "https://gmail.googleapis.com/gmail/v1/users/me"


def _b64(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")


def _strip_html(html: str) -> str:
    html = re.sub(r"(?is)<(script|style).*?</\1>", "", html)
    return re.sub(r"\n{3,}", "\n\n", unescape(re.sub(r"<[^>]+>", " ", html))).strip()


def extract_body(payload: dict) -> str:
    plain, html = [], []

    def walk(p: dict):
        mime, data = p.get("mimeType", ""), (p.get("body") or {}).get("data")
        if data and mime == "text/plain":
            plain.append(_b64(data))
        elif data and mime == "text/html":
            html.append(_b64(data))
        for sub in p.get("parts") or []:
            walk(sub)

    walk(payload)
    return "\n".join(plain) or _strip_html("\n".join(html))


def _msg(d: dict, with_body: bool) -> MailMessage:
    h = {x["name"].lower(): x["value"] for x in d.get("payload", {}).get("headers", [])}
    return MailMessage(
        id=d["id"], sender=h.get("from", ""), to=h.get("to", ""), subject=h.get("subject", "(no subject)"),
        date=h.get("date", ""), snippet=d.get("snippet", ""), unread="UNREAD" in d.get("labelIds", []),
        body=extract_body(d["payload"]) if with_body else "")


class GmailClient(MailClient):
    def __init__(self, http: httpx.AsyncClient, token: Callable[[], Awaitable[str]], email: str):
        self.http, self.token, self.email = http, token, email

    async def _req(self, method: str, path: str, **kw) -> dict:
        r = await self.http.request(method, f"{API}{path}", headers={
            "Authorization": f"Bearer {await self.token()}"}, **kw)
        if r.status_code >= 400:
            raise MailError(f"Gmail API {r.status_code}: {r.text[:300]}")
        return r.json()

    async def list_messages(self, query, limit, unread_only):
        q = " ".join(x for x in [query or "", "is:unread" if unread_only else ""] if x)
        params = {"maxResults": limit, "labelIds": "INBOX" if not query else None, "q": q or None}
        listing = await self._req("GET", "/messages", params={k: v for k, v in params.items() if v})
        ids = [m["id"] for m in listing.get("messages", [])]
        full = await asyncio.gather(*[self._req("GET", f"/messages/{i}", params=[
            ("format", "metadata"), ("metadataHeaders", "From"), ("metadataHeaders", "To"),
            ("metadataHeaders", "Subject"), ("metadataHeaders", "Date")]) for i in ids])
        return [_msg(d, False) for d in full]

    async def get_message(self, message_id):
        return _msg(await self._req("GET", f"/messages/{message_id}", params={"format": "full"}), True)

    async def send(self, to, subject, body):
        m = EmailMessage()
        m["To"], m["Subject"], m["From"] = to, subject, self.email
        m.set_content(body)
        raw = base64.urlsafe_b64encode(m.as_bytes()).decode()
        res = await self._req("POST", "/messages/send", json={"raw": raw})
        return res.get("id", "")
