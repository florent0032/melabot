# AgentScope 2.0 多 Agent 架构分析

## 项目概述

AgentScope 2.0 是阿里巴巴开发的生产级 Python Agent 框架（Python 3.11+），专为"日益增强的 Agent 型 LLM"设计，利用模型推理和工具使用能力而非通过严格提示词约束它们。

## 整体架构

```
AgentScope
├── agent/        ← 统一 Agent 类（无继承层次）
├── message/      ← 消息和内容块类型
├── event/        ← 流式事件系统
├── tool/         ← 工具协议、工具集、内置工具
├── model/        ← 聊天模型基类 + 提供商实现
├── middleware/    ← 拦截钩子（洋葱/管道模式）
├── state/        ← Agent 状态（上下文、摘要、权限、任务）
├── permission/   ← 权限引擎
├── skill/        ← 技能加载器
├── mcp/          ← MCP 客户端
├── workspace/    ← 工作区抽象（本地、Docker、E2B）
├── formatter/    ← 提供商特定消息格式化器
├── credential/   ← API 凭证管理
├── embedding/    ← 嵌入模型集成
└── app/          ← FastAPI Web 应用
```

## Agent 定义

AgentScope 2.0 采用 **单一统一 Agent 类**，通过组合而非继承来配置行为：

```python
# agent/_agent.py (line 94)
class Agent:
    def __init__(
        self,
        name: str,
        system_prompt: str,
        model: ChatModelBase,
        toolkit: Toolkit | None = None,          # 工具集
        middlewares: list[MiddlewareBase] | None = None,  # 中间件
        state: AgentState | None = None,          # 状态管理
        offloader: Offloader | None = None,       # 卸载器
        model_config: ModelConfig = ModelConfig(),
        context_config: ContextConfig = ContextConfig(),
        react_config: ReActConfig = ReActConfig(),
    )
```

### 配置类

```python
# agent/_config.py
class ReActConfig:       # ReAct 循环配置
    max_iters: int = 20           # 最大迭代次数
    stop_on_reject: bool = True   # 拒绝时停止

class ContextConfig:     # 上下文压缩配置
    trigger_ratio: float = 0.8    # 触发压缩的比率
    reserve_ratio: float = 0.1    # 保留比率
    tool_result_limit: int = 3000 # 工具结果 token 限制

class ModelConfig:       # 模型配置
    max_retries: int = 3
    fallback_model: ChatModelBase | None = None
```

## 消息协议：结构化块

### 消息类型

```python
# message/_base.py (line 65)
class Msg(BaseModel):
    name: str                              # 发送者名称
    content: list[ContentBlock]            # 内容块列表
    role: Literal["user", "assistant", "system"]
    id: str
    metadata: dict
    created_at: datetime
    usage: Usage | None
```

### 内容块类型

```python
# message/_block.py
class TextBlock:           # 纯文本
    text: str

class ThinkingBlock:       # 思考/推理内容
    thinking: str
    signature: str | None  # Anthropic 特有

class HintBlock:           # 注入的指令
    hint: str

class DataBlock:           # 二进制数据（图片、音频）
    source: Base64Source | URLSource

class ToolCallBlock:       # 工具调用（带状态机）
    id: str
    name: str
    input: dict
    state: PENDING → ASKING → ALLOWED → SUBMITTED → FINISHED

class ToolResultBlock:     # 工具结果
    tool_call_id: str
    content: list[ContentBlock]
    state: SUCCESS | ERROR | INTERRUPTED | DENIED | RUNNING
```

## ReAct 循环

```python
# agent/_agent.py (line 595)
async def reply(self, msgs: list[Msg]) -> Msg:
    self.state.context.extend(msgs)

    for i in range(self.react_config.max_iters):
        # 检查下一步动作
        action = self._check_next_action()

        if action == "reasoning":
            # 调用 LLM
            response = await self._reasoning()
            if not response.tool_calls:
                return response  # 最终响应

        elif action == "acting":
            # 执行工具调用
            await self._acting(response.tool_calls)

        elif action == "exit":
            break
```

## 工具系统

### ToolBase 协议

```python
# tool/_base.py (line 35)
class ToolBase(ABC):
    name: str
    description: str
    input_schema: dict              # JSON Schema
    is_concurrency_safe: bool       # 是否可并发
    is_read_only: bool              # 是否只读
    is_external_tool: bool          # 是否外部工具
    is_state_injected: bool         # 是否注入状态
    is_mcp: bool                    # 是否 MCP 工具

    @abstractmethod
    def check_permissions(self, tool_input, context) -> PermissionDecision: ...
```

### Toolkit 工具集管理

```python
# tool/_toolkit.py (line 66)
class Toolkit:
    def __init__(self, tools, mcp_clients, skills):
        self.tool_groups = {"basic": ToolGroup(...)}  # basic 组始终激活

    async def call_tool(self, name, args) -> AsyncGenerator[ToolChunk | ToolResponse, None]:
        tool = self._resolve_tool(name)
        # 权限检查
        decision = tool.check_permissions(args, context)
        if decision.denied:
            yield ToolResponse(state=DENIED)
            return
        # 执行工具
        async for chunk in tool.execute(args):
            yield chunk
```

