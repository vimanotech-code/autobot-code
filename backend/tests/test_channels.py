import asyncio
import hashlib
import hmac
import json
import time

import httpx

from app.channels.base import chunk_text
from app.channels.telegram import TelegramAdapter
from tests.conftest import sse
from tests.test_agent_mail import FakeMail, final, tool_call  # noqa: F401  (fixtures below)
from tests.test_agent_mail import mail  # noqa: F401
from tests.test_api import events

SECRET = "app-secret"


def sign(body: bytes, secret=SECRET) -> dict:
    return {"x-hub-signature-256": "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(),
            "content-type": "application/json"}


def wa_payload(text, frm="15550001", mid="wamid.1"):
    return json.dumps({"entry": [{"changes": [{"value": {
        "contacts": [{"wa_id": frm, "profile": {"name": "Ann"}}],
        "messages": [{"id": mid, "from": frm, "type": "text", "text": {"body": text}}]}}]}]}).encode()


class GraphRecorder:
    def __init__(self, llm):
        self.llm, self.sent = llm, []

    def __call__(self, req):
        if "graph.facebook.com" in str(req.url):
            self.sent.append(json.loads(req.content)["text"]["body"])
            return httpx.Response(200, json={"messages": [{"id": "x"}]})
        return self.llm(req)


def setup_whatsapp(client, llm, allow=("15550001",)):
    rec = GraphRecorder(llm)
    client.ctx.http = httpx.AsyncClient(transport=httpx.MockTransport(rec))
    r = client.put("/api/channels/whatsapp", json={"enabled": True, "allow_list": list(allow), "config": {
        "phone_number_id": "123", "access_token": "tok", "app_secret": SECRET}})
    assert r.status_code == 200
    return rec, r.json()


def wait_for(cond, t=3):
    end = time.time() + t
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_chunk_text_respects_limit_and_loses_nothing():
    text = ("para one. " * 300 + "\n\n" + "word " * 900).strip()
    parts = chunk_text(text, 1000)
    assert all(len(p) <= 1000 for p in parts)
    assert " ".join(parts).split() == text.split()  # cuts happen at whitespace, nothing dropped


