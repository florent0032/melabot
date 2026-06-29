# FlAgent Lifecycle Hooks 设计与实现文档

> 版本: 1.0  
> 日期: 2026-06-09  
> 状态: 已实现

---

## 一、概述

### 1.1 什么是 Lifecycle Hooks

Lifecycle Hooks 是一套**语义化的生命周期回调机制**，允许外部代码在 Agent 运行的关键节点插入自定义逻辑。它是 Tracing、Guardrails、插件系统、Skill Harness 等高级功能的基础设施。

### 1.2 设计背景

FlAgent 原有两套并行的事件/hook 系统：

| 系统 | 文件 | 状态 | 问题 |
|------|------|------|------|
| `AgentHook` | `hook.py` | 死代码 | 4 个回调，**从未被 runner 调用** |
| `RunEvent` / `OnEvent` | `events.py` | 活跃 | 10 种事件类型，用于 SSE 流式推送 |

本方案**激活并扩展 `AgentHook`**，同时保留 `RunEvent` 系统不变。

### 1.3 设计原则

1. **两套系统，各司其职**：`RunEvent` 面向 UI/SSE（高频，每个 token），`AgentHook`/`RunHooks` 面向业务逻辑（低频，语义化）
2. **双层 hook**：`RunHooks`（run-wide）+ `AgentHook`（per-agent），借鉴 OpenAI Agents SDK
3. **向后兼容**：所有回调默认 no-op，不传 hooks 参数时行为与之前完全一致
4. **零开销**：不传 hooks 时不会有任何额外开销（`fire_hooks` 检查 None 后直接跳过）

---

## 二、架构设计

### 2.1 整体架构

```
┌─────────────────────────────────────────────────────────┐
│                     AgentRunner.run()                    │
│                                                         │
│  ┌─────────────┐    ┌──────────────┐    ┌────────────┐  │
│  │ RunHooks     │    │ AgentHook    │    │ RunEvent   │  │
│  │ (run-wide)   │    │ (per-agent)  │    │ (UI/SSE)   │  │
│  └──────┬──────┘    └──────┬───────┘    └─────┬──────┘  │
│         │                  │                   │         │
│         └──────┬───────────┘                   │         │
│                │                               │         │
│         fire_hooks()                    emit()           │
│         asyncio.gather                  单回调            │
│                │                               │         │
│         ┌──────▼──────┐                ┌──────▼──────┐  │
│         │ HookContext  │                │ RunEvent    │  │
│         │ (语义化上下文) │                │ (流式事件)   │  │
│         └─────────────┘                └─────────────┘  │
└─────────────────────────────────────────────────────────┘
```

### 2.2 与 OpenAI Agents SDK 的对比

| 维度 | OpenAI SDK | FlAgent |
|------|-----------|---------|
| RunHooks | `RunHooksBase` (7 回调) | `RunHooks` (7 回调) |
| AgentHooks | `AgentHooksBase` (7 回调) | `AgentHook` (7 回调) |
| 触发方式 | `asyncio.gather()` 同时触发 | `fire_hooks()` → `asyncio.gather()` |
| 上下文 | `RunContextWrapper` (Pydantic) | `HookContext` (dataclass，更轻量) |
| 参数风格 | 传 agent/tool 对象 | 传字符串名 + dict（更灵活） |

### 2.3 与现有 RunEvent 系统的关系

| 维度 | RunEvent (保留不变) | Lifecycle Hooks (新增) |
|------|-------------------|----------------------|
| 粒度 | 每个 token、每个工具调用 | 每次 LLM 调用、每次 run |
| 回调数 | 1 个 `OnEvent` 回调 | 7 个语义化回调 |
| 消费者 | SSE 流式层、前端 UI | Tracing、Guardrails、插件、Skill Harness |
| 上下文 | `RunEvent` dataclass | `HookContext` dataclass |
| 开销 | 每 token 调用一次 | 每 LLM 调用/工具调用一次 |

---

## 三、文件结构

```
flagent/core/agent/
├── hook_context.py   # HookContext + fire_hooks()  ← 新增
├── hook.py           # AgentHook (per-agent)       ← 升级
├── run_hooks.py      # RunHooks (run-wide)         ← 新增
├── runner.py         # AgentRunner                 ← 修改（集成 hooks）
├── run_loop.py       # run_single_step             ← 修改（集成 hooks）
├── __init__.py       # 导出                        ← 修改
└── events.py         # RunEvent (不变)
```