### 工具分组与动态激活

```python
# 工具分为命名组，"basic" 组始终激活
# 其他组可通过 ResetTools 元工具在运行时激活/停用
# 这让 Agent 可以动态扩展自己的能力
```

### 内置工具

| 工具 | 功能 |
|------|------|
| `Bash` | Shell 命令执行 |
| `Read` | 文件读取 |
| `Write` | 文件写入 |
| `Edit` | 文件编辑 |
| `Glob` | 文件搜索 |
| `Grep` | 内容搜索 |
| `ResetTools` | 激活/停用工具组 |
| `SkillViewer` | 查看技能指令 |

## 中间件系统

### 洋葱模式

```python
# middleware/_base.py
class MiddlewareBase:
    async def on_reply(self, msgs, next_handler):
        # 预处理
        result = await next_handler(msgs)
        # 后处理
        return result

    async def on_reasoning(self, msgs, next_handler): ...
    async def on_acting(self, tool_calls, next_handler): ...
    async def on_model_call(self, messages, next_handler): ...
    async def on_compress_context(self, context, next_handler): ...

    def on_system_prompt(self, prompt: str) -> str:
        # 管道模式：顺序转换提示词
        return prompt
```

### TracingMiddleware

```python
# middleware/_tracing/_trace.py
class TracingMiddleware(MiddlewareBase):
    async def on_reply(self, msgs, next_handler):
        with tracer.start_as_current_span("agent.reply"):
            return await next_handler(msgs)
```

## 权限系统

```python
# permission/_engine.py
class PermissionEngine:
    """五种权限模式"""
    # DEFAULT     - 默认，询问用户
    # EXPLORE     - 只读模式
    # ACCEPT_EDITS - 接受编辑
    # BYPASS      - 绕过所有权限
    # DONT_ASK    - 不询问

    def check(self, tool, input, context) -> PermissionDecision:
        # 1. 检查拒绝规则
        # 2. 检查询问规则
        # 3. 检查工具级权限
        # 4. 检查允许规则
        ...
```

## 多 Agent 编排（当前状态）

**重要发现：AgentScope 2.0 目前没有内置的多 Agent 编排模式。**

当前设计是单 Agent ReAct 循环，Agent 本身就是执行单元。多 Agent 协作需要用户自行实现：
- 让一个 Agent 将另一个 Agent 作为工具调用
- 编写自定义中间件协调多个 Agent 实例
- 使用 app 服务层顺序调用 Agent

README 提到"消息中心用于灵活的多 Agent 编排和工作流"是计划中的功能。

## 上下文压缩

```python
# agent/_agent.py (line 259)
async def _compress_context(self):
    if token_count > trigger_ratio * context_size:
        summary = await self.model.generate_structured_output(
            messages=self.state.context,
            schema=SummarySchema(
                task_overview=str,
                current_state=str,
                important_discoveries=list[str],
                next_steps=list[str],
                context_to_preserve=str,
            ),
        )
        self.state.summary = summary
        # 旧消息可通过 Offloader 卸载到工作区存储
```

## 流式事件系统

```python
# event/_event.py
# 所有 Agent 操作产生 AgentEvent 对象（约 20 种事件类型）
# 事件遵循 start/delta/end 模式：
#   TextStartEvent → TextDeltaEvent → TextEndEvent
#   ThinkingStartEvent → ThinkingDeltaEvent → ThinkingEndEvent
#   ToolCallStartEvent → ToolCallDeltaEvent → ToolCallEndEvent
#   ToolResultStartEvent → ToolResultDeltaEvent → ToolResultEndEvent

# 人机交互事件：
#   RequireUserConfirmEvent → UserConfirmResultEvent
#   RequireExternalExecutionEvent → ExternalExecutionResultEvent
```

## 对 FlAgent 的参考价值

1. **消息块协议**：结构化的 `ContentBlock` 类型（Text、Thinking、ToolCall、ToolResult、Data）比纯文本消息更丰富，适合多模态扩展。
2. **工具分组与动态激活**：`ToolGroup` + `ResetTools` 元工具让 Agent 可以运行时调整自己的能力范围。
3. **中间件洋葱模型**：在 ReAct 循环的各个阶段（reply、reasoning、acting、model_call、compress_context）插入拦截点，便于添加追踪、安全检查等功能。
4. **权限引擎**：五级权限模式（DEFAULT/EXPLORE/ACCEPT_EDITS/BYPASS/DONT_ASK）为 Web UI 提供细粒度的工具权限控制。
5. **上下文压缩结构化摘要**：使用 Pydantic Schema 强制 LLM 输出结构化摘要（task_overview、current_state、important_discoveries、next_steps），比自由文本摘要更可靠。
6. **Offloader 协议**：将旧消息卸载到外部存储（本地文件系统、Docker 卷、E2B 沙箱），保持上下文窗口精简。
