# OpenAI Agents SDK 多 Agent 架构分析

## 项目概述

OpenAI Agents SDK 是一个轻量级但功能强大的多 Agent 工作流构建框架。支持 OpenAI Responses 和 Chat Completions API 以及 100+ 其他 LLM（通过 LiteLLM）。Python 原生，设计简洁。

## 整体架构

```
agents/
├── agent.py           ← Agent 核心定义
├── run.py             ← Runner 运行循环
├── run_config.py      ← 运行配置
├── run_state.py       ← 运行状态（可序列化/恢复）
├── result.py          ← 运行结果类型
├── tool.py            ← 工具系统
├── guardrail.py       ← 安全护栏
├── lifecycle.py       ← 生命周期 Hooks
├── handoffs/
│   └── __init__.py    ← Handoff 机制
├── memory/
│   └── session.py     ← 会话协议
├── tracing/
│   ├── spans.py       ← 追踪 Span
│   └── span_data.py   ← Span 数据类型
└── extensions/
    └── memory/        ← 扩展会话实现
```

## Agent 定义

```python
# agent.py (line 270)
class Agent(Generic[TContext]):
    name: str                                            # Agent 名称
    instructions: str | Callable | None = None           # 系统提示词（静态或动态函数）
    handoffs: list[Agent | Handoff] | None = None        # 可委托的子 Agent
    tools: list[Tool] | None = None                      # 工具列表
    mcp_servers: list[MCPServer] | None = None           # MCP 服务器
    model: str | Model | None = None                     # 模型（默认 gpt-5.4-mini）
    model_settings: ModelSettings | None = None          # 温度、top_p 等
    input_guardrails: list[InputGuardrail] | None = None # 输入安全检查
    output_guardrails: list[OutputGuardrail] | None = None # 输出安全检查
    output_type: type | None = None                      # 结构化输出 Schema
    hooks: AgentHooks | None = None                      # 生命周期回调
    tool_use_behavior: str = "run_llm_again"             # 工具使用后行为
    reset_tool_choice: bool = True                       # 防止无限工具循环

    def clone(**kwargs) -> Agent:
        """浅拷贝 + 覆盖"""

    def as_tool(tool_name, tool_description, ...) -> FunctionTool:
        """将 Agent 转换为可调用工具"""
```

## 多 Agent 编排：两种模式

### 模式一：Handoff（控制权转移）

```python
# handoffs/__init__.py (line 94)
@dataclass
class Handoff:
    tool_name: str                    # 展示给 LLM 的工具名
    tool_description: str             # 展示给 LLM 的描述
    input_json_schema: dict           # 参数 JSON Schema
    on_invoke_handoff: Callable       # 调用时的异步函数
    agent_name: str                   # 目标 Agent 名称
    input_filter: HandoffInputFilter | None  # 过滤传递给下个 Agent 的历史
    nest_handoff_history: bool | None # 是否折叠历史为单条消息
    is_enabled: bool | Callable       # 动态启用/禁用
```

```python
# handoffs/__init__.py (line 222)
# 创建 Handoff 的工厂函数
def handoff(
    agent: Agent,
    tool_name_override: str | None = None,
    tool_description_override: str | None = None,
    on_handoff: Callable | None = None,     # 委托时的回调
    input_type: type | None = None,         # 类型化输入
    input_filter: HandoffInputFilter | None = None,
    is_enabled: bool | Callable = True,
) -> Handoff:
    ...
```

#### Handoff 工作流程

```
用户消息 → Agent A
             ↓ (调用 transfer_to_B 工具)
           Agent B (接管控制权)
             ↓ (返回最终输出或再次委托)
           最终结果
```

#### 输入过滤

```python
# handoffs/__init__.py (line 43)
@dataclass
class HandoffInputData:
    input_history: list           # 输入历史
    pre_handoff_items: list       # 委托前的项目
    new_items: list               # 新项目
    run_context: RunContextWrapper
    input_items: list

# HandoffInputFilter: 过滤/修改下个 Agent 看到的内容
HandoffInputFilter = Callable[[HandoffInputData], HandoffInputData]
```

### 模式二：Agent-as-Tool（控制权保留）

