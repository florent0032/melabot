# OpenAI Agents SDK Skills 策略分析

OpenAI Agents SDK 没有独立的 Skill 概念，所有能力都通过 **Tool** 表达。核心是 `@function_tool` 装饰器，将 Python 函数自动转为 LLM 可调用的工具。

## 1. Tool 类型体系

```python
# src/agents/tool.py

Tool = (
    FunctionTool              # 函数工具（最常用）
    | FileSearchTool          # 文件搜索
    | WebSearchTool           # Web 搜索
    | ComputerTool            # 计算机操作
    | HostedMCPTool           # 远程 MCP 工具
    | CustomTool              # 自定义 raw 工具
    | ShellTool               # Shell 命令
    | ApplyPatchTool          # 补丁应用
    | LocalShellTool          # 本地 Shell
    | ImageGenerationTool     # 图像生成
    | CodeInterpreterTool     # 代码解释器
    | ToolSearchTool          # 工具搜索
)
```

## 2. @function_tool 装饰器

最核心的扩展方式，将 Python 函数自动转为 FunctionTool：

```python
# 基本用法

@function_tool
def get_weather(city: str) -> str:
    """获取指定城市的天气信息。

    Args:
        city: 城市名称
    """
    return f"{city}的天气是晴天"

# 带参数用法

@function_tool(
    name_override="custom_name",
    description_override="自定义描述",
    strict_json_schema=True,
    is_enabled=True,                    # bool 或动态 callable
    needs_approval=False,               # bool 或 async callable
    timeout_seconds=30,
    failure_error_function=lambda ctx, e: f"错误: {e}",
)
async def async_tool(param: str) -> str:
    ...
```

### 工作流程

```python
# 1. 解析函数签名，自动生成 JSON Schema
schema = function_schema(func)

# 2. 使用 griffe 自动检测 docstring 风格（google/numpy/sphinx）
# 提取参数描述

# 3. 动态创建 Pydantic model 验证 LLM 输出

# 4. 包装为 FunctionTool dataclass
```

### FunctionTool dataclass

```python
@dataclass
class FunctionTool:
    name: str                              # 工具名称
    description: str                       # 工具描述
    params_json_schema: dict               # 参数 JSON Schema
    on_invoke_tool: Callable               # 执行函数
    strict_json_schema: bool = True        # 严格 JSON Schema
    is_enabled: bool | Callable = True     # 是否对 LLM 可见
    needs_approval: bool | Callable        # 是否需要人工审批
    tool_input_guardrails: list            # 执行前检查
    tool_output_guardrails: list           # 执行后检查
    timeout_seconds: float | None          # 超时时间
    timeout_behavior: str                  # 超时行为："error_as_result" | "raise_exception"
```

### 上下文参数识别

```python
# 函数签名的第一个参数如果是 RunContextWrapper 或 ToolContext，
# 会被自动识别为上下文参数，不出现在 JSON Schema 中

@function_tool
def my_tool(ctx: ToolContext[MyContext], param: str) -> str:
    # ctx 不会出现在 LLM 看到的参数定义中
    user_id = ctx.context.user_id
    ...
```

## 3. Agent 作为 Tool

将整个 Agent 包装为一个工具，区别于 handoff：

```python
# Agent.as_tool() -- Agent 作为工具被调用，原 Agent 继续对话
# Agent handoffs -- 新 Agent 接管对话

research_agent = Agent(
    name="Research Agent",
    instructions="你是一个研究助手...",
    tools=[search_tool],
)

main_agent = Agent(
    name="Main Agent",
    tools=[
        research_agent.as_tool(
            tool_name="research",
            tool_description="调用研究 Agent 进行深度研究",
        )
    ],
)
```

## 4. Tool Guardrails

```python
# src/agents/tool_guardrails.py

@tool_input_guardrail
async def check_input(ctx, agent, input_data) -> GuardrailResult:
    """执行前检查。"""
    if "危险" in input_data:
        return GuardrailResult(behavior="reject_content", message="输入包含危险内容")
    return GuardrailResult(behavior="allow")

@tool_output_guardrail
async def check_output(ctx, agent, output) -> GuardrailResult:
    """执行后检查。"""
    ...
```

## 5. MCP 集成

### 三种传输方式

```python
# MCPServerStdio -- 本地子进程 stdio
server = MCPServerStdio(
    command="python",
    args=["mcp_server.py"],
)

# MCPServerSse -- Server-Sent Events
server = MCPServerSse(
    url="http://localhost:8080/sse",
)

# MCPServerStreamableHttp -- Streamable HTTP
server = MCPServerStreamableHttp(
    url="http://localhost:8080/mcp",
)
```

### MCP -> FunctionTool 转换

```python
# src/agents/mcp/util.py

class MCPUtil:
    @staticmethod
    async def to_function_tool(mcp_tool, server) -> FunctionTool:
        """将 MCP tool 转为 SDK 的 FunctionTool。"""
        schema = mcp_tool.inputSchema.copy()
        schema.setdefault("properties", {})

        return FunctionTool(
            name=mcp_tool.name,
            description=mcp_tool.description or "",
            params_json_schema=schema,
            on_invoke_tool=functools.partial(MCPUtil.invoke_mcp_tool, mcp_tool, server),
            strict_json_schema=True,
        )
```

### Approval 策略

```python
# 多种配置方式
server = MCPServerStdio(
    ...,
    require_approval="always",              # 全局
    # require_approval="never",
    # require_approval={"tool_name": "always"},
    # require_approval={"always": {"tool_names": ["dangerous_tool"]}},
    # require_approval=lambda ctx, agent, tool: True,  # 动态回调
)
```

### MCPServerManager

```python
# 管理多个 MCP server 的生命周期

async with MCPServerManager([server1, server2]) as manager:
    tools = await manager.list_tools()
    # connect_all() / cleanup_all()
    # active_servers -- 只包含成功连接的
    # reconnect(failed_only=True) -- 重连失败的
```

## 6. Handoff 机制

Handoff 本质上也是 Tool：

```python
agent = Agent(
    name="Main",
    handoffs=[sub_agent],  # 注册可委托的子 Agent
)

# 自动创建名为 "transfer_to_{agent_name}" 的 Tool
# LLM 调用该 Tool 时，对话转移到子 Agent
```

## 关键文件索引

| 文件 | 用途 |
|------|------|
| `src/agents/tool.py` | 所有 Tool 类型定义、@function_tool 装饰器 |
| `src/agents/function_schema.py` | 函数签名到 JSON Schema 转换 |
| `src/agents/tool_guardrails.py` | Tool Guardrail |
| `src/agents/agent.py` | Agent 定义、as_tool()、handoffs |
| `src/agents/mcp/server.py` | MCP Server 抽象和三种传输实现 |
| `src/agents/mcp/util.py` | MCP -> FunctionTool 转换 |
| `src/agents/mcp/manager.py` | MCP Server 生命周期管理 |
| `src/agents/run_internal/tool_execution.py` | Tool 执行入口 |
