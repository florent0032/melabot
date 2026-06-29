"""
MCP 测试。

环境无关的：配置加载、manager 构建客户端、容错（启动失败不抛）。
环境相关的：真正启动一个 MCP server 并转换工具——需要 npx + 对应包，
缺失时优雅 SKIP（不算失败）。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from flagent.core.tools import MCPManager, convert_mcp_tools
from flagent.core.tools.mcp.mcp_meta import load_mcp_meta
from flagent.core.tools.mcp.session import normalize_command
from tests._harness import Skip


async def test_normalize_command_cross_platform():
    is_win = sys.platform == "win32"
    if is_win:
        assert normalize_command("npx") == "npx.cmd"
        assert normalize_command("npx.cmd") == "npx.cmd"
        assert normalize_command("node") == "node.cmd"
        assert normalize_command("/usr/bin/python") == "/usr/bin/python"
    else:
        assert normalize_command("npx.cmd") == "npx"
        assert normalize_command("node.exe") == "node"
        assert normalize_command("npx") == "npx"
        assert normalize_command("python3") == "python3"


async def test_load_mcp_meta():
    meta = load_mcp_meta()
    assert isinstance(meta, dict)
    assert "mcpServers" in meta


async def test_manager_builds_clients():
    """init 应根据配置建出客户端；即使 server 启动失败也不抛异常。"""
    meta = load_mcp_meta()
    enabled = [n for n, c in meta.get("mcpServers", {}).items() if not c.get("disabled", False)]

    manager = MCPManager(None)
    try:
        await manager.init_mcp_server()  # 启动失败会被内部捕获
        names = {c.name for c in manager.all_clients}
        # 配置里启用的 server 都应建出客户端对象（无论是否成功启动）
        for n in enabled:
            assert n in names, f"未建出客户端: {n}"
    finally:
        await manager.cleanup_all_mcp_servers()


async def test_manager_tool_conversion():
    """真正启动 MCP server 并转工具；起不来就 SKIP。"""
    manager = MCPManager(None)
    try:
        await manager.init_mcp_server()
        active = manager.active_clients
        if not active:
            raise Skip("没有成功启动的 MCP server（缺 npx/对应包），跳过工具转换")

        tools = await convert_mcp_tools({c.name: c for c in active})
        assert isinstance(tools, list)
        assert len(tools) > 0, "已启动的 MCP server 应暴露至少一个工具"
    finally:
        await manager.cleanup_all_mcp_servers()


TESTS = [
    test_normalize_command_cross_platform,
    test_load_mcp_meta,
    test_manager_builds_clients,
    test_manager_tool_conversion,
]


if __name__ == "__main__":
    from tests._harness import main
    main(TESTS, "mcp")
