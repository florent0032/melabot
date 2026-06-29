"""知识库管理：建库 / 列表 / 加文本 / 检索 / 删除。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ..deps import current_user_key
from ..schemas.advanced import KBDTO, KBDocUpsert, KBSearchResult, KBUpsert
from ..schemas.common import ListResponse, OkResponse
from ..services.kb_service import get_kb_service

router = APIRouter(prefix="/api/kb", tags=["knowledge-base"])


@router.get("", response_model=ListResponse[KBDTO])
async def list_kb(_: str = Depends(current_user_key)) -> ListResponse[KBDTO]:
    items = get_kb_service().list()
    return ListResponse[KBDTO](items=items, total=len(items))


@router.post("", response_model=KBDTO)
async def create_kb(req: KBUpsert, _: str = Depends(current_user_key)) -> KBDTO:
    try:
        return get_kb_service().create(req.name, req.description)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{name}/docs", response_model=OkResponse)
async def add_doc(name: str, req: KBDocUpsert, _: str = Depends(current_user_key)) -> OkResponse:
    try:
        n = get_kb_service().add_doc(name, req.content, req.title)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return OkResponse(ok=True, message=f"已写入 {n} 个分块")


@router.get("/{name}/search", response_model=ListResponse[KBSearchResult])
async def search_kb(
    name: str, q: str, limit: int = 10, _: str = Depends(current_user_key)
) -> ListResponse[KBSearchResult]:
    items = get_kb_service().search(name, q, limit=limit)
    return ListResponse[KBSearchResult](items=items, total=len(items))


@router.delete("/{name}", response_model=OkResponse)
async def delete_kb(name: str, _: str = Depends(current_user_key)) -> OkResponse:
    ok = get_kb_service().delete(name)
    return OkResponse(ok=ok, message="已删除" if ok else "不存在")
