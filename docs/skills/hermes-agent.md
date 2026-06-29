# Hermes Agent Skills 策略分析

Hermes Agent 采用 **Tool + Skill + Plugin** 三层架构，是最复杂的 Skill 系统之一。Tool 是代码级函数，Skill 是 Markdown 级指令，Plugin 是可插拔的扩展包。

## 1. Tool 定义格式（代码级）

Tool 以 Python 模块形式存在，在模块顶层通过 `registry.register()` 自注册：

```python
# tools/terminal_tool.py（简化）

from tools.registry import registry

TERMINAL_SCHEMA = {
    "name": "terminal",
    "description": "在终端中执行命令...",
    "parameters": {
        "type": "object",
        "properties": {
            "command": {"type": "string", "description": "要执行的命令"},
            "workdir": {"type": "string", "description": "工作目录"},
        },
        "required": ["command"],
    },
}

async def _handle_terminal(args, **kwargs):
    # 执行逻辑...
    return json.dumps(result)

registry.register(
    name="terminal",
    toolset="terminal",
    schema=TERMINAL_SCHEMA,
    handler=_handle_terminal,
    check_fn=check_terminal_requirements,  # 可用性检查
    emoji="💻",
    max_result_size_chars=100_000,
)
```

### ToolRegistry 注册表

```python
# tools/registry.py（简化）

class ToolRegistry:
    def __init__(self):
        self._tools: dict[str, ToolEntry] = {}
        self._generation = 0  # 缓存失效计数器

    def register(self, name, toolset, schema, handler, check_fn=None, **kwargs):
        entry = ToolEntry(
            name=name,
            toolset=toolset,
            schema=schema,
            handler=handler,
            check_fn=check_fn,
            **kwargs,
        )
        self._tools[name] = entry
        self._generation += 1  # 触发缓存失效

    def dispatch(self, name, args):
        entry = self._tools.get(name)
        if not entry:
            return {"error": f"Unknown tool: {name}"}
        return entry.handler(args)
```

### 自动发现机制

```python
# tools/registry.py

def discover_builtin_tools():
    """扫描 tools/ 目录，通过 AST 解析发现自注册的模块。"""
    tools_dir = Path(__file__).parent
    for py_file in tools_dir.glob("*.py"):
        if py_file.name in ("__init__.py", "registry.py"):
            continue
        # AST 解析：检查文件顶层是否有 registry.register(...) 调用
        tree = ast.parse(py_file.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and is_registry_register(node):
                importlib.import_module(f"tools.{py_file.stem}")
                break
```

## 2. Skill 定义格式（Markdown 级）

Skill 是 YAML frontmatter + Markdown 正文的文件，存储在 `~/.hermes/skills/`：

```yaml
---
name: skill-name
description: Brief description（最多 1024 字符）
version: 1.0.0
license: MIT
platforms: [macos, linux, windows]
prerequisites:
  env_vars: [API_KEY]
  commands: [curl, jq]
metadata:
  hermes:
    tags: [fine-tuning, llm]
    related_skills: [peft, lora]
---
# Skill 标题

完整的指令内容...

你可以使用模板变量：
- ${HERMES_SKILL_DIR} -- Skill 目录路径
- ${HERMES_SESSION_ID} -- 当前会话 ID

也可以执行内联 shell：
!`echo "当前时间: $(date)"`
```

### 渐进式披露（Progressive Disclosure）

```
Tier 1: 只展示 name + description（token 高效）
Tier 2: 加载完整 SKILL.md 内容
Tier 3: 加载关联文件（references/, templates/, scripts/, assets/）
```

## 3. Skill 执行流程

```python
# agent/skill_commands.py（简化）

async def _load_skill_payload(skill_name, args):
    # 1. 解析 Skill（本地、插件、或远程 Hub）
    skill = resolve_skill(skill_name)

    # 2. 预处理：模板变量替换、内联 shell 执行
    content = preprocess_skill(skill.markdown, args)

    # 3. 注入为 user message
    return content
```