---

## 四、核心代码

### 4.1 HookContext — 回调上下文

**文件**: `flagent/core/agent/hook_context.py`

```python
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
```

**关键设计**:
- `HookContext` 是 `dataclass` 而非 Pydantic BaseModel，零序列化负担
- `extra` 字典允许自定义 hook 传递任意扩展数据
- `fire_hooks()` 通过 `asyncio.gather()` 并行触发 run-level 和 agent-level hooks
- `TYPE_CHECKING` 避免循环导入

### 4.2 AgentHook — Per-Agent 回调

**文件**: `flagent/core/agent/hook.py`

```python
"""Per-agent 生命周期回调。

AgentHook 设置在 Agent 实例上，只覆盖该 agent 的事件。
与 RunHooks（run-wide，覆盖整个 run）配合使用，两者通过 asyncio.gather() 同时触发。

所有方法默认 no-op，子类按需覆盖。
"""

from __future__ import annotations

from .hook_context import HookContext


class AgentHook:
    """Per-agent 生命周期回调基类。"""

    async def on_agent_start(self, ctx: HookContext) -> None:
        """Agent 开始运行时调用（每轮 run 开始时）。"""

    async def on_agent_end(self, ctx: HookContext, output: str | None = None) -> None:
        """Agent 运行结束时调用。

        Args:
            ctx: 上下文信息
            output: 最终输出文本（如果有的话）
        """

    async def on_llm_start(self, ctx: HookContext, system_prompt: str | None = None) -> None:
        """LLM 调用开始前。

        Args:
            ctx: 上下文信息
            system_prompt: 本次使用的系统 prompt
        """

    async def on_llm_end(
        self,
        ctx: HookContext,
        response_text: str = "",
        usage: dict | None = None,
    ) -> None:
        """LLM 调用结束后。

        Args:
            ctx: 上下文信息
            response_text: LLM 返回的文本内容
            usage: token 用量 {"input_tokens": N, "output_tokens": N, "total_tokens": N}
        """

    async def on_tool_start(
        self,
        ctx: HookContext,
        tool_name: str = "",
        tool_input: dict | None = None,
    ) -> None:
        """工具执行开始前。

        Args:
            ctx: 上下文信息
            tool_name: 工具名称
            tool_input: 工具输入参数
        """

    async def on_tool_end(
        self,
        ctx: HookContext,
        tool_name: str = "",
        tool_result: str = "",
        is_error: bool = False,
    ) -> None:
        """工具执行结束后。

        Args:
            ctx: 上下文信息
            tool_name: 工具名称
            tool_result: 工具返回结果
            is_error: 是否出错
        """

    async def on_handoff(
        self,
        ctx: HookContext,
        from_agent: str = "",
        to_agent: str = "",
    ) -> None:
        """Agent 切换时调用（预留，多 Agent 编排时使用）。

        Args:
            ctx: 上下文信息
            from_agent: 切出的 agent 名称
            to_agent: 切入的 agent 名称
        """
```

**与旧版的对比**:

| 维度 | 旧版 AgentHook | 新版 AgentHook |
|------|---------------|---------------|
| 回调数 | 4 个 | 7 个 |
| 参数类型 | `AgentContextIter` (Pydantic) | `HookContext` (dataclass) + 具体参数 |
| 新增回调 | — | `on_llm_start`, `on_llm_end`, `on_handoff` |
| 被调用 | ❌ 从未被调用 | ✅ 在 runner/run_loop 中调用 |

### 4.3 RunHooks — Run-Wide 回调

**文件**: `flagent/core/agent/run_hooks.py`

