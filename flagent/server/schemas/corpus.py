"""语料库（个人语录 / 外语用例）schema。"""

from __future__ import annotations

from typing import Any, List

from pydantic import BaseModel, Field


class CorpusDTO(BaseModel):
    id: str  # = name（目录名）
    name: str
    description: str = ""
    sourcePath: str = ""
    fileCount: int = 0
    chunkCount: int = 0
    tokenizer: str = ""
    createdAt: str = ""
    updatedAt: str = ""


class CorpusCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    path: str  # 本地磁盘目录
    description: str = ""


class CorpusSearchResult(BaseModel):
    file: str
    chunk: str
    snippet: str
    score: float
    source: str = ""  # fts | like


class CorpusSearchResponse(BaseModel):
    data: List[CorpusSearchResult] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    pageSize: int = 10
    error: str | None = None