```python
# agent/skill_preprocessing.py（简化）

def preprocess_skill(content, args):
    # 模板变量替换
    content = content.replace("${HERMES_SKILL_DIR}", skill_dir)
    content = content.replace("${HERMES_SESSION_ID}", session_id)

    # 内联 shell 执行（!`command`）
    content = re.sub(r'!`([^`]+)`', lambda m: run_shell(m.group(1)), content)

    return content
```

## 4. 四层 Tool/Skill 发现

### Layer 1: 内置 Tool

```python
# tools/registry.py
discover_builtin_tools()  # AST 扫描 tools/*.py
```

### Layer 2: Plugin Tool

```python
# hermes_cli/plugins.py

class PluginManager:
    def discover_and_load(self):
        # 1. 内置插件（<repo>/plugins/<name>/）
        # 2. 用户插件（~/.hermes/plugins/）
        # 3. 项目插件（./.hermes/plugins/）
        # 4. Pip 入口点插件
```

每个 Plugin 有 `plugin.yaml` manifest：

```yaml
name: my-plugin
kind: standalone
provides_tools: [tool1, tool2]
provides_hooks: [pre_tool_call]
```

### Layer 3: MCP Tool

```python
# tools/mcp_tool.py

async def discover_mcp_tools(config):
    """从 mcp_servers 配置连接 MCP server，发现并注册工具。"""
    for server_config in config.get("mcp_servers", []):
        client = create_mcp_client(server_config)
        await client.connect()
        tools = await client.list_tools()
        for tool in tools:
            registry.register(
                name=f"mcp-{server_config['name']}:{tool.name}",
                toolset=f"mcp-{server_config['name']}",
                schema=tool.inputSchema,
                handler=lambda args, s=client, n=tool.name: s.call_tool(n, args),
            )
```

### Layer 4: Skill Hub（远程 Skill 市场）

```python
# tools/skills_hub.py

class SkillsHub:
    sources = [
        GitHubSource(),      # GitHub 仓库（openai/skills, anthropics/skills 等）
        SkillsShSource(),    # skills.sh 目录（20k+ skills）
        ClawHubSource(),     # clawhub.ai（50k+ skills）
        UrlSource(),         # 任意 HTTP URL
    ]

    async def search(self, query):
        # 从所有源搜索 Skill
        # 下载后经过隔离区 + 安全扫描
```

## 5. Plugin 系统

```python
# hermes_cli/plugins.py

class PluginContext:
    def register_tool(self, name, schema, handler, override=False):
        """插件通过此方法注册新 Tool。"""
        registry.register(name=name, schema=schema, handler=handler, override=override)

class PluginManager:
    # 插件种类：
    # - standalone: 独立插件
    # - backend: 后端插件（自动加载）
    # - exclusive: 排他插件
    # - platform: 平台插件（自动加载）
    # - model-provider: 模型提供者插件
```

## 6. MCP 双向集成

### 作为 Client

```python
# tools/mcp_tool.py
# 连接 MCP server，发现工具，注册到 registry
```

### 作为 Server

```python
# mcp_serve.py

# hermes mcp serve -- 启动 MCP server
# 暴露 9 个工具：
# - conversations_list
# - conversation_get
# - messages_read
# - messages_send
# - events_poll / events_wait
# - permissions_list_open / permissions_respond
# - channels_list
# - attachments_fetch
```

## 关键文件索引

| 文件 | 用途 |
|------|------|
| `tools/registry.py` | Tool 注册表（单例） |
| `model_tools.py` | Tool 发现 + 分发 API |
| `agent/tool_executor.py` | Tool 执行（顺序/并发） |
| `tools/skills_tool.py` | Skill 查看工具 |
| `tools/skill_manager_tool.py` | Skill 管理（创建/编辑/删除） |
| `tools/skills_hub.py` | 远程 Skill 市场 |
| `tools/skills_guard.py` | Skill 安全扫描 |
| `agent/skill_commands.py` | Slash command 分发 |
| `agent/skill_preprocessing.py` | Skill 预处理（模板/Shell） |
| `agent/skill_bundles.py` | Skill 打包 |
| `tools/mcp_tool.py` | MCP Client |
| `mcp_serve.py` | MCP Server |
| `hermes_cli/plugins.py` | Plugin 系统 |
