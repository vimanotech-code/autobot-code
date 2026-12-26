"""Encryption at rest for API keys / OAuth tokens, and admin-token authentication."""
from __future__ import annotations

import json
import os
import secrets
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Request, status

from .config import Settings, _read_or_create_secret


class Vault:
    def __init__(self, key: str):
        self._fernet = Fernet(key.encode())

    @classmethod
    def from_settings(cls, settings: Settings) -> "Vault":
        env_key = os.environ.get("VRIK_SECRET_KEY") or os.environ.get("AUTOBOT_SECRET_KEY")  # old name still works
        key = env_key or _read_or_create_secret(
            settings.data_dir / "secret.key", lambda: Fernet.generate_key().decode()
        )
        return cls(key)

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except InvalidToken as exc:  # wrong key / corrupted row
            raise ValueError("Cannot decrypt stored secret (secret.key changed?)") from exc

    def encrypt_json(self, obj: Any) -> str:
        return self.encrypt(json.dumps(obj))

    def decrypt_json(self, token: str | None) -> Any:
        return json.loads(self.decrypt(token)) if token else {}


def mask_hint(secret: str | None) -> str | None:
    if not secret:
        return None
    return "••••" + secret[-4:] if len(secret) > 8 else "••••"


async def require_admin(request: Request) -> None:
    expected: str = request.app.state.ctx.admin_token
    header = request.headers.get("authorization", "")
    supplied = header[7:] if header.lower().startswith("bearer ") else ""
    if not supplied or not secrets.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or missing admin token")


AdminDep = Depends(require_admin)
