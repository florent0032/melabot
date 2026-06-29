"""插件服务：前向兼容 stub registry（插件系统尚未实现）。

提供一个静态目录 + 启停标记（持久化到 .config/plugins.json），
前端可完整展示「已规划/实现中」的插件，后端补全后只需把 status 改 active。
"""

from __future__ import annotations

import json
from typing import List, Optional

from ..config import PLUGINS_FILE, ensure_dirs
from ..schemas.advanced import PluginDTO

_CATALOG = [
    PluginDTO(
        id="web-search",
        name="联网搜索",
        description="为 Agent 接入实时网页搜索能力。",
        version="0.1.0",
        author="FlAgent",
        capabilities=["tool"],
        icon="🔎",
        status="planned",
    ),
    PluginDTO(
        id="code-interpreter",
        name="代码解释器",
        description="沙箱内执行 Python 代码并返回结果。",
        version="0.1.0",
        author="FlAgent",
        capabilities=["tool", "sandbox"],
        icon="🐍",
        status="planned",
    ),
    PluginDTO(
        id="image-gen",
        name="图像生成",
        description="文本生成图像（多模态输出预留）。",
        version="0.1.0",
        author="FlAgent",
        capabilities=["multimodal"],
        icon="🖼️",
        status="planned",
    ),
    PluginDTO(
        id="scheduler",
        name="定时任务",
        description="按计划触发 Agent 任务（事件总线预留）。",
        version="0.1.0",
        author="FlAgent",
        capabilities=["event"],
        icon="⏰",
        status="planned",
    ),
]


def _load_state() -> dict:
    ensure_dirs()
    if PLUGINS_FILE.exists():
        try:
            return json.loads(PLUGINS_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save_state(state: dict) -> None:
    ensure_dirs()
    PLUGINS_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


class PluginService:
    def list(self) -> List[PluginDTO]:
        state = _load_state()
        out = []
        for p in _CATALOG:
            enabled = bool(state.get(p.id, {}).get("enabled", False))
            out.append(p.model_copy(update={"enabled": enabled}))
        return out

    def set_enabled(self, plugin_id: str, enabled: bool) -> Optional[PluginDTO]:
        state = _load_state()
        if plugin_id not in {p.id for p in _CATALOG}:
            return None
        state.setdefault(plugin_id, {})["enabled"] = enabled
        _save_state(state)
        p = next(p for p in _CATALOG if p.id == plugin_id)
        return p.model_copy(update={"enabled": enabled})


_plugin_service: PluginService | None = None


def get_plugin_service() -> PluginService:
    global _plugin_service
    if _plugin_service is None:
        _plugin_service = PluginService()
    return _plugin_service
