from __future__ import annotations

from sqlalchemy import JSON, Boolean, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ...kernel.db import Base


class ChannelConfig(Base):
    __tablename__ = "channel_configs"
    kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    config_enc: Mapped[str | None] = mapped_column(Text)
    allow_list: Mapped[list[str]] = mapped_column(JSON, default=list)
    pending: Mapped[list[dict]] = mapped_column(JSON, default=list)