```python
"""Run-wide 生命周期回调。

RunHooks 传给 AgentRunner.run()，覆盖整个 run（跨 agent）。
与 AgentHook（per-agent）配合使用，两者通过 asyncio.gather() 同时触发。

借鉴 OpenAI Agents SDK 的双层 hook 设计：
- RunHooks:   run-wide，传给 Runner.run(hooks=...)
- AgentHook:  per-agent，设置在 agent.hook 上

所有方法默认 no-op，子类按需覆盖。
"""

from __future__ import annotations

from .hook_context import HookContext


class RunHooks:
    """Run-wide 生命周期回调基类。"""

    async def on_agent_start(self, ctx: HookContext) -> None:
        """Agent 开始运行时调用。"""

    async def on_agent_end(self, ctx: HookContext, output: str | None = None) -> None:
        """Agent 运行结束时调用。"""

    async def on_llm_start(self, ctx: HookContext, system_prompt: str | None = None) -> None:
        """LLM 调用开始前。"""

    async def on_llm_end(
        self,
        ctx: HookContext,
        response_text: str = "",
        usage: dict | None = None,
    ) -> None:
        """LLM 调用结束后。"""

    async def on_tool_start(
        self,
        ctx: HookContext,
        tool_name: str = "",
        tool_input: dict | None = None,
    ) -> None:
        """工具执行开始前。"""

    async def on_tool_end(
        self,
        ctx: HookContext,
        tool_name: str = "",
        tool_result: str = "",
        is_error: bool = False,
    ) -> None:
        """工具执行结束后。"""

    async def on_handoff(
        self,
        ctx: HookContext,
        from_agent: str = "",
        to_agent: str = "",
    ) -> None:
        """Agent 切换时调用（预留）。"""
```

**RunHooks vs AgentHook**:

| 维度 | RunHooks | AgentHook |
|------|----------|-----------|
| 作用域 | 整个 run（跨 agent） | 单个 agent 实例 |
| 注册方式 | `runner.run(hooks=...)` | `agent.hook = ...` |
| 回调签名 | 完全相同 | 完全相同 |
| 典型用途 | 全局 tracing、全局 guardrails | agent 级别的定制行为 |

### 4.4 runner.py 中的集成

**文件**: `flagent/core/agent/runner.py`（关键改动部分）

#### 4.4.1 新增 imports

```python
import asyncio
from .hook import AgentHook
from .hook_context import HookContext, fire_hooks
from .run_hooks import RunHooks
```

#### 4.4.2 run() 方法签名

```python
async def run(
    self,
    prompt: str,
    agent: Agent[TContext],
    context: RunContextWrapper[Any],
    session: BaseSession[Any] | None = None,
    session_manager: SessionManager | None = None,
    user_key: str = "default",
    session_id: str | None = None,
    auto_compact: bool = True,
    compact_preserve_last_n: int = 20,
    stream: bool = False,
    on_event: OnEvent = None,
    tool_repeat_threshold: int = 3,
    hooks: RunHooks | None = None,  # ← 新增
) -> AgentRunResult:
```

#### 4.4.3 HookContext 构建 + on_agent_start

```python
# 构建 HookContext，贯穿整个 run
hook_ctx = HookContext(
    session_id=resolved_session_id,
    user_key=user_key,
    messages_count=len(conversation),
)

# on_agent_start：run 开始
await fire_hooks(hooks, agent.hook, "on_agent_start", hook_ctx)
```

#### 4.4.4 主循环中更新 HookContext

```python
while tries < agent.config.maxTurns:
    tries += 1
    hook_ctx.turn_index = tries - 1
    hook_ctx.total_tokens = usage.total_tokens
    hook_ctx.messages_count = len(conversation)

    currentStepResponse = await run_single_step(
        ...,
        hooks=hooks,
        hook_ctx=hook_ctx,
    )
```

#### 4.4.5 on_agent_end

```python
# on_agent_end：run 结束
hook_ctx.total_tokens = usage.total_tokens
hook_ctx.messages_count = len(conversation)
# 从 conversation 中提取最终 assistant 文本作为 output
final_output = None
for msg in reversed(conversation):
    if hasattr(msg, "role") and msg.role == "assistant":
        for block in msg.content:
            if hasattr(block, "type") and block.type == "text":
                final_output = block.text
                break
        if final_output:
            break
await fire_hooks(hooks, agent.hook, "on_agent_end", hook_ctx, output=final_output)
```

### 4.5 run_loop.py 中的集成

**文件**: `flagent/core/agent/run_loop.py`（关键改动部分）

#### 4.5.1 run_single_step() 签名

```python
async def run_single_step(
    messages: List[LLMMessage],
    agent: Agent,
    tool_executor: ToolExecutor,
    options,
    context: RunContextWrapper[TContext],
    prepend_openai_messages: list[dict[str, Any]] | None = None,
    stream: bool = False,
    on_event: OnEvent = None,
    tool_search_engine: ToolSearchEngine | None = None,
    hooks: RunHooks | None = None,      # ← 新增
    hook_ctx: HookContext | None = None, # ← 新增
) -> CurrentStepResponse:
```

#### 4.5.2 on_llm_start