```python
# agent.py (line 508)
def as_tool(
    tool_name: str,
    tool_description: str,
    custom_output_extractor: Callable | None = None,
    is_enabled: bool | Callable = True,
    needs_approval: bool | Callable = False,
) -> FunctionTool:
    """将 Agent 转换为 FunctionTool"""
```

#### Agent-as-Tool vs Handoff 对比

| 特性 | Handoff | Agent-as-Tool |
|------|---------|---------------|
| 控制权 | 转移到目标 Agent | 保留在当前 Agent |
| 输入 | 对话历史 | 生成的输入（非对话历史） |
| 上下文 | 完整历史 | 隔离的输入 |
| 流式支持 | 通过 Runner | 通过 on_stream 回调 |
| 结构化输入 | 通过 input_type | 通过 parameters |
| 审批工作流 | ❌ | 通过 needs_approval |

## Runner 运行循环

```python
# run.py (line 197)
class Runner:
    @staticmethod
    async def run(
        starting_agent: Agent,
        input: str | list,
        context: TContext = None,
        max_turns: int = DEFAULT_MAX_TURNS,  # 默认 10
        run_config: RunConfig = None,
        previous_response_id: str = None,
    ) -> RunResult:
        """异步执行"""
        ...

    @staticmethod
    def run_sync(...) -> RunResult:
        """同步包装"""

    @staticmethod
    def run_streamed(...) -> RunResultStreaming:
        """流式执行"""
```

### 运行循环逻辑

```python
# run.py (lines 219-225)
# 循环逻辑：
# 1. Agent 被调用，传入输入
# 2. 如果是最终输出（匹配 output_type），循环终止
# 3. 如果是 Handoff，循环继续使用新 Agent
# 4. 如果有工具调用，执行工具后重新运行循环
```

### RunConfig

```python
# run_config.py (line 204)
class RunConfig:
    model: str | Model | None
    model_provider: ModelProvider | None
    model_settings: ModelSettings | None
    handoff_input_filter: HandoffInputFilter | None  # 全局 handoff 过滤
    nest_handoff_history: bool | None
    input_guardrails: list[InputGuardrail] | None    # 全局输入护栏
    output_guardrails: list[OutputGuardrail] | None  # 全局输出护栏
    tracing_disabled: bool = False
    workflow_name: str | None
    trace_id: str | None
    trace_metadata: dict | None
    sandbox: SandboxConfig | None
    tool_execution: ToolExecutionConfig | None
    DEFAULT_MAX_TURNS = 10
```

## 工具系统

### 工具类型层次

```python
# tool.py
class Tool(Protocol):           # 基础协议
    name: str
    ...

class FunctionTool:             # 函数工具
    name: str
    description: str
    params_json_schema: dict
    on_invoke_tool: Callable[[ToolContext, str], Awaitable[Any]]
    strict_json_schema: bool
    is_enabled: bool | Callable
    needs_approval: bool | Callable
    timeout_seconds: float | None
    tool_input_guardrails: list
    tool_output_guardrails: list

# 其他工具类型：
ComputerTool       # 计算机操作（鼠标、键盘、截图）
FileSearchTool     # 文件搜索
WebSearchTool      # 网络搜索
CodeInterpreterTool # 代码执行
ImageGenerationTool # 图片生成
ShellTool          # Shell 命令
ApplyPatchTool     # 代码补丁
HostedMCPTool      # 托管 MCP 服务器
CustomTool         # 自定义工具
```

### function_tool 装饰器

```python
# 从 Python 函数自动创建 FunctionTool
# 从类型提示和 docstring 自动生成 Schema
@function_tool
def search_web(query: str, max_results: int = 10) -> list[dict]:
    """搜索网络获取信息"""
    ...
```

## Guardrails 安全框架

### 输入护栏

```python
# guardrail.py (line 72)
class InputGuardrail:
    guardrail_function: Callable  # 检查函数
    run_in_parallel: bool = True  # 与 Agent 并发运行
    name: str | None

# 检查函数返回：
class GuardrailFunctionOutput:
    output_info: Any
    tripwire_triggered: bool  # 触发时抛出 InputGuardrailTripwireTriggered
```

