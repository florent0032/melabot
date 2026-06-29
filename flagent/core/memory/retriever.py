"""长期记忆检索：从 MemoryService 查询并格式化为 prompt 块。

独立于 core 层，接受一个 async callable 作为数据源，避免 core → server 循环依赖。
支持 Phase 3 的 LLM 相关性选择。
"""

from __future__ import annotations

import json
from typing import Any, Awaitable, Callable, List, Optional

from loguru import logger

# 类型别名：接受 user_key，返回记忆列表（dict 格式）
MemoryProvider = Callable[[str], Awaitable[List[dict[str, Any]]]]
# 类型别名：LLM 调用函数（messages, model）-> response content
LLMCallFn = Callable[[List[dict], str], Awaitable[str]]

# 每条记忆格式化后的估算 token 上限（中文 1 字符 ≈ 1 token）
_MAX_MEMORY_TOKENS = 500
# 单条记忆内容截断长度
_MAX_CONTENT_LEN = 200
# LLM 选择的最大记忆条数
_MAX_SELECTED = 5


def _estimate_tokens(text: str) -> float:
    """简易 token 估算：中文 1.0 + 其他 0.5，× 1.1 安全系数。"""
    cn = sum(1 for c in text if "一" <= c <= "鿿")
    other = len(text) - cn
    return (cn * 1.0 + other * 0.5) * 1.1


def format_memories(memories: List[dict[str, Any]]) -> str:
    """将记忆列表格式化为 <long-term-memory> 块内容（不含标签）。

    每条记忆格式：
    - [{type}] {content} (importance: {n})

    返回空字符串如果无记忆。
    """
    if not memories:
        return ""

    lines: list[str] = []
    tokens_used = 0.0

    for m in memories:
        mtype = m.get("type", "fact")
        content = (m.get("content") or "").strip()
        importance = m.get("importance", 3)

        if not content:
            continue

        # 截断过长内容
        if len(content) > _MAX_CONTENT_LEN:
            content = content[:_MAX_CONTENT_LEN] + "…"

        line = f"- [{mtype}] {content} (importance: {importance})"
        line_tokens = _estimate_tokens(line)

        if tokens_used + line_tokens > _MAX_MEMORY_TOKENS:
            break

        lines.append(line)
        tokens_used += line_tokens

    return "\n".join(lines)


def build_memory_block(memory_text: str) -> str:
    """将格式化的记忆文本包裹为 <long-term-memory> 块。"""
    if not memory_text:
        return ""
    return (
        "<long-term-memory>\n"
        "以下是关于用户的长期记忆，请在回答时参考：\n"
        f"{memory_text}\n"
        "</long-term-memory>"
    )


# ---------------------------------------------------------------------------
# Phase 3: LLM 相关性选择
# ---------------------------------------------------------------------------

_SELECTOR_PROMPT = """你是一个记忆选择器。给定用户的当前消息和一组长期记忆，选出最相关的最多 {max} 条记忆。

当前用户消息：
{query}

可选记忆（id | type | content）：
{manifest}

请只输出 JSON，格式：{{"selected": ["id1", "id2", ...]}}
如果没有相关记忆，输出：{{"selected": []}}
"""

async def select_relevant_memories(
    memories: List[dict[str, Any]],
    current_query: str,
    llm_call: LLMCallFn,
    model: str = "",
    max_selected: int = _MAX_SELECTED,
) -> List[dict[str, Any]]:
    """用轻量 LLM 从记忆列表中选择最相关的条目。

    如果 LLM 调用失败，回退到按 importance 排序的前 N 条。
    """
    if not memories:
        return []
    if len(memories) <= max_selected:
        return memories
    if not current_query.strip():
        return memories[:max_selected]

    # 构建记忆清单
    manifest_lines = []
    for i, m in enumerate(memories):
        mid = m.get("id", f"m{i}")
        mtype = m.get("type", "fact")
        content = (m.get("content") or "").strip()[:100]
        manifest_lines.append(f"{mid} | {mtype} | {content}")
    manifest = "\n".join(manifest_lines)

    prompt = _SELECTOR_PROMPT.format(max=max_selected, query=current_query[:200], manifest=manifest)

    try:
        response = await llm_call(
            [{"role": "user", "content": prompt}],
            model,
        )

        # 解析 JSON 响应（防御：response 可能不是 str）
        text = str(response).strip()
        # 提取 JSON 部分（兼容 markdown code block）
        if "```" in text:
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
            text = text.strip()

        result = json.loads(text)
        selected_ids = result.get("selected", [])

        if not selected_ids:
            return memories[:max_selected]

        # 按选中的 ID 保持顺序
        id_set = set(selected_ids)
        selected = [m for m in memories if m.get("id") in id_set]

        # 如果 LLM 返回的 ID 没有匹配到，回退
        if not selected:
            return memories[:max_selected]

        logger.debug("LLM 选择了 {}/{} 条记忆", len(selected), len(memories))
        return selected[:max_selected]

    except Exception as e:
        logger.warning("LLM 记忆选择失败，回退到 importance 排序：{}", e)
        return memories[:max_selected]
