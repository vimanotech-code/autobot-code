from __future__ import annotations

from ...kernel.context import Ctx
from .models import MailAccount
from .base import MailClient
from .gmail import GmailClient
from .oauth import token_getter
from .outlook import OutlookClient


def mail_client(ctx: Ctx, acc: MailAccount) -> MailClient:
    tok = token_getter(ctx, acc.id)
    if acc.kind == "gmail":
        return GmailClient(ctx.http, tok, acc.email)
    return OutlookClient(ctx.http, tok)