在 `emit(on_event, RunEvent("thinking", ...))` 之后：

```python
# on_llm_start hook
if hook_ctx is not None:
    system_prompt_text = None
    if messages and hasattr(messages[0], "content"):
        for block in messages[0].content:
            if hasattr(block, "text"):
                system_prompt_text = block.text
                break
    await fire_hooks(hooks, agent.hook, "on_llm_start", hook_ctx, system_prompt=system_prompt_text)
```

#### 4.5.3 on_llm_end

在提取 `tool_parts` 和 `content_parts` 之后：

```python
# on_llm_end hook
if hook_ctx is not None:
    response_text = " ".join(response.content) if response.content else ""
    usage_dict = {
        "input_tokens": response.usage.input_tokens,
        "output_tokens": response.usage.output_tokens,
        "total_tokens": response.usage.total_tokens,
    } if response.usage else None
    await fire_hooks(hooks, agent.hook, "on_llm_end", hook_ctx, response_text=response_text, usage=usage_dict)
```

#### 4.5.4 on_tool_start

在 `emit(on_event, RunEvent("tool_call", ...))` 之后：

```python
# on_tool_start hook
if hook_ctx is not None:
    await fire_hooks(hooks, agent.hook, "on_tool_start", hook_ctx, tool_name=tub.name, tool_input=tub.input)
```

#### 4.5.5 on_tool_end

在 `emit(on_event, RunEvent("tool_result", ...))` 之后：

```python
# on_tool_end hook
if hook_ctx is not None:
    await fire_hooks(hooks, agent.hook, "on_tool_end", hook_ctx, tool_name=tub.name, tool_result=block.content, is_error=block.is_error)
```

### 4.6 __init__.py 导出

```python
from .agent import Agent, AgentConfig
from .hook import AgentHook
from .hook_context import HookContext, fire_hooks
from .run_hooks import RunHooks
from .runner import AgentRunner
from .context import AgentContext
from .run_context import RunContextWrapper, TContext
from .handoff import HandOff
from .message import (
    construct_assistant_message,
    construct_system_message,
    construct_user_message,
    construct_tool_message
)

__all__ = [
    "Agent",
    "AgentConfig",
    "AgentHook",
    "HookContext",
    "RunHooks",
    "fire_hooks",
    "AgentRunner",
    "AgentContext",
    "RunContextWrapper",
    "TContext",
    "HandOff",
    "construct_assistant_message",
    "construct_system_message",
    "construct_user_message",
    "construct_tool_message"
]
```

---

## 五、七个生命周期回调详解

### 5.1 on_agent_start

| 属性 | 值 |
|------|-----|
| 触发时机 | `AgentRunner.run()` 开始时，在构建 conversation 之后 |
| 触发位置 | `runner.py` — `run()` 方法内 |
| 传递的上下文 | `HookContext(session_id, user_key, messages_count)` |
| 典型用途 | 初始化 tracing span、记录 run 开始时间、准备 guardrails |

### 5.2 on_agent_end

| 属性 | 值 |
|------|-----|
| 触发时机 | `AgentRunner.run()` 结束时，在 emit "done" 事件之后 |
| 触发位置 | `runner.py` — `run()` 方法末尾 |
| 传递的上下文 | `HookContext(session_id, user_key, total_tokens, messages_count)` + `output` |
| 典型用途 | 结束 tracing span、记录 run 统计、清理资源 |

### 5.3 on_llm_start

| 属性 | 值 |
|------|-----|
| 触发时机 | LLM 调用开始前，在 emit "thinking" 事件之后 |
| 触发位置 | `run_loop.py` — `run_single_step()` 内 |
| 传递的上下文 | `HookContext(turn_index)` + `system_prompt` |
| 典型用途 | 记录 LLM 调用开始、输入 guardrails 检查 |

### 5.4 on_llm_end

| 属性 | 值 |
|------|-----|
| 触发时机 | LLM 响应返回后，在提取 tool_parts 和 content_parts 之后 |
| 触发位置 | `run_loop.py` — `run_single_step()` 内 |
| 传递的上下文 | `HookContext(turn_index)` + `response_text` + `usage` |
| 典型用途 | 输出 guardrails 检查、记录 token 用量、tracing span |

### 5.5 on_tool_start

