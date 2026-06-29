"""语料库服务：薄封装 core.tools.corpus_tool，映射为 DTO。

入库 / 检索 / 删除的真正逻辑都在 corpus_tool 里，确保与 AI agent 工具行为一致。
"""

from __future__ import annotations

from typing import Any, Dict, List

from flagent.core.tools import corpus_tool

from ..config import ensure_dirs
from ..schemas.corpus import CorpusDTO, CorpusSearchResponse, CorpusSearchResult


def _meta_to_dto(meta: Dict[str, Any]) -> CorpusDTO:
    stats = meta.get("stats", {}) or {}
    return CorpusDTO(
        id=meta.get("name", ""),
        name=meta.get("name", ""),
        description=meta.get("desc", ""),
        sourcePath=meta.get("path", ""),
        fileCount=int(stats.get("files", 0)),
        chunkCount=int(stats.get("chunks", 0)),
        tokenizer=meta.get("tokenizer", ""),
        createdAt=meta.get("created_at", ""),
        updatedAt=meta.get("updated_at", ""),
    )


class CorpusService:
    def __init__(self) -> None:
        ensure_dirs()

    def list(self) -> List[CorpusDTO]:
        return [_meta_to_dto(m) for m in corpus_tool.list_corpora()]

    def create(self, name: str, path: str, description: str = "") -> CorpusDTO:
        meta = corpus_tool.create_corpus(name, path, description)  # 失败抛 ValueError
        return _meta_to_dto(meta)

    def reindex(self, name: str) -> CorpusDTO:
        meta = corpus_tool.reindex_corpus(name)
        return _meta_to_dto(meta)

    def delete(self, name: str) -> bool:
        return corpus_tool.delete_corpus(name)

    def search(
        self, name: str, kw_list: List[str], page: int = 1, page_size: int = 10
    ) -> CorpusSearchResponse:
        res = corpus_tool.search_corpus(name, kw_list, page=page, page_size=page_size)
        return CorpusSearchResponse(
            data=[CorpusSearchResult(**r) for r in res.get("data", [])],
            total=res.get("total", 0),
            page=res.get("page", page),
            pageSize=res.get("page_size", page_size),
            error=res.get("error"),
        )


_corpus_service: CorpusService | None = None


def get_corpus_service() -> CorpusService:
    global _corpus_service
    if _corpus_service is None:
        _corpus_service = CorpusService()
    return _corpus_service
