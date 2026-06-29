"""文件系统浏览：列出指定路径下的子目录。

用于前端文件夹选择器，让用户不必手动输入路径。
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query

from ..deps import current_user_key
from ..schemas.filesystem import DirEntry, ListDirResponse

router = APIRouter(prefix="/api/filesystem", tags=["filesystem"])


@router.get("/ls", response_model=ListDirResponse)
async def list_dir(
    path: str = Query(default="/", description="要浏览的目录路径"),
    _: str = Depends(current_user_key),
) -> ListDirResponse:
    """列出指定路径下的子目录（不包含文件）。"""
    target = Path(path).expanduser().resolve()

    if not target.exists():
        raise HTTPException(status_code=404, detail=f"路径不存在：{path}")
    if not target.is_dir():
        raise HTTPException(status_code=400, detail=f"不是目录：{path}")

    entries: list[DirEntry] = []
    try:
        for entry in sorted(target.iterdir(), key=lambda e: e.name.lower()):
            if entry.is_dir():
                # 跳过隐藏目录（以 . 开头）
                if entry.name.startswith("."):
                    continue
                try:
                    # 确保可读
                    entries.append(DirEntry(name=entry.name, path=str(entry)))
                except PermissionError:
                    continue
    except PermissionError:
        raise HTTPException(status_code=403, detail=f"无权读取目录：{path}")

    parent = str(target.parent) if target.parent != target else None
    return ListDirResponse(entries=entries, current=str(target), parent=parent)