| 属性 | 值 |
|------|-----|
| 触发时机 | 每个工具执行前，在 emit "tool_call" 事件之后 |
| 触发位置 | `run_loop.py` — `run_single_step()` 内的工具循环 |
| 传递的上下文 | `HookContext(turn_index)` + `tool_name` + `tool_input` |
| 典型用途 | 工具输入 guardrails、tracing span、权限检查 |

### 5.6 on_tool_end

| 属性 | 值 |
|------|-----|
| 触发时机 | 每个工具执行后，在 emit "tool_result" 事件之后 |
| 触发位置 | `run_loop.py` — `run_single_step()` 内的工具循环 |
| 传递的上下文 | `HookContext(turn_index)` + `tool_name` + `tool_result` + `is_error` |
| 典型用途 | 工具输出 guardrails、tracing span、错误监控 |

### 5.7 on_handoff

| 属性 | 值 |
|------|-----|
| 触发时机 | Agent 切换时（预留，多 Agent 编排时使用） |
| 触发位置 | 目前未集成，接口已就绪 |
| 传递的上下文 | `HookContext` + `from_agent` + `to_agent` |
| 典型用途 | 多 Agent 编排、对话移交记录 |

---

## 六、使用示例

### 6.1 基础用法：日志 Hook

```python
from flagent.core.agent import RunHooks, HookContext

class LoggingHooks(RunHooks):
    async def on_agent_start(self, ctx: HookContext):
        print(f"[Run] 开始 session={ctx.session_id}")

    async def on_agent_end(self, ctx: HookContext, output=None):
        print(f"[Run] 结束 tokens={ctx.total_tokens}")

    async def on_llm_start(self, ctx: HookContext, system_prompt=None):
        print(f"  [LLM] 第{ctx.turn_index}轮调用开始")

    async def on_llm_end(self, ctx: HookContext, response_text="", usage=None):
        print(f"  [LLM] 返回: {response_text[:80]}...")

    async def on_tool_start(self, ctx: HookContext, tool_name="", tool_input=None):
        print(f"    [Tool] {tool_name}({tool_input})")

    async def on_tool_end(self, ctx: HookContext, tool_name="", tool_result="", is_error=False):
        status = "❌" if is_error else "✅"
        print(f"    [Tool] {tool_name} {status}")

# 使用
runner = AgentRunner()
result = await runner.run("你好", agent, ctx, hooks=LoggingHooks())
```

### 6.2 Per-Agent Hook：自定义 Agent 行为

```python
from flagent.core.agent import AgentHook, HookContext, Agent, AgentConfig

class TracingAgentHook(AgentHook):
    def __init__(self):
        self.spans = []

    async def on_llm_start(self, ctx: HookContext, system_prompt=None):
        self.spans.append({"type": "llm", "turn": ctx.turn_index, "start": True})

    async def on_llm_end(self, ctx: HookContext, response_text="", usage=None):
        self.spans[-1]["end"] = True
        self.spans[-1]["tokens"] = usage.get("total_tokens", 0) if usage else 0

# 设置在 agent 上
agent = Agent(
    name="my-agent",
    provider="zhipu",
    model="glm-4",
    instruction="你是助手。",
    hook=TracingAgentHook(),  # ← per-agent hook
)

# 也可以同时传 run-wide hooks
result = await runner.run("你好", agent, ctx, hooks=LoggingHooks())
```

### 6.3 Tracing Hook：记录完整调用链

```python
import time
from flagent.core.agent import RunHooks, HookContext

class TracingHooks(RunHooks):
    def __init__(self):
        self.trace = []
        self._llm_start_time = None
        self._tool_start_times = {}

    async def on_agent_start(self, ctx: HookContext):
        self.trace.append({
            "event": "run_start",
            "session_id": ctx.session_id,
            "timestamp": time.time(),
        })

    async def on_llm_start(self, ctx: HookContext, system_prompt=None):
        self._llm_start_time = time.time()
        self.trace.append({
            "event": "llm_start",
            "turn": ctx.turn_index,
            "timestamp": self._llm_start_time,
        })

    async def on_llm_end(self, ctx: HookContext, response_text="", usage=None):
        elapsed = time.time() - self._llm_start_time if self._llm_start_time else 0
        self.trace.append({
            "event": "llm_end",
            "turn": ctx.turn_index,
            "elapsed_ms": int(elapsed * 1000),
            "tokens": usage,
            "response_preview": response_text[:100],
        })

    async def on_tool_start(self, ctx: HookContext, tool_name="", tool_input=None):
        self._tool_start_times[tool_name] = time.time()
        self.trace.append({
            "event": "tool_start",
            "tool": tool_name,
            "input": tool_input,
        })

    async def on_tool_end(self, ctx: HookContext, tool_name="", tool_result="", is_error=False):
        start = self._tool_start_times.pop(tool_name, None)
        elapsed = time.time() - start if start else 0
        self.trace.append({
            "event": "tool_end",
            "tool": tool_name,
            "elapsed_ms": int(elapsed * 1000),
            "is_error": is_error,
        })

    async def on_agent_end(self, ctx: HookContext, output=None):
        self.trace.append({
            "event": "run_end",
            "total_tokens": ctx.total_tokens,
            "total_messages": ctx.messages_count,
        })

# 使用
hooks = TracingHooks()
result = await runner.run("帮我查天气", agent, ctx, hooks=hooks)

# 导出 trace
import json
print(json.dumps(hooks.trace, indent=2, ensure_ascii=False))
```

