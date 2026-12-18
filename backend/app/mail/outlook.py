from __future__ import annotations

from typing import Awaitable, Callable

import httpx

from .base import MailClient, MailError, MailMessage

API = "https://graph.microsoft.com/v1.0"
FIELDS = "id,subject,from,toRecipients,receivedDateTime,bodyPreview,isRead"


def _addr(x: dict | None) -> str:
    ea = (x or {}).get("emailAddress", {})
    return f"{ea.get('name', '')} <{ea.get('address', '')}>".strip()


def _msg(d: dict, body: str = "") -> MailMessage:
    return MailMessage(
        id=d["id"], sender=_addr(d.get("from")), to=", ".join(_addr(r) for r in d.get("toRecipients", [])),
        subject=d.get("subject") or "(no subject)", date=d.get("receivedDateTime", ""),
        snippet=d.get("bodyPreview", ""), body=body, unread=not d.get("isRead", True))


class OutlookClient(MailClient):
    def __init__(self, http: httpx.AsyncClient, token: Callable[[], Awaitable[str]]):
        self.http, self.token = http, token

    async def _req(self, method: str, path: str, ok_empty=False, **kw):
        headers = {"Authorization": f"Bearer {await self.token()}", **kw.pop("headers", {})}
        r = await self.http.request(method, f"{API}{path}", headers=headers, **kw)
        if r.status_code >= 400:
            raise MailError(f"Microsoft Graph {r.status_code}: {r.text[:300]}")
        return {} if ok_empty or not r.content else r.json()

    async def list_messages(self, query, limit, unread_only):
        params: dict = {"$top": limit, "$select": FIELDS}
        headers = {}
        if query:
            # $search cannot be combined with $orderby/$filter in Graph.
            params["$search"] = '"' + query.replace('"', "") + '"'
            headers["ConsistencyLevel"] = "eventual"
            path = "/me/messages"
        else:
            path = "/me/mailFolders/inbox/messages"
            if unread_only:
                params["$filter"] = "isRead eq false"  # Graph rejects this + $orderby; sort locally
            else:
                params["$orderby"] = "receivedDateTime desc"
        items = (await self._req("GET", path, params=params, headers=headers)).get("value", [])
        msgs = [_msg(d) for d in items]
        if query and unread_only:
            msgs = [m for m in msgs if m.unread]
        return sorted(msgs, key=lambda m: m.date, reverse=True)

    async def get_message(self, message_id):
        d = await self._req("GET", f"/me/messages/{message_id}",
                            params={"$select": FIELDS + ",body"},
                            headers={"Prefer": 'outlook.body-content-type="text"'})
        return _msg(d, (d.get("body") or {}).get("content", ""))

    async def send(self, to, subject, body):
        recipients = [{"emailAddress": {"address": a.strip()}} for a in to.split(",") if a.strip()]
        await self._req("POST", "/me/sendMail", ok_empty=True, json={"message": {
            "subject": subject, "body": {"contentType": "Text", "content": body},
            "toRecipients": recipients}, "saveToSentItems": True})
        return "sent"