def test_whatsapp_config_hides_secrets_and_generates_verify_token(client, llm):
    _, view = setup_whatsapp(client, llm)
    assert "access_token" not in view["config"] and view["secrets_set"] == {
        "access_token": True, "app_secret": True, "verify_token": True}
    assert "app-secret" not in json.dumps(client.get("/api/channels").json())
    token = client.get("/api/channels/whatsapp/verify-token").json()["verify_token"]
    ok = client.get("/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": token, "hub.challenge": "42"}, headers={})
    assert ok.status_code == 200 and ok.text == "42"
    bad = client.get("/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "42"})
    assert bad.status_code == 403


def test_whatsapp_rejects_unsigned_and_forged_posts(client, llm):
    rec, _ = setup_whatsapp(client, llm)
    body = wa_payload("hi")
    no_auth = {"authorization": ""}  # webhooks carry no admin token
    assert client.post("/webhooks/whatsapp", content=body, headers={**no_auth}).status_code == 403
    assert client.post("/webhooks/whatsapp", content=body, headers=sign(body, "wrong")).status_code == 403
    time.sleep(0.2)
    assert rec.sent == []


def test_whatsapp_end_to_end_reply_dedupe_and_allowlist(client, provider, llm):
    rec, _ = setup_whatsapp(client, llm)
    llm.responses = [sse({"choices": [{"delta": {"content": "Hello Ann"}}]})]
    body = wa_payload("hello bot")
    assert client.post("/webhooks/whatsapp", content=body, headers=sign(body)).status_code == 200
    assert wait_for(lambda: rec.sent == ["Hello Ann"])
    client.post("/webhooks/whatsapp", content=body, headers=sign(body))  # Meta retry: same message id
    time.sleep(0.3)
    assert rec.sent == ["Hello Ann"] and len(llm.requests) == 1

    stranger = wa_payload("let me in", frm="15559999", mid="wamid.2")
    client.post("/webhooks/whatsapp", content=stranger, headers=sign(stranger))
    time.sleep(0.3)
    assert rec.sent == ["Hello Ann"] and len(llm.requests) == 1  # no reply, no LLM call
    pending = client.get("/api/channels").json()[1]["pending"]
    assert pending[0]["id"] == "15559999"
    # approving the pending sender via the API moves them off the pending list
    client.put("/api/channels/whatsapp", json={"enabled": True, "allow_list": ["15550001", "15559999"]})
    assert client.get("/api/channels").json()[1]["pending"] == []


def test_approve_command_runs_outside_the_model(client, provider, mail, llm):
    rec, _ = setup_whatsapp(client, llm)
    llm.responses = [tool_call("mail_send", {"to": "bob@x.com", "subject": "Subj", "body": "B"}), final("Queued.")]
    body = wa_payload("email bob")
    client.post("/webhooks/whatsapp", content=body, headers=sign(body))
    assert wait_for(lambda: any("/approve" in s for s in rec.sent))
    assert mail.sent == []
    ap_id = client.get("/api/approvals?status=pending").json()[0]["id"]
    n_llm = len(llm.requests)
    cmd = wa_payload(f"/approve {ap_id}", mid="wamid.9")
    client.post("/webhooks/whatsapp", content=cmd, headers=sign(cmd))
    assert wait_for(lambda: mail.sent == [("bob@x.com", "Subj", "B")])
    assert len(llm.requests) == n_llm  # the command never reached the LLM


def test_telegram_polling_roundtrip_and_token_not_logged(client, provider, llm, caplog):
    sent, calls, offsets = [], {"n": 0}, []

    async def tg(req):
        method = req.url.path.rsplit("/", 1)[1]
        body = json.loads(req.content or b"{}")
        if method == "getUpdates":
            calls["n"] += 1
            offsets.append(body.get("offset"))
            if calls["n"] == 1:
                return httpx.Response(200, json={"ok": True, "result": [{"update_id": 7, "message": {
                    "text": "ping", "chat": {"id": 55, "type": "private"}, "from": {"id": 55, "first_name": "Zed"}}}]})
            if calls["n"] == 2:
                return httpx.Response(500, text="boom")  # transient failure must not kill the loop
            await asyncio.sleep(0.05)  # a real long-poll blocks; don't let the mock spin the loop
            return httpx.Response(200, json={"ok": True, "result": []})
        if method == "sendMessage":
            sent.append(body["text"])
        return httpx.Response(200, json={"ok": True, "result": {"username": "bot"}})

    llm.responses = [sse({"choices": [{"delta": {"content": "pong"}}]})]
    client.ctx.http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: tg(r) if "api.telegram.org" in str(r.url) else llm(r)))
    client.put("/api/channels/telegram", json={"enabled": True, "allow_list": ["55"], "config": {"bot_token": "123:SECRETTOKEN"}})
    assert wait_for(lambda: sent == ["pong"], 5)
    assert wait_for(lambda: len(offsets) >= 3, 5)
    assert offsets[0] is None and offsets[1] == 8 and offsets[2] == 8  # acked update 7; kept offset across the 500
    assert "SECRETTOKEN" not in caplog.text
    assert client.post("/api/channels/telegram/test").json() == {"ok": True, "message": "Connected as @bot"}
    # status + sending from the UI (only to allow-listed chats)
    tgv = {c["kind"]: c for c in client.get("/api/channels").json()}["telegram"]
    assert tgv["running"] is True and "SECRETTOKEN" not in json.dumps(tgv)
    assert client.post("/api/channels/telegram/send", json={"chat_id": "55", "text": "hello from UI"}).json() == {"ok": True}
    assert wait_for(lambda: "hello from UI" in sent, 5)
    assert client.post("/api/channels/telegram/send", json={"chat_id": "99", "text": "x"}).status_code == 403
    client.put("/api/channels/telegram", json={"enabled": False, "allow_list": ["55"]})
    assert client.post("/api/channels/telegram/send", json={"chat_id": "55", "text": "x"}).status_code == 409
    assert {c["kind"]: c for c in client.get("/api/channels").json()}["telegram"]["running"] is False


def test_save_response_reports_running_after_reload(client, provider, llm):
    async def tg(req):
        await asyncio.sleep(0.05)
        return httpx.Response(200, json={"ok": True, "result": []})
    client.ctx.http = httpx.AsyncClient(transport=httpx.MockTransport(tg))
    v = client.put("/api/channels/telegram", json={"enabled": True, "allow_list": [], "config": {"bot_token": "1:T"}}).json()
    assert v["running"] is True
    assert client.put("/api/channels/telegram", json={"enabled": False, "allow_list": []}).json()["running"] is False