### 输出护栏

```python
# guardrail.py (line 134)
class OutputGuardrail:
    guardrail_function: Callable  # 检查函数
    # 触发时抛出 OutputGuardrailTripwireTriggered
```

### 装饰器

```python
@input_guardrail
async def check_safety(ctx, agent, input) -> GuardrailFunctionOutput:
    if "危险" in str(input):
        return GuardrailFunctionOutput(
            output_info="检测到危险内容",
            tripwire_triggered=True
        )
    return GuardrailFunctionOutput(output_info="安全", tripwire_triggered=False)
```

### 工具级护栏

```python
# tool_guardrails.py
class ToolInputGuardrail:   # 工具输入检查
class ToolOutputGuardrail:  # 工具输出检查
```

## 生命周期 Hooks

```python
# lifecycle.py
class RunHooksBase:           # 运行级 Hooks
    on_llm_start(context, agent, system_prompt, input_items)
    on_llm_end(context, agent, response)
    on_agent_start(context, agent)
    on_agent_end(context, agent, output)
    on_handoff(context, from_agent, to_agent)
    on_tool_start(context, agent, tool)
    on_tool_end(context, agent, tool, result)

class AgentHooksBase:         # Agent 级 Hooks
    on_start(context, agent)
    on_end(context, agent, output)
    on_handoff(context, agent, source)
    on_tool_start(context, agent, tool)
    on_tool_end(context, agent, tool, result)
    on_llm_start(context, agent, system_prompt, input_items)
    on_llm_end(context, agent, response)
```

## 会话/记忆管理

```python
# memory/session.py (line 14)
class Session(Protocol):
    async def get_items(cls) -> list[TResponseInputItem]
    async def add_items(cls, items: list[TResponseInputItem])
    async def pop_item(cls) -> TResponseInputItem | None
    async def clear_session(cls)

# 实现：
SQLiteSession                 # 本地 SQLite
OpenAIConversationsSession    # OpenAI 服务端
RedisSession                  # Redis
MongoDBSession                # MongoDB
SQLAlchemySession             # SQLAlchemy
```

## 追踪和可观测性

```python
# tracing/
class Span:                   # 可追踪操作单元
    trace_id: str
    span_id: str
    span_data: SpanData
    start(), finish(), set_error(), set_output()

# Span 数据类型：
AgentSpanData      # Agent 执行
FunctionSpanData   # 函数调用
GenerationSpanData # LLM 生成
GuardrailSpanData  # 护栏检查
HandoffSpanData    # 委托
ResponseSpanData   # 响应
TurnSpanData       # 轮次
TaskSpanData       # 任务

# 使用：
with trace("my_workflow"):
    with agent_span(agent):
        result = await Runner.run(agent, input)
```

## RunState 运行状态恢复

```python
# run_state.py
class RunState:
    """可序列化的运行状态"""
    # Runner.run() 接受 RunState 作为输入以从之前的中断恢复
    # 支持长时间运行的工作流
```

## 对 FlAgent 的参考价值

1. **Handoff + Agent-as-Tool 双模式**：Handoff 转移控制权（适合对话路由），Agent-as-Tool 保留控制权（适合任务委派）。FlAgent 应实现这两种模式。
2. **Guardrails 框架**：输入/输出护栏可以并行运行，支持装饰器声明式定义，适合 Web UI 的安全需求。
3. **生命周期 Hooks**：`on_llm_start/end`、`on_agent_start/end`、`on_handoff`、`on_tool_start/end` 等细粒度回调，便于实现日志、监控、审计。
4. **追踪系统**：内置 OpenTelemetry 兼容的追踪系统，Span 类型覆盖 Agent、工具、生成、护栏等所有操作。
5. **结构化输出**：`output_type` 参数让 Agent 返回 Pydantic 模型而非自由文本，适合程序化消费。
6. **工具审批工作流**：`needs_approval` 参数让工具在执行前请求用户确认，适合危险操作。
7. **RunState 恢复**：可序列化的运行状态支持长时间工作流的暂停/恢复，适合 FlAgent 的后台任务场景。
