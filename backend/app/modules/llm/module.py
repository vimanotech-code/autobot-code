"""LLM providers: adapters for OpenAI-compatible servers, Anthropic and Gemini, plus the provider admin API."""
from . import models  # noqa: F401  (registers the table)
from .router import router

routers = [router]


def register(ctx) -> None:
    pass


async def start(ctx) -> list:
    await _migrate(ctx)
    return []


async def stop(ctx, tasks: list) -> None:
    pass


async def _migrate(ctx) -> None:
    """create_all() never alters existing tables: add columns introduced after a database was created."""
    from sqlalchemy import text
    async with ctx.sessionmaker() as db:
        cols = {r[1] for r in (await db.execute(text("PRAGMA table_info(providers)"))).all()}
        if "max_connector_tools" not in cols:
            await db.execute(text("ALTER TABLE providers ADD COLUMN max_connector_tools INTEGER"))
        for col in ("fallback_provider_id", "fallback_after_seconds"):
            if col not in cols:
                await db.execute(text(f"ALTER TABLE providers ADD COLUMN {col} INTEGER"))
        await db.commit()
