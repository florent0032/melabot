"""Agent 运行期的进度事件抽象。

core 只发**结构化事件**，不携带任何 UI 文案（与展示解耦）；
具体中文文案 / SSE 翻译由上层（server / TUI）负责。

设计选择：独立的轻量事件 + 单一异步回调，而不是扩展 AgentHook。
理由：
- token 事件高频（每 token 一次），dataclass + 单回调零序列化负担；
- AgentHook 的 4 个钩子参数是重 pydantic 模型，粒度粗、承载不了 token delta / phase；
- hook 留给业务副作用，sink 留给 UI 进度，关注点分离。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Awaitable, Callable, Dict, Literal, Optional

RunEventType = Literal[
    "thinking",      # 进入一轮 LLM 调用前
    "token",         # 流式文本增量（data: {text}）
    "tool_call",     # 工具执行前（data: {id,name,input}，tool=name）
    "tool_result",   # 工具返回（data: {id,name,content,isError}，tool=name）
    "reconnecting",  # 流式连接异常重试（data: {attempt,error}）
    "persisting",    # 消息落库（data: {count}）
    "compacting",    # 触发历史压缩
    "usage",         # 全部 token 用量（data: {inputTokens,outputTokens,totalTokens}）
    "done",          # 运行结束（data: {sessionId,finishReason}）
    "error",         # 出错（data: {message}）
]


@dataclass
class RunEvent:
    type: RunEventType
    data: Dict = field(default_factory=dict)
    phase: Optional[str] = None  # 建议的 UI status.phase
    tool: Optional[str] = None   # 相关工具的原始名


# 异步回调；None 表示不关心进度（CLI 默认路径）。
OnEvent = Optional[Callable[[RunEvent], Awaitable[None]]]


async def emit(on_event: OnEvent, event: RunEvent) -> None:
    """安全地触发一次事件回调；on_event 为 None 时是 no-op。"""
    if on_event is None:
        return
    await on_event(event)
