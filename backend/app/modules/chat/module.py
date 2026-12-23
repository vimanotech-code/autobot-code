"""Conversations, the agent loop and the tools the model may call."""
from . import models  # noqa: F401
from .router import router

routers = [router]


def register(ctx) -> None:
    pass
