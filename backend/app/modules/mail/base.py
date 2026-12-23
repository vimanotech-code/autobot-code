from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class MailMessage:
    id: str
    sender: str
    to: str
    subject: str
    date: str
    snippet: str = ""
    body: str = ""
    unread: bool = False


class MailError(Exception):
    pass


class MailClient(ABC):
    @abstractmethod
    async def list_messages(self, query: str | None, limit: int, unread_only: bool) -> list[MailMessage]: ...

    @abstractmethod
    async def get_message(self, message_id: str) -> MailMessage: ...

    @abstractmethod
    async def send(self, to: str, subject: str, body: str) -> str: ...
