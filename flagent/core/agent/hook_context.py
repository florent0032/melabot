"""生命周期回调的轻量上下文。

与 RunEvent 的区别：
- RunEvent  → 高频流式事件（每个 token），面向 UI/SSE
- HookContext → 语义化生命周期回调，面向业务逻辑（tracing、guardrails、插件）

设计原则：dataclass 而非 Pydantic BaseModel，零序列化负担。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .hook import AgentHook
    from .run_hooks import RunHooks


@dataclass
class HookContext:
    """传递给生命周期回调的上下文信息。"""

    session_id: str | None = None
    user_key: str | None = None
    turn_index: int = 0           # 当前是第几轮 LLM 调用（从 0 开始）
    total_tokens: int = 0         # 累计 token 数（input + output）
    messages_count: int = 0       # 当前 conversation 中的消息数
    extra: dict = field(default_factory=dict)  # 扩展字段，供自定义 hook 使用


async def fire_hooks(
    run_hooks: RunHooks | None,
    agent_hook: AgentHook | None,
    method: str,
    *args,
    **kwargs,
) -> None:
    """同时触发 run-level 和 agent-level hooks。两者通过 asyncio.gather 并行执行。"""
    tasks = []
    if run_hooks:
        tasks.append(getattr(run_hooks, method)(*args, **kwargs))
    if agent_hook:
        tasks.append(getattr(agent_hook, method)(*args, **kwargs))
    if tasks:
        await asyncio.gather(*tasks)
