import time
from urllib.parse import parse_qs, urlparse

import httpx

from app.modules.mail.oauth import build_auth_url, finish_auth, token_getter
from app.modules.mail.models import MailAccount


def test_gmail_connect_flow_pkce_and_encrypted_tokens(client, tmp_path):
    calls = []

    def handler(req):
        calls.append(req)
        if "oauth2.googleapis.com/token" in str(req.url):
            return httpx.Response(200, json={"access_token": "AT", "refresh_token": "RT", "expires_in": 3600})
        return httpx.Response(200, json={"email": "me@gmail.com"})

    client.ctx.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    # cannot start without app credentials
    assert client.post("/api/mail/gmail/connect").status_code == 422
    client.put("/api/mail/apps/gmail", json={"client_id": "cid", "client_secret": "csecret"})
    assert "csecret" not in str(client.get("/api/mail").json())
    url = client.post("/api/mail/gmail/connect").json()["auth_url"]
    q = parse_qs(urlparse(url).query)
    assert q["code_challenge_method"] == ["S256"] and q["access_type"] == ["offline"]
    assert q["redirect_uri"] == ["http://localhost:8000/api/oauth/gmail/callback"]
    assert "gmail.send" in q["scope"][0]

    r = client.get("/api/oauth/gmail/callback", params={"code": "abc", "state": q["state"][0]}, follow_redirects=False, headers={"authorization": ""})
    assert r.status_code in (302, 307) and "connected=me%40gmail.com" in r.headers["location"].replace("@", "%40")
    form = calls[0].content.decode()
    assert "code_verifier=" in form and "client_secret=csecret" in form
    assert client.get("/api/mail").json()["accounts"][0]["email"] == "me@gmail.com"
    raw = (tmp_path / "autobot.db").read_bytes()
    assert b"refresh_token" not in raw and b"csecret" not in raw  # neither tokens nor client secret in clear
    import asyncio
    from app.modules.mail.models import MailAccount

    async def stored():
        async with client.ctx.sessionmaker() as db:
            return client.ctx.vault.decrypt_json((await db.get(MailAccount, 1)).tokens_enc)
    assert client.portal.call(stored)["refresh_token"] == "RT"  # ...but it round-trips through the vault
    # state is single use
    r2 = client.get("/api/oauth/gmail/callback", params={"code": "abc", "state": q["state"][0]}, follow_redirects=False, headers={"authorization": ""})
    assert "error=" in r2.headers["location"]


def test_refresh_token_used_when_access_token_expired(client):
    seen = []

    def handler(req):
        seen.append(req.content.decode())
        return httpx.Response(200, json={"access_token": "NEW", "expires_in": 3600})

    client.ctx.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client.put("/api/mail/apps/outlook", json={"client_id": "cid"})

    async def go():
        ctx = client.ctx
        async with ctx.sessionmaker() as db:
            acc = MailAccount(kind="outlook", email="a@b.com", tokens_enc=ctx.vault.encrypt_json(
                {"access_token": "OLD", "refresh_token": "RT1", "expires_at": time.time() - 10}))
            db.add(acc)
            await db.commit()
        tok = await token_getter(ctx, acc.id)()
        again = await token_getter(ctx, acc.id)()  # cached, no second refresh
        async with ctx.sessionmaker() as db:
            stored = ctx.vault.decrypt_json((await db.get(MailAccount, acc.id)).tokens_enc)
        return tok, again, stored
    tok, again, stored = client.portal.call(go)
    assert tok == again == "NEW" and len(seen) == 1 and "grant_type=refresh_token" in seen[0]
    assert stored["refresh_token"] == "RT1"  # provider omitted a new one: keep the old
