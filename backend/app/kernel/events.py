"""A tiny in-process event bus. Modules announce things ("an approval was requested") without importing
the modules that care, which keeps the dependency graph between feature modules one-directional."""
from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any, Awaitable, Callable

log = logging.getLogger("autobot.events")
Handler = Callable[..., Awaitable[Any]]

# Event names, in one place so publishers and subscribers agree.
APPROVAL_REQUESTED = "approval.requested"  # approval_id, payload, conversation_id, action
APPROVAL_DECIDED = "approval.decided"  # approval_id, conversation_id, status, result, action, payload
# A conversation got the outcome of its last open approval and can continue (conversation_id).
CONVERSATION_RESUMABLE = "chat.resumable"


class Events:
    def __init__(self) -> None:
        self._handlers: dict[str, list[Handler]] = defaultdict(list)

    def subscribe(self, name: str, handler: Handler) -> None:
        self._handlers[name].append(handler)

    async def emit(self, name: str, **data: Any) -> None:
        """Run every subscriber. A failing subscriber is logged and never breaks the publisher."""
        for handler in self._handlers.get(name, []):
            try:
                await handler(**data)
            except Exception as exc:
                log.warning("handler for %s failed (%s)", name, type(exc).__name__)
