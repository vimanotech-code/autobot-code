"""Human approval of actions the model requests (today: sending email)."""
from . import models  # noqa: F401
from .router import router

routers = [router]


def register(ctx) -> None:
    pass
