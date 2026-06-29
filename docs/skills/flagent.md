# FlAgent Skills 策略现状

FlAgent 当前的 Tool 系统已基本完整，但 Skill 系统尚处于初步阶段（server 层 CRUD，未集成到 core 运行时）。

## 1. Tool 定义格式

### Tool 抽象基类

```python
# flagent/core/tools/base.py

class Tool(ABC):
    @property
    @abstractmethod
    def name(self) -> str:
        """工具唯一名称。"""
        ...

    @property
    @abstractmethod
    def toolset(self) -> str:
        """工具所属的分类集合名。"""
        ...

    @property
    @abstractmethod
    def description(self) -> str:
        """工具功能描述。"""
        ...

    @property
    @abstractmethod
    def parameters(self) -> dict:
        """JSON Schema 格式的参数定义。"""
        ...

    @abstractmethod
    async def execute(self, **kwargs) -> Any:
        """执行逻辑。"""
        ...

    def to_schema(self) -> dict:
        """转为 OpenAI function calling 格式。"""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }
```

### LocalFunctionTool 便捷子类

```python
# flagent/core/tools/base.py

class LocalFunctionTool(Tool):
    """将普通 async 函数包装为 Tool 实例。"""

    def __init__(self, func, name, description, schema, toolset):
        self._func = func
        self._name = name
        self._description = description
        self._schema = schema
        self._toolset = toolset

    async def execute(self, **kwargs):
        return await self._func(**kwargs)
```

### LLMToolDef 内部数据模型

```python
# flagent/core/configs/schemas/tool.py

class LLMToolDef(BaseModel):
    name: str
    description: str
    input_schema: dict
    handler: Callable          # 执行函数
    toolset: str
    is_async: bool = True
    env_required: list[str] = []
    max_result_size_chars: int = 10000
    icon: str | None = None
```

## 2. Tool 注册和发现机制

### ToolRegistry

```python
# flagent/core/tools/tool_registry.py

class ToolRegistry:
    def __init__(self):
        self._tools: Dict[str, LLMToolDef] = {}
        self._lock = threading.RLock()

    def register(self, tool: Tool):
        """注册 Tool 实例。同名且已有 toolset 的工具被拒绝。"""
        if tool.name in self._tools and self._tools[tool.name].toolset:
            logger.error("Tool {} already registered", tool.name)
            return
        self._tools[tool.name] = LLMToolDef(
            name=tool.name,
            description=tool.description,
            input_schema=tool.parameters,
            handler=tool.execute,
            toolset=tool.toolset,
        )

    def get_openai_style_schema(self) -> list[dict]:
        """转为 OpenAI function calling 格式列表。"""
        return [tool.to_schema() for tool in self._tools.values()]

# 模块级全局单例
registry = ToolRegistry()
```

### 自动发现机制（AST 扫描）

```python
# flagent/core/tools/tool_registry.py

def discover_builtin_tools() -> list[str]:
    """扫描 tools/ 目录，通过 AST 解析发现自注册的模块。"""
    tools_dir = Path(__file__).parent
    imported = []

    for py_file in tools_dir.glob("*.py"):
        if py_file.name in ("__init__.py", "tool_registry.py", "mcp.py"):
            continue

        # AST 解析：检查文件顶层是否有 registry.register(...) 调用
        source = py_file.read_text()
        tree = ast.parse(source)
        has_register = any(
            isinstance(node, ast.Call) and is_registry_register(node)
            for node in ast.walk(tree)
        )

        if has_register:
            module_name = f"flagent.core.tools.{py_file.stem}"
            importlib.import_module(module_name)
            imported.append(py_file.stem)

    return imported
```

### Agent 层注册

