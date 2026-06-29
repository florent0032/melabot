# AstrBot 多 Agent 架构分析

## 项目概述

AstrBot 是一个开源的一体化 Agent 聊天机器人平台，桥接 AI LLM 能力与主流即时通讯应用（QQ、微信、Telegram、Discord、Slack、钉钉、飞书、LINE 等）。基于 Python 3.10+，采用事件驱动、Pipeline 架构。

## 整体架构

```
Platform Layer (16+ IM 适配器)
    ↓ AstrMessageEvent
EventBus (异步队列分发)
    ↓
PipelineScheduler (洋葱模型)
    ├─ WakingCheckStage
    ├─ WhitelistCheckStage
    ├─ RateLimitStage
    ├─ ContentSafetyCheckStage
    ├─ ProcessStage ← 核心
    │   ├─ StarRequestSubStage (插件处理)
    │   └─ AgentRequestSubStage (LLM Agent)
    ├─ ResultDecorateStage
    └─ RespondStage
```

## Agent 定义

AstrBot 的 Agent 是一个轻量级泛型数据类：

```python
# astrbot/core/agent/agent.py
@dataclass
class Agent(Generic[TContext]):
    name: str
    instructions: str | None = None          # 系统提示词
    tools: list[str | FunctionTool] | None = None  # 工具列表
    run_hooks: BaseAgentRunHooks[TContext] | None = None  # 生命周期钩子
    begin_dialogs: list[Any] | None = None   # 种子对话
```

Agent 本身不包含执行逻辑，执行由 `ToolLoopAgentRunner` 负责。

## 多 Agent 编排：HandoffTool 模式

### 核心设计

AstrBot 通过 **HandoffTool** 模式实现多 Agent 协作——子 Agent 被包装为工具，主 Agent 通过工具调用委托任务。

```
主 Agent
  ├─ 工具: transfer_to_research_agent(input, image_urls, background_task)
  ├─ 工具: transfer_to_coding_agent(input, image_urls, background_task)
  └─ 工具: transfer_to_review_agent(input, image_urls, background_task)
```

### SubAgentOrchestrator

```python
# astrbot/core/subagent_orchestrator.py (lines 15-104)
class SubAgentOrchestrator:
    """轻量级多 Agent 编排器。不直接执行 Agent，执行通过 HandoffTool 在 FunctionToolExecutor 中完成。"""

    def reload_from_config(self, config):
        for agent_cfg in config.get("subagent_orchestrator", {}).get("subagents", []):
            # 1. 创建 Agent 对象
            agent = Agent(
                name=agent_cfg["name"],
                instructions=agent_cfg["system_prompt"],
            )
            # 2. 包装为 HandoffTool
            handoff_tool = HandoffTool(agent=agent, ...)
            # 3. 注册为主 Agent 可调用的工具
            llm_tools.func_list.append(handoff_tool)
```

### HandoffTool 实现

```python
# astrbot/core/agent/handoff.py (lines 1-64)
class HandoffTool(FunctionTool):
    """当主 Agent 调用 transfer_to_X(input) 时，创建新的 Agent 循环执行子任务。"""

    def __init__(self, agent: Agent, ...):
        super().__init__(
            name=f"transfer_to_{agent.name}",
            description=agent.public_description,
            parameters={
                "input": {"type": "string", "description": "委托的任务描述"},
                "image_urls": {"type": "array", "items": {"type": "string"}},
                "background_task": {"type": "boolean", "description": "是否异步执行"},
            },
            handler=self._handle_handoff,
        )

    async def _handle_handoff(self, event, tool_args):
        # 创建新的 AgentRunner 实例
        # 将 input 传入子 Agent
        # 返回子 Agent 的响应给主 Agent
        ...
```

### 插件式 Agent 注册

```python
# astrbot/core/star/register/star_handler.py (lines 691-721)
@register_agent(name="my_agent", instruction="你是一个代码审查专家", tools=["read_file", "write_file"])
async def my_agent_handler(self, event, tool, tool_args):
    # 此函数成为 HandoffTool 的 handler
    # 可以通过 registering_agent.llm_tool() 注册子工具
    pass
```

## 工具系统

### FunctionTool