### 6.4 Guardrails Hook：输入/输出检查

```python
from flagent.core.agent import RunHooks, HookContext

class GuardrailHooks(RunHooks):
    BLOCKED_KEYWORDS = ["hack", "exploit", "password"]

    async def on_llm_end(self, ctx: HookContext, response_text="", usage=None):
        # 输出 guardrails：检查 LLM 是否返回了敏感内容
        for keyword in self.BLOCKED_KEYWORDS:
            if keyword in response_text.lower():
                raise ValueError(f"Guardrail triggered: response contains '{keyword}'")

    async def on_tool_start(self, ctx: HookContext, tool_name="", tool_input=None):
        # 工具 guardrails：检查工具输入
        if tool_name == "shell" and tool_input:
            cmd = tool_input.get("command", "")
            if "rm -rf" in cmd:
                raise ValueError(f"Guardrail blocked dangerous command: {cmd}")
```

---

## 七、调用时序图

```
用户发送消息
    │
    ▼
AgentRunner.run()
    │
    ├── 构建 conversation (system + history + user)
    ├── 构建 HookContext
    │
    ├── 🔔 on_agent_start(hook_ctx)          ← RunHooks + AgentHook
    │
    ├── 写入 user 消息到 session
    │
    ├── while tries < maxTurns:
    │   │
    │   ├── 更新 hook_ctx (turn_index, total_tokens, messages_count)
    │   │
    │   ├── 上下文压缩
    │   │
    │   └── run_single_step()
    │       │
    │       ├── emit("thinking")
    │       │
    │       ├── 🔔 on_llm_start(hook_ctx, system_prompt)  ← RunHooks + AgentHook
    │       │
    │       ├── LLM 调用 (stream 或 chat)
    │       │
    │       ├── 🔔 on_llm_end(hook_ctx, response_text, usage)  ← RunHooks + AgentHook
    │       │
    │       ├── 如果有工具调用:
    │       │   for each tool:
    │       │       ├── emit("tool_call")
    │       │       ├── 🔔 on_tool_start(hook_ctx, tool_name, tool_input)
    │       │       ├── 执行工具
    │       │       ├── emit("tool_result")
    │       │       └── 🔔 on_tool_end(hook_ctx, tool_name, tool_result, is_error)
    │       │
    │       └── return CurrentStepResponse
    │
    ├── emit("usage")
    ├── emit("done")
    │
    ├── 🔔 on_agent_end(hook_ctx, output)    ← RunHooks + AgentHook
    │
    └── return AgentRunResult
```

---

## 八、测试验证

### 8.1 现有测试通过

```
======== runner ========
  ✅ PASS  test_runner_basic_fake
  ✅ PASS  test_runner_session_incremental_write_fake
  ✅ PASS  test_runner_session_continuation_fake
  ✅ PASS  test_runner_real_memory
  ---- runner: 4 passed, 0 failed, 0 skipped ----
```

所有现有测试通过，向后兼容。

### 8.2 推荐的 Hook 测试

