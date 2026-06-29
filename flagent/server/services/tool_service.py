"""工具启用状态服务（全局）。

用一个 JSON 文件记录**被禁用**的工具名集合（默认空 = 全部启用）。
agent 装配工具时据此跳过被禁用的工具；前端高级页的「工具」Tab 据此显示开关。
"""

from __future__ import annotations

import json
import threading
from typing import Set

from loguru import logger

from ..config import TOOLS_FILE, ensure_dirs


class ToolService:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._disabled: Set[str] = set()
        self._load()

    def _load(self) -> None:
        ensure_dirs()
        if not TOOLS_FILE.exists():
            return
        try:
            data = json.loads(TOOLS_FILE.read_text(encoding="utf-8"))
            self._disabled = set(data.get("disabled", []))
        except Exception as e:  # 损坏不致命，回落到全部启用
            logger.warning("读取 tools.json 失败，按全部启用处理：{}", e)
            self._disabled = set()

    def _save(self) -> None:
        ensure_dirs()
        try:
            TOOLS_FILE.write_text(
                json.dumps({"disabled": sorted(self._disabled)}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as e:
            logger.warning("写入 tools.json 失败：{}", e)

    def disabled_names(self) -> Set[str]:
        """返回被禁用的工具名集合（副本）。"""
        with self._lock:
            return set(self._disabled)

    def is_enabled(self, name: str) -> bool:
        with self._lock:
            return name not in self._disabled

    def set_enabled(self, name: str, enabled: bool) -> None:
        with self._lock:
            if enabled:
                self._disabled.discard(name)
            else:
                self._disabled.add(name)
            self._save()


_tool_service: ToolService | None = None


def get_tool_service() -> ToolService:
    global _tool_service
    if _tool_service is None:
        _tool_service = ToolService()
    return _tool_service
