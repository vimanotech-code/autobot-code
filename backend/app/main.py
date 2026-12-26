from __future__ import annotations

import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from .kernel import router as kernel_router
from .kernel.config import Settings, resolve_admin_token
from .kernel.context import Ctx
from .kernel.db import Base
from .kernel.security import Vault
from .modules.approvals import module as approvals
from .modules.channels import module as channels
from .modules.chat import module as chat
from .modules.connectors import module as connectors
from .modules.llm import module as llm
from .modules.mail import module as mail

# Feature modules, in router-registration order (channels must precede approvals; see channels/module.py).
# Every module is self-contained; they only meet here and through ctx.events.
MODULES = [llm, mail, connectors, channels, approvals, chat]

log = logging.getLogger("vrik")


async def rename_saved_prompt(ctx: Ctx) -> None:
    """The project was renamed from Autobot to Vrik: a saved system prompt that still uses the old name is updated."""
    saved = await ctx.get_setting("agent")
    prompt = saved.get("system_prompt")
    if isinstance(prompt, str) and re.search(r"\bAutobot\b", prompt):
        await ctx.set_setting("agent", {**saved, "system_prompt": re.sub(r"\bAutobot\b", "Vrik", prompt)})
        log.info("saved system prompt: renamed Autobot to Vrik")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    settings.ensure_dirs()
    token, generated = resolve_admin_token(settings)
    engine = create_async_engine(settings.db_url)
    http = httpx.AsyncClient(timeout=httpx.Timeout(300, connect=10))
    ctx = Ctx(settings=settings, vault=Vault.from_settings(settings),
              sessionmaker=async_sessionmaker(engine, expire_on_commit=False), http=http, admin_token=token)
    for m in MODULES:
        m.register(ctx)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        await rename_saved_prompt(ctx)
        started = [(m, await m.start(ctx)) for m in MODULES if hasattr(m, "start")]
        if generated:
            print(f"\n  Admin token (also saved in {settings.data_dir}/admin_token):\n  {token}\n", flush=True)
        yield
        for m, tasks in reversed(started):
            await m.stop(ctx, tasks)
        await http.aclose()
        await engine.dispose()

    app = FastAPI(title="Vrik", version="0.1.0", lifespan=lifespan)
    app.state.ctx = ctx
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"],
                       allow_headers=["*"])
    app.include_router(kernel_router.router)
    for m in MODULES:
        for r in m.routers:
            app.include_router(r)

    @app.get("/api/health")
    async def health():
        return {"status": "ok"}

    dist = settings.frontend_dist or Path(__file__).resolve().parents[2] / "frontend/dist/frontend/browser"
    if (dist / "index.html").exists():
        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str):
            if path.startswith(("api/", "webhooks/")):
                raise HTTPException(404)
            f = (dist / path).resolve()
            if path and f.is_file() and dist.resolve() in f.parents:
                return FileResponse(f)
            return FileResponse(dist / "index.html")
    return app