```python
# astrbot/core/agent/tool.py (lines 41-74)
class FunctionTool(BaseModel, Generic[TContext]):
    name: str
    description: str
    parameters: dict  # JSON Schema
    handler: Callable  # 异步处理函数
    active: bool = True
    is_background_task: bool = False
```

### 工具执行器

```python
# astrbot/core/agent/runners/tool_loop_agent_runner.py
class ToolLoopAgentRunner(BaseAgentRunner[TContext]):
    async def step(self) -> AsyncGenerator[AgentResponse, None]:
        # 1. 发送消息给 LLM
        # 2. 解析响应中的 tool_calls
        # 3. 逐个执行工具调用
        # 4. 将工具结果追加到上下文
        # 5. 返回 AgentResponse

    async def step_until_done(self) -> AsyncGenerator[AgentResponse, None]:
        # 循环 step() 直到 LLM 返回最终响应或达到 max_step
```

## 事件驱动 Pipeline

### 洋葱模型执行

```python
# astrbot/core/pipeline/scheduler.py (lines 50-62)
class PipelineScheduler:
    async def execute(self, event: AstrMessageEvent):
        async def run_stage(idx):
            if idx >= len(self.stages):
                return
            result = self.stages[idx].process(event)
            if isinstance(result, AsyncGenerator):
                await result.__anext__()      # 预处理
                await run_stage(idx + 1)       # 递归执行后续阶段
                try:
                    await result.__anext__()   # 后处理
                except StopAsyncIteration:
                    pass
            else:
                await run_stage(idx + 1)

        await run_stage(0)
```

### EventBus

```python
# astrbot/core/event_bus.py (lines 23-68)
class EventBus:
    async def dispatch(self, event: AstrMessageEvent):
        unified_msg_origin = event.unified_msg_origin
        config_id = AstrBotConfigManager.get_conf_info(unified_msg_origin)
        pipeline = self.pipeline_schedulers[config_id]
        asyncio.create_task(pipeline.execute(event))
```

## 插件系统 ("Star")

### 装饰器注册

```python
@register_command("hello")           # 命令处理器
@register_llm_tool("web_search")     # LLM 工具
@register_agent("helper")            # 子 Agent
@register_on_agent_begin()           # Agent 开始钩子
@register_on_agent_done()            # Agent 结束钩子
@register_on_using_llm_tool()        # 工具调用前钩子
@register_on_llm_tool_respond()      # 工具调用后钩子
```

### 事件类型 (16 种)

```python
class EventType(Enum):
    OnAstrBotLoaded = 1
    OnMessageReceived = 2
    OnLLMRequest = 3
    OnLLMResponse = 4
    OnAgentBegin = 5
    OnAgentDone = 6
    OnUsingLLMTool = 7
    OnLLMToolRespond = 8
    OnDecoratingResult = 9
    OnMessageSent = 10
    OnStarRegistered = 11
    OnStarUnregistered = 12
    OnCallingFuncToolEvent = 13
    OnAfterMessageSentEvent = 14
    OnOtherMessages = 15
    OnError = 16
```

## 上下文管理

```python
# astrbot/core/agent/context/manager.py (lines 1-122)
class ContextManager:
    def compress(self, messages, token_count):
        # 策略 1: 按轮次截断
        if len(messages) > enforce_max_turns:
            messages = messages[-enforce_max_turns:]

        # 策略 2: LLM 压缩
        if token_count > max_tokens:
            summary = await self.llm.summarize(messages[:split_point])
            messages = [summary] + messages[split_point:]
```

## 对 FlAgent 的参考价值

1. **HandoffTool 模式**：将子 Agent 包装为工具，是最简单的多 Agent 实现方式。FlAgent 可以直接复用此模式，因为已有完整的工具调用框架。
2. **插件式 Agent 注册**：`@register_agent` 装饰器让用户通过插件定义新 Agent，无需修改核心代码。
3. **洋葱模型 Pipeline**：消息处理分为多个有序阶段，每个阶段有预处理和后处理，便于扩展安全检查、限流等功能。
4. **多平台适配器抽象**：统一的 `Platform` 基类和 `AstrMessageEvent` 事件对象，让同一套 Agent 逻辑适配多个 IM 平台。
5. **上下文压缩双策略**：按轮次截断（快速）+ LLM 压缩（智能），可根据场景选择。
