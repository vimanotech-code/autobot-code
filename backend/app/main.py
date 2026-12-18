from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from .channels.manager import ChannelManager
from .config import Settings, resolve_admin_token
from .context import Ctx
from .mail.poller import run_poller
from .models import Base
from .routers import admin, chat, public
from .security import Vault

log = logging.getLogger("autobot")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    settings.ensure_dirs()
    token, generated = resolve_admin_token(settings)
    engine = create_async_engine(settings.db_url)
    http = httpx.AsyncClient(timeout=httpx.Timeout(300, connect=10))
    ctx = Ctx(settings=settings, vault=Vault.from_settings(settings),
              sessionmaker=async_sessionmaker(engine, expire_on_commit=False), http=http, admin_token=token)
    ctx.channels = ChannelManager(ctx)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        await ctx.channels.reload()
        poller = asyncio.create_task(run_poller(ctx))
        if generated:
            print(f"\n  Admin token (also saved in {settings.data_dir}/admin_token):\n  {token}\n", flush=True)
        yield
        poller.cancel()
        await ctx.channels.stop()
        await http.aclose()
        await engine.dispose()

    app = FastAPI(title="Autobot", version="0.1.0", lifespan=lifespan)
    app.state.ctx = ctx
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"],
                       allow_headers=["*"])
    app.include_router(public.router)
    app.include_router(admin.router)
    app.include_router(chat.router)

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

