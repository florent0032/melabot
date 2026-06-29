"""工具名 → 人类可读的"正在做什么"友好文案。

放在 core：这是"工具语义 → 人类动作"的工具域知识，CLI / TUI / server 都能复用。
上层可通过 overrides 覆盖或扩展（例如某个 MCP server 的工具想要更贴切的文案）。
"""

from __future__ import annotations

from typing import Dict, Optional

# 已知 builtin 工具的友好文案
DEFAULT_TOOL_LABELS: Dict[str, str] = {
    "execute_shell": "执行命令中…",
    "kb_search": "检索知识库中…",
    "kb_manager": "整理知识库中…",
    "get_weather": "查询天气中…",
}

# 命中这些关键词（子串，忽略大小写）→ 归类为"查询门店中"
_STORE_HINTS = (
    "store", "shop", "restaurant", "menu", "order", "poi", "nearby",
    "门店", "餐厅", "套餐", "mcd", "麦当劳",
)

# 其它常见语义关键词 → 友好文案
_KEYWORD_LABELS = (
    (("search", "query", "搜索", "查询"), "查询资料中…"),
    (("read", "file", "open", "读取", "文件"), "阅读文件中…"),
    (("write", "save", "create", "写入", "保存"), "写入内容中…"),
    (("weather", "天气"), "查询天气中…"),
)


def friendly_tool_label(name: str, overrides: Optional[Dict[str, str]] = None) -> str:
    """把工具名翻译成"正在做什么"的中文文案。

    顺序：精确表（含 overrides） → 门店关键词 → 通用关键词 → 兜底"调用「X」工具中…"。
    """
    table = {**DEFAULT_TOOL_LABELS, **(overrides or {})}
    if name in table:
        return table[name]

    low = name.lower()

    if any(h in low for h in _STORE_HINTS):
        return "查询门店中…"

    for keywords, label in _KEYWORD_LABELS:
        if any(k in low for k in keywords):
            return label

    return f"调用「{name}」工具中…"
