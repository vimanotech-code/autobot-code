from sqlalchemy import select

from ...kernel.context import Ctx
from .models import MailAccount


async def list_accounts(ctx: Ctx) -> list[MailAccount]:
    async with ctx.sessionmaker() as db:
        return list((await db.execute(select(MailAccount).order_by(MailAccount.id))).scalars())
