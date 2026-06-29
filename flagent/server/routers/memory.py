"""记忆管理。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ..deps import current_user_key
from ..schemas.advanced import MemoryDTO, MemoryUpsert
from ..schemas.common import ListResponse, OkResponse
from ..services.memory_service import get_memory_service

router = APIRouter(prefix="/api/memory", tags=["memory"])


@router.get("", response_model=ListResponse[MemoryDTO])
async def list_memory(
    q: str | None = None, user_key: str = Depends(current_user_key)
) -> ListResponse[MemoryDTO]:
    items = get_memory_service().list(user_key, query=q)
    return ListResponse[MemoryDTO](items=items, total=len(items))


@router.post("", response_model=MemoryDTO)
async def create_memory(
    req: MemoryUpsert, user_key: str = Depends(current_user_key)
) -> MemoryDTO:
    return get_memory_service().create(user_key, req)


@router.put("/{mem_id}", response_model=MemoryDTO)
async def update_memory(
    mem_id: str, req: MemoryUpsert, user_key: str = Depends(current_user_key)
) -> MemoryDTO:
    m = get_memory_service().update(user_key, mem_id, req)
    if not m:
        raise HTTPException(status_code=404, detail="记忆不存在")
    return m


@router.delete("/{mem_id}", response_model=OkResponse)
async def delete_memory(
    mem_id: str, user_key: str = Depends(current_user_key)
) -> OkResponse:
    ok = get_memory_service().delete(user_key, mem_id)
    return OkResponse(ok=ok, message="已删除" if ok else "不存在")
