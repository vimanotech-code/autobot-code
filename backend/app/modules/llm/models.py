from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ...kernel.db import Base, utcnow


class Provider(Base):
    __tablename__ = "providers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    kind: Mapped[str] = mapped_column(String(32))
    base_url: Mapped[str | None] = mapped_column(String(300))
    api_key_enc: Mapped[str | None] = mapped_column(Text)
    default_model: Mapped[str | None] = mapped_column(String(200))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Most connector tools offered to this provider's models per message; None = the assistant setting. Local models
    # on a CPU need few: every tool's description is part of the prompt the model must read first.
    max_connector_tools: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Switch-over: when this provider has not started answering after fallback_after_seconds (or fails before it
    # answers), the rest of that turn runs on fallback_provider_id. Null = never switch.
    fallback_provider_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fallback_after_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
