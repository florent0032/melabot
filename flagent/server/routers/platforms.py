"""接入平台管理（前向兼容 stub）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ..deps import current_user_key
from ..schemas.advanced import PlatformDTO, PlatformUpsert
from ..schemas.common import ListResponse
from ..services.platform_service import get_platform_service

router = APIRouter(prefix="/api/platforms", tags=["platforms"])


@router.get("", response_model=ListResponse[PlatformDTO])
async def list_platforms(_: str = Depends(current_user_key)) -> ListResponse[PlatformDTO]:
    items = get_platform_service().list()
    return ListResponse[PlatformDTO](items=items, total=len(items))


@router.put("/{platform_id}", response_model=PlatformDTO)
async def update_platform(
    platform_id: str, req: PlatformUpsert, _: str = Depends(current_user_key)
) -> PlatformDTO:
    p = get_platform_service().update(platform_id, req)
    if not p:
        raise HTTPException(status_code=404, detail="平台不存在")
    return p
