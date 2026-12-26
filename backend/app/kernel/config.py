"""Runtime configuration. Every value can be overridden with a VRIK_* env var or a .env file.

The project was called Autobot before: AUTOBOT_* variables are still read (VRIK_* wins when both are set), and an
existing data/autobot.db is renamed to data/vrik.db on first start."""
from __future__ import annotations

import os
import secrets
from pathlib import Path

from pydantic_settings import BaseSettings, DotEnvSettingsSource, EnvSettingsSource, SettingsConfigDict

LEGACY_PREFIX = "AUTOBOT_"  # the old name of the project
DB_FILE, LEGACY_DB_FILE = "vrik.db", "autobot.db"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VRIK_", env_file=".env", extra="ignore")

    data_dir: Path = Path("data")
    # Externally reachable base URL. Used for OAuth redirect URIs and WhatsApp webhooks.
    public_url: str = "http://localhost:8000"
    admin_token: str | None = None
    cors_origins: list[str] = ["http://localhost:4200"]
    mail_poll_seconds: int = 120
    max_agent_steps: int = 8
    history_messages: int = 40
    frontend_dist: Path | None = None
    # Web search: show the real Chrome window on this machine (VRIK_BROWSER_HEADED=true) and how many result pages to read.
    browser_headed: bool = False
    web_search_pages: int = 2
    # Local (stdio) MCP connectors run inside a bubblewrap sandbox that hides Vrik's secrets from them.
    # false runs them without isolation (only if bubblewrap is unavailable and every local server is trusted).
    mcp_sandbox: bool = True
    mcp_init_timeout: float = 60  # seconds for the MCP handshake and tool listing (npx may download first)
    mcp_call_timeout: float = 120  # seconds one MCP tool call may take; on timeout the server is told to cancel

    @classmethod
    def settings_customise_sources(cls, settings_cls, init_settings, env_settings, dotenv_settings,
                                   file_secret_settings):
        """VRIK_* first; the old AUTOBOT_* names (environment, then .env) only fill what is not set."""
        legacy_env = EnvSettingsSource(settings_cls, env_prefix=LEGACY_PREFIX)
        legacy_dotenv = DotEnvSettingsSource(settings_cls, env_file=".env", env_prefix=LEGACY_PREFIX)
        return init_settings, env_settings, dotenv_settings, legacy_env, legacy_dotenv, file_secret_settings

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        migrate_db_file(self.data_dir)

    @property
    def db_url(self) -> str:
        return f"sqlite+aiosqlite:///{(self.data_dir / DB_FILE).resolve()}"


def migrate_db_file(data_dir: Path) -> bool:
    """Rename data/autobot.db (and its journal files) to data/vrik.db, once. Never overwrites an existing vrik.db."""
    old, new = data_dir / LEGACY_DB_FILE, data_dir / DB_FILE
    if not old.exists() or new.exists():
        return False
    for suffix in ("-wal", "-shm", "-journal"):  # SQLite side files travel with the database
        side = data_dir / (LEGACY_DB_FILE + suffix)
        if side.exists():
            side.rename(data_dir / (DB_FILE + suffix))
    old.rename(new)
    return True


def _read_or_create_secret(path: Path, nbytes_factory) -> str:
    if path.exists():
        return path.read_text().strip()
    value = nbytes_factory()
    # 0600 from the moment of creation: never world-readable, even briefly.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(value)
    return value


def resolve_admin_token(settings: Settings) -> tuple[str, bool]:
    """Return (token, generated). Env wins; otherwise one is generated once and persisted."""
    if settings.admin_token:
        return settings.admin_token, False
    path = settings.data_dir / "admin_token"
    existed = path.exists()
    return _read_or_create_secret(path, lambda: secrets.token_urlsafe(32)), not existed