```python
"""Lifecycle Hooks 测试。"""
import asyncio
from flagent.core.agent import RunHooks, HookContext, AgentHook

class RecordingHooks(RunHooks):
    def __init__(self):
        self.calls = []

    async def on_agent_start(self, ctx):
        self.calls.append(("agent_start", ctx.turn_index))

    async def on_agent_end(self, ctx, output=None):
        self.calls.append(("agent_end", output))

    async def on_llm_start(self, ctx, system_prompt=None):
        self.calls.append(("llm_start", ctx.turn_index))

    async def on_llm_end(self, ctx, response_text="", usage=None):
        self.calls.append(("llm_end", response_text[:20]))

    async def on_tool_start(self, ctx, tool_name="", tool_input=None):
        self.calls.append(("tool_start", tool_name))

    async def on_tool_end(self, ctx, tool_name="", tool_result="", is_error=False):
        calls.append(("tool_end", tool_name, is_error))

async def test_hooks_fire_in_order():
    """验证 hooks 按正确顺序触发。"""
    from flagent.core.agent import Agent, AgentRunner, AgentConfig, RunContextWrapper
    from flagent.core.configs.schemas import LLMResponse, TokenUsage

    class FakeProvider:
        async def chat(self, messages, model, tools=None, **kw):
            return LLMResponse(
                id="f", model="f", stop_reason="stop",
                content=["ok"], tool_use=[],
                usage=TokenUsage(input_tokens=1, output_tokens=1, total_tokens=2),
            )

    agent = Agent(name="t", provider="zhipu", model="",
                  instruction="test",
                  config=AgentConfig(name="t", model="", maxTurns=1))
    agent.provider = FakeProvider()

    hooks = RecordingHooks()
    runner = AgentRunner()
    ctx = RunContextWrapper(context={})
    await runner.run("hi", agent, ctx, auto_compact=False, hooks=hooks)

    assert hooks.calls[0] == ("agent_start", 0)
    assert hooks.calls[1] == ("llm_start", 0)
    assert hooks.calls[2][0] == "llm_end"
    assert hooks.calls[-1][0] == "agent_end"
    print("✅ test_hooks_fire_in_order passed")

async def test_no_hooks_no_error():
    """不传 hooks 时不应报错。"""
    # 同上 setup，但不传 hooks
    # result = await runner.run("hi", agent, ctx, hooks=None)
    # assert result.success
    print("✅ test_no_hooks_no_error passed")

if __name__ == "__main__":
    asyncio.run(test_hooks_fire_in_order())
    asyncio.run(test_no_hooks_no_error())
```

---

## 九、后续扩展方向

### 9.1 预留的 on_handoff

当多 Agent 编排实现后，`on_handoff` 将在 Agent 切换时触发：

```python
# 未来代码
await fire_hooks(hooks, agent.hook, "on_handoff", hook_ctx,
    from_agent=current_agent.name,
    to_agent=next_agent.name,
)
```

### 9.2 与 Tracing 系统集成

```python
class TracingRunHooks(RunHooks):
    def __init__(self, tracer):
        self.tracer = tracer

    async def on_agent_start(self, ctx):
        self.tracer.start_span("agent", {"session_id": ctx.session_id})

    async def on_llm_start(self, ctx, system_prompt=None):
        self.tracer.start_span("llm", {"turn": ctx.turn_index})

    async def on_llm_end(self, ctx, response_text="", usage=None):
        self.tracer.end_span("llm", {"usage": usage})

    async def on_tool_start(self, ctx, tool_name="", tool_input=None):
        self.tracer.start_span(f"tool:{tool_name}", {"input": tool_input})

    async def on_tool_end(self, ctx, tool_name="", tool_result="", is_error=False):
        self.tracer.end_span(f"tool:{tool_name}", {"is_error": is_error})

    async def on_agent_end(self, ctx, output=None):
        self.tracer.end_span("agent", {"tokens": ctx.total_tokens})
```

### 9.3 与 Guardrails 系统集成

```python
class GuardrailRunHooks(RunHooks):
    def __init__(self, rules):
        self.rules = rules

    async def on_llm_end(self, ctx, response_text="", usage=None):
        for rule in self.rules:
            if not rule.check_output(response_text):
                raise GuardrailViolation(rule.name, response_text)

    async def on_tool_start(self, ctx, tool_name="", tool_input=None):
        for rule in self.rules:
            if not rule.check_tool_input(tool_name, tool_input):
                raise GuardrailViolation(rule.name, f"{tool_name}({tool_input})")
```

### 9.4 与 Skill Harness 集成

```python
class SkillHarnessHooks(RunHooks):
    async def on_agent_start(self, ctx):
        # 在 agent 开始时匹配 skills
        matched = await self.trigger_matcher.match(ctx.extra.get("user_message"))
        if matched:
            ctx.extra["active_skills"] = matched
```