```python
# flagent/core/agent/agent.py

class Agent:
    def __init__(self):
        self.tool_registry = ToolRegistry()  # 每个 Agent 实例独立

    def register_tool(self, tool: Tool):
        """幂等注册（已存在同名则跳过）。"""
        if not self.tool_registry.has(tool.name):
            self.tool_registry.register(tool)

    async def get_available_tools(self):
        """获取所有可用工具（静态 + MCP）。"""
        # 1. 注册内置工具
        for tool_cls in _BUILTIN_TOOL_CLASSES:
            self.register_tool(cls())

        # 2. 注册 MCP 工具
        mcp_tools = await self.get_available_mcp_tools()
        for tool in mcp_tools:
            self.register_tool(tool)
```

## 3. Tool 执行流程

```python
# flagent/core/tools/tool_executor.py

class ToolExecutor:
    def __init__(self, agent, context):
        self.agent = agent
        self.context = context
        self.tool_calls: List[ToolCallRecord] = []

    async def execute_single_tool(self, tool_call: ToolUseBlock) -> ToolResultBlock:
        """执行单个工具。"""
        tool_def = self.agent.tool_registry.get(tool_call.name)

        try:
            result = await tool_def.handler(tool_call.input)
            return ToolResultBlock(
                type="tool_result",
                tool_use_id=tool_call.id,
                content=json.dumps(result, ensure_ascii=False),
                is_error=False,
            )
        except Exception as e:
            return ToolResultBlock(
                type="tool_result",
                tool_use_id=tool_call.id,
                content=json.dumps({"error": str(e)}, ensure_ascii=False),
                is_error=True,
            )
```

```python
# flagent/core/agent/run_loop.py - run_single_step()

async def run_single_step(messages, agent, tool_executor, options, context, ...):
    # 1. 获取 tool schema 列表
    tool_schemas = agent.tool_registry.get_openai_style_schema()

    # 2. 调用 LLM
    response = await agent.provider.chat(messages, agent.model, tools=tool_schemas)

    # 3. 提取 tool_use blocks
    tool_parts = extract_tool_calls(response)

    # 4. 逐个执行工具
    if tool_parts:
        for tub in tool_parts:
            block = await tool_executor.execute_single_tool(tub)
            tool_results.append(block)

    # 5. 构造 tool message 追加到 conversation
    toolMessage = await construct_tool_message(tool_results)
    new_messages.append(toolMessage)
```

## 4. 内置 Tool 列表

| 工具名 | 文件 | toolset | 功能 |
|--------|------|---------|------|
| `execute_shell` | `shell.py` | `SYSTEM` | 跨平台 Shell 命令执行 |
| `memory` | `memory_tool.py` | `Memory` | 长期记忆 CRUD |
| `get_weather` | `get_weather.py` | `For testing` | 天气查询（测试用） |
| `kb_manager` | `kb_tool.py` | `Knowledge Base` | 知识库管理 |
| 文件操作 | `file_tools.py` | -- | 文件读写/编辑/搜索 |
| 语料库 | `corpus_tool.py` | -- | 语料库全文检索 |

## 5. MCP 集成

### MCPTool

```python
# flagent/core/tools/mcp/mcp.py

class MCPTool(Tool):
    """继承 Tool 基类，持有 MCPToolSpec 和 server 实例引用。"""

    def __init__(self, spec: MCPToolSpec, server):
        self._spec = spec
        self._server = server

    @property
    def name(self):
        return f"{self._spec.server_name}:{self._spec.name}"  # 全局唯一名

    @property
    def toolset(self):
        return f"mcp:{self._spec.server_name}"

    async def execute(self, **kwargs):
        return await self._server.call_tool_with_reconnect(
            self._spec.original_name, kwargs
        )
```

### MCPManager

```python
# flagent/core/tools/mcp/manager.py

class MCPManager:
    """管理所有 MCP server 的生命周期。"""

    async def __aenter__(self):
        # 从 mcp_servers.json 加载配置
        # 创建 StdioMCPClient 或 HttpMCPClient
        # 逐一连接并获取工具列表
        for server_config in self._configs:
            client = create_client(server_config)
            await client.connect()
            self._active_clients[server_config.name] = client

    async def __aexit__(self, *args):
        for client in self._active_clients.values():
            await client.cleanup()
```

