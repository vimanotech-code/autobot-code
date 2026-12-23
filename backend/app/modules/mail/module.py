"""Mail accounts (Gmail / Outlook): OAuth 2.0 + PKCE, token refresh and the mail clients."""
from . import models  # noqa: F401
from .public import router as public_router
from .router import router

routers = [public_router, router]


def register(ctx) -> None:
    pass
