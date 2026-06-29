"""文件系统浏览 schema（目录列表）。"""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel


class DirEntry(BaseModel):
    name: str
    path: str


class ListDirResponse(BaseModel):
    entries: List[DirEntry]  # 仅目录，按名称排序
    current: str
    parent: Optional[str] = None
