# MCP 工具集成

## MCP 协议简介

MCP（Model Context Protocol）是一个开放协议，让 AI 应用能够连接外部工具服务器。FlAgent 支持三种 MCP 传输方式。

**文件**：`flagent/core/tools/mcp/`

## 架构

```
┌──────────────────────────────────────────┐
│                Agent                      │
│  mcp_servers: List[MCPClient]            │
│  tool_registry: ToolRegistry             │
├──────────────────────────────────────────┤
│           MCPManager                      │
│  管理所有 MCP 服务器的生命周期            │
│  active_clients / failed_clients          │
├──────────┬──────────┬────────────────────┤
│ StdioMCP │ HttpMCP  │  SSE (via mcp SDK) │
│  Client  │  Client  │                    │
│ 本地进程  │ HTTP/SSE │  mcp Python SDK    │
│ npx/node │ streamable│                   │
└──────────┴──────────┴────────────────────┘
```

## MCPClient 传输类型

### StdioMCPClient — 本地进程

通过 stdin/stdout 与本地 MCP 服务器通信：

```python
class StdioMCPClient(MCPClient):
    def __init__(self, name, command, args, env=None):
        # command: "npx", "node", "python" 等
        # args: ["@playwright/mcp@latest"] 等
        # env: 环境变量
```

**典型用例**：Playwright 浏览器自动化

```json
{
    "name": "playwright",
    "transport": "stdio",
    "command": "npx",
    "args": ["@playwright/mcp@latest"]
}
```

### HttpMCPClient — HTTP/SSE

通过 HTTP 与远程 MCP 服务器通信：

```python
class HttpMCPClient(MCPClient):
    def __init__(self, name, url, headers=None):
        # url: "https://mcp.mcd.cn" 等
```

支持三种 HTTP 传输：
- **SSE**：Server-Sent Events 长连接
- **Streamable HTTP**：流式 HTTP
- **普通 HTTP**：请求-响应模式

## MCPTool — MCP 工具适配器

将 MCP 服务器的工具包装为 FlAgent 的 `Tool` 接口：

```python
@dataclass
class MCPToolSpec:
    name: str           # 全局唯一名，如 "playwright:navigate"
    original_name: str  # 服务器内部名，如 "navigate"
    description: str
    inputSchema: dict
    server_name: str    # 所属服务器，如 "playwright"

class MCPTool(Tool):
    def __init__(self, spec: MCPToolSpec, server_instance: MCPClient):
        self._spec = spec
        self._server = server_instance  # 持有连接引用

    @property
    def name(self):
        return self._spec.name  # "playwright:navigate"

    @property
    def toolset(self):
        return f"mcp:{self._spec.server_name}"  # "mcp:playwright"

    async def execute(self, params):
        # 使用原始名称调用（去掉 server 前缀）
        results = await self._server.call_tool_with_reconnect(
            self._spec.original_name, params
        )
        # 格式化结果
        formatted = []
        for content in results.content:
            if isinstance(content, TextContent):
                formatted.append({"content": content.text, "meta": content.meta})
        return {"state": "success", "info": formatted}
```

### 全局唯一命名

多个 MCP 服务器可能都有 `search` 工具，通过 `server:tool` 格式避免冲突：

```python
unique_tool_name = f"{server_name}:{tool_info.name}"
# 例如: "playwright:navigate", "mcd-mcp:search"
```

### toolset 分组

MCP 工具的 toolset 格式为 `mcp:<server_name>`，支持按服务器过滤：

```python
# 只加载 playwright 的工具
toolsets = ["mcp:playwright"]

# 排除某个服务器
exclude_toolsets = ["mcp:unstable-server"]
```

## convert_mcp_tools() — 批量转换

将 MCP 服务器的工具列表转换为 `MCPTool` 实例：

```python
async def convert_mcp_tools(servers: Dict[str, MCPClient]) -> List[MCPTool]:
    available_mcp_tools = []
    for server_name, client in servers.items():
        # 1. 检查连接状态
        if not client.session or not client.active:
            continue

        # 2. 获取工具定义
        mcp_result = await client.list_tools_and_save()

        # 3. 逐个转换
        for tool_info in mcp_result.tools:
            unique_name = f"{server_name}:{tool_info.name}"
            spec = MCPToolSpec(
                name=unique_name,
                original_name=tool_info.name,
                description=tool_info.description,
                inputSchema=tool_info.inputSchema,
                server_name=server_name,
            )
            mcp_tool = MCPTool(spec=spec, server_instance=client)
            available_mcp_tools.append(mcp_tool)

    return available_mcp_tools
```

## MCPManager — 生命周期管理

```python
class MCPManager:
    def __init__(self):
        self.active_clients: List[MCPClient] = []
        self.failed_clients: List[MCPClient] = []

    async def start_all_from_config(self):
        """从配置文件启动所有 MCP 服务器"""
        # 加载 .config/mcp_servers.json
        # 逐个启动，失败的记入 failed_clients

    async def cleanup(self):
        """关闭所有连接"""
```

## MCP 安全验证

`flagent/core/tools/mcp/util.py` 对 Stdio 命令进行安全验证：

```python
# 允许的安全命令
SAFE_COMMANDS = {"python", "python3", "node", "npx", "npm", "uvx", "pip"}

# 危险命令
DANGEROUS_COMMANDS = {"bash", "sh", "sudo", "rm", "dd", "mkfs", "shutdown"}

# Docker 安全检查
def validate_docker_args(args):
    # 拒绝 --privileged, --cap-add=ALL 等特权模式
```

## Server 层的 MCP 集成

在 `agent_factory.py` 中，MCP 工具通过以下流程挂载到 Agent：

```python
async def _attach_mcp_tools(agent, req, toolsets, exclude_toolsets):
    svc = get_mcp_service()
    await svc.ensure_started()  # 确保 MCP 服务器已启动

    clients = svc.manager.active_clients
    allowed = set(req.mcpServers) if req.mcpServers else None
    selected = {c.name: c for c in clients if allowed is None or c.name in allowed}

    mcp_tools = await convert_mcp_tools(selected)

    for tool in mcp_tools:
        if toolsets and tool.toolset not in toolsets:
            continue
        if exclude_toolsets and tool.toolset in exclude_toolsets:
            continue
        await agent.register_tool(tool)
```

## 配置文件格式

`.config/mcp_servers.json`：

```json
[
    {
        "name": "playwright",
        "transport": "stdio",
        "command": "npx",
        "args": ["@playwright/mcp@latest"]
    },
    {
        "name": "mcd-mcp",
        "transport": "streamable_http",
        "url": "https://mcp.mcd.cn"
    }
]
```