def test_telegram_broadcast_channel_post_check_and_validation(client, provider):
    sent, chats = [], {}

    async def tg(req):
        method, body = req.url.path.rsplit("/", 1)[1], json.loads(req.content or b"{}")
        if method == "getUpdates":
            await asyncio.sleep(0.05)
            return httpx.Response(200, json={"ok": True, "result": []})
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"id": 9, "username": "bot"}})
        if method == "getChat":
            if body["chat_id"] == "@missing":
                return httpx.Response(400, json={"ok": False, "description": "Bad Request: chat not found"})
            return httpx.Response(200, json={"ok": True, "result": {"title": "News", "type": "channel"}})
        if method == "getChatMember":
            admin = body["chat_id"] == "@mychannel"
            return httpx.Response(200, json={"ok": True, "result": {"status": "administrator" if admin else "member", "can_post_messages": admin}})
        if method == "sendMessage":
            sent.append((body["chat_id"], body["text"]))
        return httpx.Response(200, json={"ok": True, "result": {}})
    client.ctx.http = httpx.AsyncClient(transport=httpx.MockTransport(tg))
    cfg = {"bot_token": "1:T", "broadcast_channels": "mychannel, https://t.me/other_chan\n-1001234567890"}
    v = client.put("/api/channels/telegram", json={"enabled": True, "allow_list": ["55"], "config": cfg}).json()
    assert v["broadcast"] == ["@mychannel", "@other_chan", "-1001234567890"]  # normalised
    assert client.put("/api/channels/telegram", json={"enabled": True, "allow_list": [], "config": {"broadcast_channels": "not a channel!"}}).status_code == 422
    chk = lambda c: client.post("/api/channels/telegram/check-channel", json={"chat_id": c}).json()  # noqa: E731
    assert chk("@mychannel")["ok"] and "News" in chk("@mychannel")["message"]
    assert not chk("@other_chan")["ok"] and "Post messages" in chk("@other_chan")["message"]
    client.put("/api/channels/telegram", json={"enabled": True, "allow_list": ["55"], "config": {"broadcast_channels": "@missing"}})
    assert "not found" in chk("@missing")["message"]
    client.put("/api/channels/telegram", json={"enabled": True, "allow_list": ["55"], "config": {"broadcast_channels": "@mychannel"}})
    assert client.post("/api/channels/telegram/send", json={"chat_id": "@mychannel", "text": "daily digest"}).json() == {"ok": True}
    assert sent == [("@mychannel", "daily digest")]
    assert client.post("/api/channels/telegram/send", json={"chat_id": "@stranger", "text": "x"}).status_code == 403


def test_web_chat_approval_is_pushed_to_telegram_and_button_tap_sends(client, provider, mail, llm):
    sent, answered, edits, cb_queue = [], [], [], []
    state = {"polls": 0}

    async def tg(req):
        method, body = req.url.path.rsplit("/", 1)[1], json.loads(req.content or b"{}")
        if method == "getUpdates":
            state["polls"] += 1
            await asyncio.sleep(0.05)
            return httpx.Response(200, json={"ok": True, "result": [cb_queue.pop(0)] if cb_queue else []})
        if method == "sendMessage":
            sent.append(body)
        if method == "answerCallbackQuery":
            answered.append(body["text"])
        if method == "editMessageText":
            edits.append(body)
        return httpx.Response(200, json={"ok": True, "result": {"username": "bot"}})

    def route(r):
        return tg(r) if "api.telegram.org" in str(r.url) else llm(r)
    client.ctx.http = httpx.AsyncClient(transport=httpx.MockTransport(route))
    # notify settings point at a channel that is not running (like WhatsApp unconfigured) -> falls back to Telegram
    client.put("/api/settings/agent", json={"notify_channel": "whatsapp", "notify_chat_id": "123"})
    client.put("/api/channels/telegram", json={"enabled": True, "allow_list": ["55"], "config": {"bot_token": "1:T"}})

    llm.responses = [tool_call("mail_send", {"to": "bob@x.com", "subject": "Hi", "body": "Yo"}), final("Waiting for approval.")]
    evs = events(client.post("/api/chat", json={"content": "email bob"}))
    ap_id = [e for e in evs if e["type"] == "approval"][0]["id"]
    push = [m for m in sent if "reply_markup" in m][0]
    assert push["chat_id"] == "55" and "bob@x.com" in push["text"]
    assert [b["callback_data"] for b in push["reply_markup"]["inline_keyboard"][0]] == [f"ap:{ap_id}:y", f"ap:{ap_id}:n"]

    # a stranger tapping the button is refused and nothing is sent
    cb = lambda uid: {"update_id": uid, "callback_query": {"id": f"cb{uid}", "from": {"id": 99 if uid == 1 else 55},  # noqa: E731
                      "data": f"ap:{ap_id}:y", "message": {"message_id": 7, "chat": {"id": 55, "type": "private"}}}}
    cb_queue.append(cb(1))
    assert wait_for(lambda: "Not authorized" in answered, 5) and mail.sent == []
    # the owner taps Approve: email goes out and the message is updated
    cb_queue.append(cb(2))
    assert wait_for(lambda: len(mail.sent) == 1, 5)
    assert wait_for(lambda: edits and "approved" in edits[0]["text"], 5)
    assert edits[0]["reply_markup"] == {"inline_keyboard": []}
