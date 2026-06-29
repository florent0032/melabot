"""
轮内上下文压缩器（作用于单次 run 的 conversation，调用 LLM 前）。

提供两种「保留语义」的压缩器，供 ContextManager 的降级管线调用：
- MessageCompressor：对工具结果做 keep/compress/drop 三级决策（agent 场景 token 大头）。
- MiddleSummaryCompressor：护头护尾、把中间历史压成一条摘要（Hermes 式）。

两者都保证不破坏 tool_use / tool_result 配对。
"""
from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from loguru import logger

from flagent.core.configs.schemas import (
    LLMMessage,
    SystemMessage,
    AssistantMessage,
    UserMessage,
    ToolMessage,
    TextBlock,
    TokenUsage,
    ToolResultBlock,
    ToolUseBlock,
)
from flagent.core.utils.logger import trace_error
from flagent.core.utils.message import build_openai_message_list
from flagent.core.utils.usage import merge_usages
from .token_counter import TokenCounter
from .truncator import ContextTruncator

if TYPE_CHECKING:
    from flagent.core.agent.agent import Agent
    from flagent.core.agent.run_context import RunContextWrapper


# 保护最近多少条工具结果不被压缩（最近的往往最关键）
_PROTECT_RECENT_TOOL_RESULTS = 3
# 工具结果被丢弃后的占位文本（保留 block 以维持 tool 链配对）
_DROPPED_PLACEHOLDER = "[工具结果已省略以节省上下文]"


TOOL_RESULT_COMPRESSION_PROMPT = """你是一个「工具调用结果压缩器」。

你的任务不是回答问题、不是继续对话，而是对历史对话里的「工具调用结果」做压缩决策，以减少上下文长度。

# 严格限制
1. 只能输出 JSON，不能有任何额外文本（包括解释、markdown）。

# 你会收到
- 当前对话上下文（用于判断重要性）
- 若干工具结果，每个带 tool_call_id / tool name / content

# 压缩等级
- CASE 1 完全保留：距离当前问题近、关键、未来还会用。content 填 ""。
- CASE 2 压缩保留：未来可能用到但太长/太杂（网页、API、文件、检索结果）。提取关键信息、去噪去重，content 填压缩后的文本。
- CASE 3 丢弃：当前不需要、未来极大概率不用，或纯噪声。content 填 ""。

# 输出格式（严格）
{
  "<tool_call_id>": {"case": "<1|2|3>", "content": "<string>"}
}
"""


MIDDLE_SUMMARY_PROMPT = """你是一个「对话历史摘要器」。下面是一段对话的中间部分（开头和最近的对话已被单独保留）。
请把它压缩成一份结构化摘要，供模型继续当前任务。

要求：
1. 只输出摘要本身，不要解释、不要 markdown 代码块。
2. 保留关键事实、已做的决定、产生的中间结果、未完成的任务。
3. 不要编造历史中不存在的信息。

按以下结构输出（简洁中文）：
【任务进展】已经做了什么、得到什么结果。
【关键信息】重要事实、约束、结论。
【待办】尚未完成、阻塞点。

待摘要的中间对话：
---
{history_text}
---
"""


def _extract_json(text: str) -> Optional[str]:
    matches = re.findall(r"\{.*\}", text, re.S)
    return matches[0] if matches else None


def _render_messages(messages: List[LLMMessage]) -> str:
    """把消息渲染成可读文本（用于摘要 prompt）。"""
    lines: List[str] = []
    for m in messages:
        role = getattr(m, "role", "?").upper()
        parts: List[str] = []
        content = getattr(m, "content", None)
        if isinstance(content, list):
            for block in content:
                if isinstance(block, TextBlock):
                    parts.append(block.text)
                elif isinstance(block, ToolResultBlock):
                    parts.append(f"[工具结果 {block.name}]: {block.content}")
        for tc in getattr(m, "tool_calls", []) or []:
            if isinstance(tc, ToolUseBlock):
                parts.append(f"[调用工具 {tc.name} 参数={tc.input}]")
        if parts:
            lines.append(f"[{role}] " + " ".join(str(p) for p in parts))
    return "\n".join(lines)


class ContextCompressor(ABC):
    """压缩器基类。统一 LLM 摘要调用与用量统计。"""

    def __init__(self, agent: Agent, context: RunContextWrapper[Any]):
        self.agent = agent
        self.context = context
        self.max_context_len = context.context_threshold
        self._usage = TokenUsage()
        self._counter = TokenCounter()

    async def _call_llm(self, system_prompt: str, user_text: str) -> str:
        """用一条 system + 一条 user 调 LLM（不带工具），返回纯文本。"""
        messages = [
            SystemMessage(content=[TextBlock(text=system_prompt)]),
            UserMessage(content=[TextBlock(text=user_text)]),
        ]
        # provider.chat 接收 OpenAI 风格 dict
        openai_messages = build_openai_message_list(messages)
        resp = await self.agent.provider.chat(openai_messages, self.agent.model, tools=None)

        self._usage = merge_usages([self._usage, resp.usage])

        content = resp.content
        if isinstance(content, list):
            return content[0] if content else ""
        return content or ""

    def get_usage(self) -> TokenUsage:
        return self._usage

    @abstractmethod
    async def compress(self, messages: List[LLMMessage]) -> List[LLMMessage]:
        ...


