from __future__ import annotations

from abc import ABC, abstractmethod


def chunk_text(text: str, limit: int = 3900) -> list[str]:
    """Split on paragraph/line boundaries so each piece fits the platform limit."""
    text = text.strip() or "(empty reply)"
    out: list[str] = []
    while len(text) > limit:
        cut = max(text.rfind("\n\n", 0, limit), text.rfind("\n", 0, limit), text.rfind(" ", 0, limit))
        cut = cut if cut > limit // 2 else limit
        out.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    out.append(text)
    return out


class ChannelAdapter(ABC):
    kind: str

    @abstractmethod
    async def start(self) -> None: ...

    @abstractmethod
    async def stop(self) -> None: ...

    @abstractmethod
    async def send_text(self, chat_id: str, text: str) -> None: ...

    async def send_approval(self, chat_id: str, approval_id: int, text: str) -> None:
        """Ask the owner to approve an action. Default: plain text with /approve and /reject commands."""
        await self.send_text(chat_id, f"{text}\n\nReply /approve {approval_id} or /reject {approval_id}")

    async def typing(self, chat_id: str) -> None:
        return None

    async def check(self) -> str:
        """Verify credentials; return a human-readable identity string or raise."""
        return "ok"
