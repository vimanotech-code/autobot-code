"""Connectors: MCP servers (remote over HTTP, or local processes over stdio) whose tools the assistant can use."""
from . import models  # noqa: F401  (registers the table)
from .router import router

routers = [router]


def register(ctx) -> None:
    pass


async def start(ctx) -> list:
    return []  # sessions open lazily, on first use


async def stop(ctx, tasks: list) -> None:
    from .service import close_all
    await close_all(ctx)  # stop local server processes