class MessageCompressor(ContextCompressor):
    """
    工具结果压缩器：让 LLM 对每个工具结果做 keep/compress/drop 三级决策。

    安全性：
    - 保护最近 N 条工具结果（不送给 LLM 决策，原样保留）。
    - CASE 3 丢弃时只把 content 置为占位文本，保留 block，维持 tool_use/tool_result 配对。
    """

    def __init__(
        self,
        agent: Agent,
        context: RunContextWrapper[Any],
        protect_recent: int = _PROTECT_RECENT_TOOL_RESULTS,
    ):
        super().__init__(agent, context)
        self.protect_recent = protect_recent

    def _collect_tool_results(self, messages: List[LLMMessage]) -> List[ToolResultBlock]:
        blocks: List[ToolResultBlock] = []
        for m in messages:
            if isinstance(m, ToolMessage):
                for block in m.content:
                    if isinstance(block, ToolResultBlock):
                        blocks.append(block)
        return blocks

    async def compress(self, messages: List[LLMMessage]) -> List[LLMMessage]:
        all_results = self._collect_tool_results(messages)
        if len(all_results) <= self.protect_recent:
            return messages  # 没有可压的旧工具结果

        candidates = all_results[: -self.protect_recent] if self.protect_recent > 0 else all_results

        # 给 LLM 看：当前对话 + 候选工具结果
        snapshot = _render_messages(messages)
        candidate_dump = json.dumps(
            [
                {"tool_call_id": b.tool_call_id, "name": b.name, "content": b.content}
                for b in candidates
            ],
            ensure_ascii=False,
        )
        user_text = f"# 当前对话\n{snapshot}\n\n# 待决策的工具结果\n{candidate_dump}"

        try:
            raw = await self._call_llm(TOOL_RESULT_COMPRESSION_PROMPT, user_text)
            payload = _extract_json(raw)
            if payload is None:
                raise ValueError("LLM 未返回 JSON")
            decisions: Dict[str, dict] = json.loads(payload)
        except Exception as e:  # noqa: BLE001
            logger.warning("工具结果压缩决策失败，跳过该步：{}", e)
            trace_error(e)
            return messages

        # 应用决策（in-place 改候选 block 的 content）
        by_id = {b.tool_call_id: b for b in candidates}
        for tool_call_id, info in decisions.items():
            block = by_id.get(tool_call_id)
            if block is None:
                continue
            try:
                case = int(info.get("case", 1))
            except (TypeError, ValueError):
                continue
            if case == 1:
                continue
            elif case == 2:
                block.content = info.get("content", "") or _DROPPED_PLACEHOLDER
            elif case == 3:
                block.content = _DROPPED_PLACEHOLDER

        return messages


class MiddleSummaryCompressor(ContextCompressor):
    """
    护头护尾、中间摘要（Hermes 式 TrajectoryCompressor）。

    - 头：system 全部 + 第一轮（任务定义）。
    - 尾：最近 tail_keep_turns 轮（当前焦点）。
    - 中间：调 LLM 压成一条摘要 SystemMessage。
    最后 fix_tool_pairs 保证 tool 链完整。
    """

    def __init__(
        self,
        agent: Agent,
        context: RunContextWrapper[Any],
        tail_keep_turns: int = 4,
    ):
        super().__init__(agent, context)
        self.tail_keep_turns = tail_keep_turns
        self._truncator = ContextTruncator()

    @staticmethod
    def _split_system(messages: List[LLMMessage]):
        idx = 0
        for i, m in enumerate(messages):
            if m.role != "system":
                idx = i
                break
        else:
            idx = len(messages)
        return messages[:idx], messages[idx:]

    @staticmethod
    def _to_turns(msgs: List[LLMMessage]) -> List[List[LLMMessage]]:
        turns: List[List[LLMMessage]] = []
        cur: List[LLMMessage] = []
        for m in msgs:
            cur.append(m)
            if m.role == "assistant":
                turns.append(cur)
                cur = []
        if cur:
            turns.append(cur)
        return turns

    async def compress(self, messages: List[LLMMessage]) -> List[LLMMessage]:
        system_msgs, rest = self._split_system(messages)
        turns = self._to_turns(rest)

        # 头 1 轮 + 尾 N 轮，中间才有可压的
        if len(turns) <= 1 + self.tail_keep_turns:
            return messages

        head_turns = turns[:1]
        tail_turns = turns[-self.tail_keep_turns:]
        middle_turns = turns[1:-self.tail_keep_turns]

        middle_msgs = [m for turn in middle_turns for m in turn]
        if not middle_msgs:
            return messages

        history_text = _render_messages(middle_msgs)
        try:
            summary = await self._call_llm(
                MIDDLE_SUMMARY_PROMPT.format(history_text=history_text),
                "请输出摘要。",
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("中间摘要失败，跳过该步：{}", e)
            trace_error(e)
            return messages

        if not summary:
            return messages

        summary_msg = SystemMessage(
            content=[TextBlock(text="[中间历史摘要]\n" + summary)]
        )

        head_msgs = [m for turn in head_turns for m in turn]
        tail_msgs = [m for turn in tail_turns for m in turn]

        result = system_msgs + head_msgs + [summary_msg] + tail_msgs
        return self._truncator.fix_tool_pairs(result)