### 安全验证

```python
# flagent/core/tools/mcp/util.py

# stdio 命令白名单/黑名单
ALLOWED_COMMANDS = ["python", "node", "npx", "uvx"]
DENIED_COMMANDS = ["bash", "sh", "curl", "sudo"]

# args 注入检测
DENIED_PATTERNS = ["-c ", "--privileged", "--rm"]
```

## 6. Skill 系统（初步阶段）

### 数据模型

```python
# flagent/server/schemas/advanced.py

class SkillDTO(BaseModel):
    id: str
    name: str
    description: str
    enabled: bool = True
    source: str = "local"           # local / builtin / marketplace
    trigger: str = ""               # 触发条件描述
    instructions: str = ""          # Skill 正文（Markdown 指令）
    tools: list[str] = []           # 关联的工具名列表
    icon: str | None = None
    version: str = "1.0.0"
    status: str = "ready"           # ready / planned
```

### SkillService（CRUD）

```python
# flagent/server/services/skill_service.py

class SkillService:
    """持久化到 .config/skills.json。"""

    def list_skills(self) -> list[SkillDTO]: ...
    def get_skill(self, skill_id) -> SkillDTO | None: ...
    def create_skill(self, data: SkillUpsert) -> SkillDTO: ...
    def update_skill(self, skill_id, data: SkillUpsert) -> SkillDTO: ...
    def set_enabled(self, skill_id, enabled: bool) -> None: ...
    def delete_skill(self, skill_id) -> None: ...
```

### 种子 Skill

```python
# 内置两个种子 Skill（状态均为 planned）

SEED_SKILLS = [
    SkillDTO(
        id="deep-research",
        name="深度研究",
        description="深度研究技能",
        trigger="用户需要深度研究时",
        instructions="...",
        tools=["kb_search"],
        status="planned",
    ),
    SkillDTO(
        id="frontend-design",
        name="前端设计",
        description="前端设计技能",
        trigger="用户需要前端设计时",
        instructions="...",
        tools=[],
        status="planned",
    ),
]
```

### REST API

```
GET    /api/skills              -- 列表
POST   /api/skills              -- 创建
PUT    /api/skills/{id}         -- 更新
POST   /api/skills/{id}/toggle  -- 启用/禁用
DELETE /api/skills/{id}         -- 删除
```

### 与 Core 的集成现状

⚠️ **未集成**：Skill 的 `instructions` 和 `tools` 字段预留了将来自定义 Agent 行为的接口，但目前 core 层（agent/runner/run_loop）中没有任何 Skill 的运行时集成代码。

**待实现：**
- Skill 内容注入到 system prompt 或 user message
- Skill 关联的工具自动注册
- 用户 `/skill-name` slash command 调用
- Model 通过 Skill 工具调用
- 条件激活（根据用户意图自动路由到 Skill）

## 关键文件索引

| 功能 | 文件路径 |
|------|----------|
| Tool 抽象基类 | `flagent/core/tools/base.py` |
| ToolRegistry 注册表 | `flagent/core/tools/tool_registry.py` |
| ToolExecutor 执行器 | `flagent/core/tools/tool_executor.py` |
| 内置工具 | `flagent/core/tools/shell.py`、`file_tools.py`、`memory_tool.py` 等 |
| MCPTool | `flagent/core/tools/mcp/mcp.py` |
| MCPClient | `flagent/core/tools/mcp/session.py` |
| MCPManager | `flagent/core/tools/mcp/manager.py` |
| MCP 安全验证 | `flagent/core/tools/mcp/util.py` |
| Skill 数据模型 | `flagent/server/schemas/advanced.py` |
| SkillService | `flagent/server/services/skill_service.py` |
| Skill REST API | `flagent/server/routers/skills.py` |
