"""OAuth 2.0 authorization-code + PKCE for Gmail and Microsoft Graph, with automatic token refresh."""
from __future__ import annotations

import base64
import hashlib
import secrets
import time
from typing import Awaitable, Callable
from urllib.parse import urlencode

import httpx
from sqlalchemy import select

from ...kernel.context import Ctx
from .models import MailAccount
from .base import MailError

PROVIDERS = {
    "gmail": {
        "auth_url": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_url": "https://oauth2.googleapis.com/token",
        "scopes": ["openid", "email", "https://www.googleapis.com/auth/gmail.readonly",
                   "https://www.googleapis.com/auth/gmail.send"],
        "extra": {"access_type": "offline", "prompt": "consent"},
        "profile_url": "https://openidconnect.googleapis.com/v1/userinfo",
    },
    "outlook": {
        "auth_url": "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize",
        "token_url": "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
        "scopes": ["offline_access", "User.Read", "Mail.Read", "Mail.Send"],
        "extra": {"prompt": "select_account"},
        "profile_url": "https://graph.microsoft.com/v1.0/me",
    },
}


def redirect_uri(ctx: Ctx, kind: str) -> str:
    return f"{ctx.settings.public_url.rstrip('/')}/api/oauth/{kind}/callback"


async def get_app_creds(ctx: Ctx, kind: str) -> dict:
    row = await ctx.get_setting(f"oauth.{kind}")
    secret = ctx.vault.decrypt(row["client_secret_enc"]) if row.get("client_secret_enc") else None
    return {"client_id": row.get("client_id"), "client_secret": secret,
            "tenant": row.get("tenant") or "common"}


async def build_auth_url(ctx: Ctx, kind: str) -> str:
    creds = await get_app_creds(ctx, kind)
    if not creds["client_id"]:
        raise MailError(f"Set the {kind} OAuth client ID first (Settings → Mail).")
    p = PROVIDERS[kind]
    ctx.purge_oauth_states()
    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    ctx.oauth_states[state] = {"kind": kind, "verifier": verifier, "exp": time.time() + 600}
    params = {
        "client_id": creds["client_id"], "response_type": "code", "redirect_uri": redirect_uri(ctx, kind),
        "scope": " ".join(p["scopes"]), "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256", **p["extra"],
    }
    return p["auth_url"].format(tenant=creds["tenant"]) + "?" + urlencode(params)


async def _token_request(ctx: Ctx, kind: str, data: dict) -> dict:
    creds = await get_app_creds(ctx, kind)
    payload = {"client_id": creds["client_id"], **data}
    if creds["client_secret"]:
        payload["client_secret"] = creds["client_secret"]
    r = await ctx.http.post(PROVIDERS[kind]["token_url"].format(tenant=creds["tenant"]), data=payload)
    if r.status_code >= 400:
        # Provider error bodies are safe to show (they never echo secrets).
        raise MailError(f"{kind} token endpoint error {r.status_code}: {r.text[:300]}")
    return r.json()


def _pack(tok: dict, old_refresh: str | None = None) -> dict:
    return {"access_token": tok["access_token"],
            "refresh_token": tok.get("refresh_token") or old_refresh,
            "expires_at": time.time() + int(tok.get("expires_in", 3600))}


async def finish_auth(ctx: Ctx, code: str, state: str) -> MailAccount:
    st = ctx.oauth_states.pop(state, None)
    if not st or st["exp"] < time.time():
        raise MailError("Unknown or expired OAuth state - start the connection again.")
    kind = st["kind"]
    tok = await _token_request(ctx, kind, {
        "grant_type": "authorization_code", "code": code,
        "redirect_uri": redirect_uri(ctx, kind), "code_verifier": st["verifier"]})
    tokens = _pack(tok)
    if not tokens["refresh_token"]:
        raise MailError("Provider returned no refresh token; remove the app's access and reconnect.")
    r = await ctx.http.get(PROVIDERS[kind]["profile_url"],
                           headers={"Authorization": f"Bearer {tokens['access_token']}"})
    r.raise_for_status()
    prof = r.json()
    email = prof.get("email") or prof.get("mail") or prof.get("userPrincipalName")
    if not email:
        raise MailError("Could not determine the mailbox address.")
    async with ctx.sessionmaker() as db:
        acc = (await db.execute(select(MailAccount).where(
            MailAccount.kind == kind, MailAccount.email == email))).scalar_one_or_none()
        if acc:
            acc.tokens_enc = ctx.vault.encrypt_json(tokens)
        else:
            acc = MailAccount(kind=kind, email=email, tokens_enc=ctx.vault.encrypt_json(tokens))
            db.add(acc)
        await db.commit()
        await db.refresh(acc)
        return acc


def token_getter(ctx: Ctx, account_id: int) -> Callable[[], Awaitable[str]]:
    async def get() -> str:
        async with ctx.sessionmaker() as db:
            acc = await db.get(MailAccount, account_id)
            if not acc:
                raise MailError("Mail account was removed.")
            tokens = ctx.vault.decrypt_json(acc.tokens_enc)
            if tokens["expires_at"] - 60 > time.time():
                return tokens["access_token"]
            fresh = await _token_request(ctx, acc.kind, {
                "grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]})
            tokens = _pack(fresh, tokens["refresh_token"])
            acc.tokens_enc = ctx.vault.encrypt_json(tokens)
            await db.commit()
            return tokens["access_token"]
    return get
