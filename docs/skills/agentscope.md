# AgentScope Skills 策略分析

AgentScope 采用 **Tool + Skill + Toolkit 分组** 架构。Tool 是可调用的函数，Skill 是 Markdown 指令，Toolkit 通过分组管理工具的可见性。

## 1. Tool 定义格式

### ToolBase 抽象基类

```python
# src/agentscope/tool/_base.py

class ToolBase(ABC):
    name: str                                    # 工具名称
    description: str                             # 工具描述
    input_schema: dict[str, Any]                 # JSON Schema 参数定义
    is_concurrency_safe: bool = True             # 是否可并发调用
    is_read_only: bool = True                    # 是否只读
    is_external_tool: bool = False               # 是否为外部工具
    is_state_injected: bool = False              # 是否需要注入 agent state
    is_mcp: bool = False                         # 是否为 MCP 工具
    mcp_name: str | None = None                  # MCP 服务名

    @abstractmethod
    async def __call__(self, **kwargs) -> ToolChunk | AsyncGenerator[ToolChunk, None]:
        """执行工具。"""
        ...

    @abstractmethod
    async def check_permissions(self, tool_input, context) -> PermissionDecision:
        """权限检查。"""
        ...
```

### FunctionTool 适配器

将普通 Python 函数包装为 ToolBase：

```python
# src/agentscope/tool/_adapters.py

FunctionTool(
    func=my_function,               # 普通 Python 函数
    name="custom_name",             # 可选，默认用函数名
    description="...",              # 可选，默认从 docstring 提取
    is_concurrency_safe=True,
    is_read_only=False,
    is_state_injected=False,
)

# 自动从函数签名和 docstring 提取 JSON Schema
# 支持同步/异步函数以及同步/异步生成器
# 权限检查默认为 ASK（需要用户确认）
```

## 2. Skill 定义格式

```python
# src/agentscope/skill/_base.py

@dataclass
class Skill:
    name: str           # Skill 名称
    description: str    # 一行描述
    dir: str            # Skill 所在目录
    markdown: str       # 完整的指令内容（Markdown）
    updated_at: float   # 最后更新时间
```

### SKILL.md 文件格式

```yaml
---
name: skill-name
description: Brief description
---
# Skill 标题

完整的指令内容...
```

### Skill 与 Tool 的核心区别

```
Tool:  可被 LLM 直接调用的函数
Skill: 一组指令，Agent 必须先通过 SkillViewer 工具读取内容，再按指令使用 Tool
```

## 3. Toolkit 分组管理

```python
# src/agentscope/tool/_toolkit.py

class Toolkit:
    def __init__(
        self,
        tools: list[ToolBase],                              # Python 工具对象
        skills_or_loaders: list[str | Skill | SkillLoaderBase],  # Skill 路径或加载器
        mcps: list[MCPClient],                              # MCP 客户端
        tool_groups: list[ToolGroup],                       # 工具分组
    ):
        # 自动创建 "basic" 默认分组（始终激活）
        # 额外分组可通过 tool_groups 注册
```

### 工具发现

```python
def _get_available_tools(self):
    """动态发现：每次调用时根据当前激活的分组过滤。"""
    tools = {}

    # 1. 始终包含 "basic" 分组
    tools.update(self._groups["basic"].tools)

    # 2. 包含当前激活的其他分组
    for group in self._active_groups:
        tools.update(group.tools)

    # 3. 如果有 Skill，自动注入 SkillViewer 工具
    if self._skills:
        tools["Skill"] = SkillViewer(self._skills)

    # 4. 如果有非 basic 分组，注入 ResetTools 元工具
    if len(self._groups) > 1:
        tools["reset_tools"] = ResetTools(self)

    return tools
```

## 4. Tool 执行流程

```python
# src/agentscope/tool/_toolkit.py

async def call_tool(self, tool_call, state):
    """执行工具。"""

    # 1. 工具查找
    tools = self._get_available_tools()
    if tool_call.name not in tools:
        if tool_call.name in self._inactive_tools:
            return ToolGroupInactiveError(...)
        return ToolNotFoundError(...)

    tool = tools[tool_call.name]

    # 2. 参数解析
    kwargs = _json_loads_with_repair(tool_call.arguments)

    # 3. 状态注入
    if tool.is_state_injected:
        kwargs["_agent_state"] = state

    # 4. 调用分发
    if asyncio.iscoroutinefunction(tool):
        result = await tool(**kwargs)
    else:
        result = tool(**kwargs)

    # 5. 结果流式处理（ToolChunk）
    async for chunk in normalize_result(result):
        yield chunk
```

## 5. 内置 Tool 清单

| 工具名 | 功能 | 只读 |
|--------|------|------|
| `Bash` | 执行 bash 命令（tree-sitter 危险检测） | 动态 |
| `Read` | 读取文件（支持图片、PDF） | 是 |
| `Write` | 写入文件（要求先读取） | 否 |
| `Edit` | 精确字符串替换编辑 | 否 |
| `Glob` | glob 模式文件搜索 | 是 |
| `Grep` | ripgrep 内容搜索 | 是 |
| `SkillViewer` | 查看 Skill 指令内容 | 是 |
| `ResetTools` | 激活/停用工具分组 | 否 |
| `TaskCreate/Get/List/Update` | 任务管理 | 否 |

## 6. MCP 集成

```python
# src/agentscope/tool/_adapters.py

class MCPTool(ToolBase):
    """将 MCP 协议工具转为 ToolBase。"""

    def __init__(self, mcp_tool, client):
        # 工具名自动添加 mcp__{server_name}__ 前缀
        self.name = f"mcp__{client.server_name}__{mcp_tool.name}"
        self.is_mcp = True
        self.mcp_name = client.server_name

    async def __call__(self, **kwargs):
        return await self.client.call_tool(self.original_name, kwargs)
```

## 关键文件索引

| 文件 | 用途 |
|------|------|
| `src/agentscope/tool/_base.py` | ToolBase 抽象基类 |
| `src/agentscope/tool/_adapters.py` | FunctionTool、MCPTool 适配器 |
| `src/agentscope/tool/_toolkit.py` | Toolkit 分组管理 |
| `src/agentscope/tool/_builtin/` | 内置工具（Bash, Read, Write 等） |
| `src/agentscope/skill/_base.py` | Skill 定义 |
| `src/agentscope/skill/_local_loader.py` | 本地 Skill 加载器 |
