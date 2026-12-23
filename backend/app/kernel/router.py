from fastapi import APIRouter

from .security import AdminDep

router = APIRouter(prefix="/api", dependencies=[AdminDep])


@router.get("/auth/check")
async def auth_check():
    return {"ok": True}
