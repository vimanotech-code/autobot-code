from __future__ import annotations

import secrets
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ...kernel.db import Base, utcnow


class Connector(Base):
    """One MCP server. Headers (http) and environment variables (stdio) are encrypted: they usually hold API keys."""
    __tablename__ = "connectors"
    id: Mapped[int] = mapped_column(primary_key=True)
    # Never reused (SQLite reuses row ids after a delete): approvals are bound to this, not to `id`.
    uid: Mapped[str | None] = mapped_column(String(32), default=lambda: secrets.token_hex(16))
    name: Mapped[str] = mapped_column(String(40), unique=True)  # also the tool-name prefix the model sees
    transport: Mapped[str] = mapped_column(String(16))  # http | stdio
    url: Mapped[str | None] = mapped_column(String(500))
    command: Mapped[str | None] = mapped_column(String(500))
    args: Mapped[list] = mapped_column(JSON, default=list)
    secrets_enc: Mapped[str | None] = mapped_column(Text)  # {"headers": {...}, "env": {...}}
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Bumped whenever what the connector connects to, or as whom, changes (name, transport, URL, command, arguments,
    # headers, environment). A pending approval made under an older version is not run.
    config_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    default_policy: Mapped[str] = mapped_column(String(8), default="ask")  # auto | ask | off
    tool_policy: Mapped[dict] = mapped_column(JSON, default=dict)  # tool name -> auto | ask | off
    tools: Mapped[list] = mapped_column(JSON, default=list)  # cached tools/list: [{name, description, input_schema}]
    server_info: Mapped[dict] = mapped_column(JSON, default=dict)
    last_error: Mapped[str | None] = mapped_column(Text)
    refreshed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
