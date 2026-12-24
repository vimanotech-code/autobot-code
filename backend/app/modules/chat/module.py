"""Conversations, the agent loop and the tools the model may call."""
from . import models  # noqa: F401
from .router import router

routers = [router]


def register(ctx) -> None:
    from .outcomes import register as register_outcomes
    register_outcomes(ctx)


async def start(ctx) -> list:
    await _migrate(ctx)
    return []


async def _migrate(ctx) -> None:
    """create_all() never alters existing tables: add columns introduced after a database was created."""
    from sqlalchemy import text
    async with ctx.sessionmaker() as db:
        cols = {r[1] for r in (await db.execute(text("PRAGMA table_info(conversations)"))).all()}
        if "web_enabled" not in cols:
            await db.execute(text("ALTER TABLE conversations ADD COLUMN web_enabled BOOLEAN NOT NULL DEFAULT 0"))
            await db.commit()
        cols = {r[1] for r in (await db.execute(text("PRAGMA table_info(messages)"))).all()}
        if "kind" not in cols:
            await db.execute(text("ALTER TABLE messages ADD COLUMN kind VARCHAR(16) NOT NULL DEFAULT 'chat'"))
            await db.commit()


async def stop(ctx, tasks: list) -> None:
    from .browser import close_all
    await close_all(ctx)  # close any open browser sessions
