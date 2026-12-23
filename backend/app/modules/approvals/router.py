from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select

from ...kernel.security import AdminDep
from .models import Approval
from .service import decide_approval

router = APIRouter(prefix="/api", dependencies=[AdminDep])


def _ap(a: Approval) -> dict:
    return {"id": a.id, "conversation_id": a.conversation_id, "action": a.action, "account": a.account_email,
            "payload": a.payload, "status": a.status, "result": a.result, "created_at": a.created_at.isoformat()}


@router.get("/approvals")
async def list_approvals(request: Request, status: str | None = None):
    async with request.app.state.ctx.sessionmaker() as db:
        q = select(Approval).order_by(Approval.id.desc()).limit(100)
        if status:
            q = q.where(Approval.status == status)
        return [_ap(a) for a in (await db.execute(q)).scalars()]


@router.post("/approvals/{aid}/{decision}")
async def decide(aid: int, decision: str, request: Request):
    if decision not in ("approve", "reject"):
        raise HTTPException(404)
    try:
        return _ap(await decide_approval(request.app.state.ctx, aid, decision == "approve"))
    except LookupError:
        raise HTTPException(404, "Approval not found")
    except ValueError as exc:
        raise HTTPException(409, str(exc))
