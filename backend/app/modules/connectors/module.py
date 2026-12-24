"""Connectors: MCP servers (remote over HTTP, or local processes over stdio) whose tools the assistant can use."""
from . import models  # noqa: F401  (registers the table)
from .router import router

routers = [router]


def register(ctx) -> None:
    pass


async def start(ctx) -> list:
    await _migrate(ctx)
    return []  # sessions open lazily, on first use


async def _migrate(ctx) -> None:
    """create_all() never alters existing tables: add columns introduced after a database was created."""
    from sqlalchemy import text
    async with ctx.sessionmaker() as db:
        cols = {r[1] for r in (await db.execute(text("PRAGMA table_info(connectors)"))).all()}
        if "config_version" not in cols:
            await db.execute(text("ALTER TABLE connectors ADD COLUMN config_version INTEGER NOT NULL DEFAULT 1"))
        if "uid" not in cols:
            await db.execute(text("ALTER TABLE connectors ADD COLUMN uid VARCHAR(32)"))
        await db.execute(text("UPDATE connectors SET uid = lower(hex(randomblob(16))) WHERE uid IS NULL"))
        await db.commit()


async def stop(ctx, tasks: list) -> None:
    from .service import close_all
    await close_all(ctx)  # stop local server processes
