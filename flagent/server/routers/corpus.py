"""语料库管理：从本地目录建库 / 列表 / 检索 / 重建 / 删除。

与「知识库」分开：语料库专用于个人语录、外语用例的全文检索（FTS5 + LIKE，无向量）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ..deps import current_user_key
from ..schemas.common import ListResponse, OkResponse
from ..schemas.corpus import CorpusCreateRequest, CorpusDTO, CorpusSearchResponse
from ..services.corpus_service import get_corpus_service

router = APIRouter(prefix="/api/corpus", tags=["corpus"])


@router.get("", response_model=ListResponse[CorpusDTO])
async def list_corpus(_: str = Depends(current_user_key)) -> ListResponse[CorpusDTO]:
    items = get_corpus_service().list()
    return ListResponse[CorpusDTO](items=items, total=len(items))


@router.post("", response_model=CorpusDTO)
async def create_corpus(
    req: CorpusCreateRequest, _: str = Depends(current_user_key)
) -> CorpusDTO:
    try:
        return get_corpus_service().create(req.name, req.path, req.description)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/{name}/search", response_model=CorpusSearchResponse)
async def search_corpus(
    name: str,
    q: str,
    page: int = 1,
    page_size: int = 10,
    _: str = Depends(current_user_key),
) -> CorpusSearchResponse:
    # q 按空白切成多个关键词
    kw_list = [w for w in q.split() if w.strip()]
    return get_corpus_service().search(name, kw_list, page=page, page_size=page_size)


@router.post("/{name}/reindex", response_model=CorpusDTO)
async def reindex_corpus(name: str, _: str = Depends(current_user_key)) -> CorpusDTO:
    try:
        return get_corpus_service().reindex(name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/{name}", response_model=OkResponse)
async def delete_corpus(name: str, _: str = Depends(current_user_key)) -> OkResponse:
    ok = get_corpus_service().delete(name)
    return OkResponse(ok=ok, message="已删除" if ok else "不存在")
