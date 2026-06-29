"""元信息：能力矩阵 / 健康检查。前端启动时拉取以决定显示哪些「实现中」徽标。"""

from __future__ import annotations

from fastapi import APIRouter

from ..schemas.common import Capabilities, MetaInfo

router = APIRouter(tags=["meta"])


@router.get("/api/meta", response_model=MetaInfo)
async def get_meta() -> MetaInfo:
    return MetaInfo()


@router.get("/api/meta/capabilities", response_model=Capabilities)
async def get_capabilities() -> Capabilities:
    return Capabilities()


@router.get("/api/health")
async def health() -> dict:
    return {"ok": True, "service": "melabot-server"}
