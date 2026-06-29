"""测试 MCP list_tools_and_save 重连机制。

验证场景：
1. list_tools_and_save 正常工作
2. session 关闭后自动重连并重试
3. 重连失败时正确抛出异常
"""

import asyncio
import anyio
from unittest.mock import AsyncMock, MagicMock, patch

from flagent.core.tools.mcp.session import MCPClient


class MockMCPClient(MCPClient):
    """用于测试的 Mock MCP Client。"""

    async def _create_transport_session(self, cfg):
        return MagicMock()


async def test_list_tools_normal():
    """测试正常情况下的 list_tools_and_save。"""
    print("\n=== Test 1: list_tools_and_save 正常工作 ===")

    client = MockMCPClient(name="test-server")
    client.session = MagicMock()
    client.session.list_tools = AsyncMock(return_value=MagicMock(tools=[]))

    result = await client.list_tools_and_save()

    assert result is not None
    assert client.tools == []
    client.session.list_tools.assert_called_once()
    print("  ✅ 通过")


async def test_list_tools_reconnect_on_closed():
    """测试 session 关闭后自动重连。"""
    print("\n=== Test 2: session 关闭后自动重连 ===")

    client = MockMCPClient(name="test-server")
    client.session = MagicMock()

    # 第一次调用抛出 ClosedResourceError，第二次成功
    call_count = 0
    async def mock_list_tools():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise anyio.ClosedResourceError()
        return MagicMock(tools=[])

    client.session.list_tools = mock_list_tools

    # Mock 重连方法
    async def mock_reconnect():
        # 重连后 session 仍然可用
        pass

    client._reconnect = mock_reconnect

    result = await client.list_tools_and_save()

    assert result is not None
    assert call_count == 2  # 第一次失败，第二次成功
    print("  ✅ 通过（自动重连后成功）")


async def test_list_tools_reconnect_still_fails():
    """测试重连后仍然失败的情况。"""
    print("\n=== Test 3: 重连后仍然失败 ===")

    client = MockMCPClient(name="test-server")
    client.session = MagicMock()

    # 每次调用都抛出 ClosedResourceError
    async def mock_list_tools():
        raise anyio.ClosedResourceError()

    client.session.list_tools = mock_list_tools

    # Mock 重连方法
    async def mock_reconnect():
        pass

    client._reconnect = mock_reconnect

    try:
        await client.list_tools_and_save()
        assert False, "应该抛出异常"
    except anyio.ClosedResourceError:
        print("  ✅ 通过（正确抛出 ClosedResourceError）")


async def test_list_tools_no_session():
    """测试 session 为 None 的情况。"""
    print("\n=== Test 4: session 为 None ===")

    client = MockMCPClient(name="test-server")
    client.session = None

    try:
        await client.list_tools_and_save()
        assert False, "应该抛出异常"
    except Exception as e:
        assert "not initialized" in str(e)
        print("  ✅ 通过（正确抛出初始化异常）")


async def main():
    print("=" * 50)
    print("MCP list_tools_and_save 重连机制测试")
    print("=" * 50)

    await test_list_tools_normal()
    await test_list_tools_reconnect_on_closed()
    await test_list_tools_reconnect_still_fails()
    await test_list_tools_no_session()

    print("\n" + "=" * 50)
    print("🎉 所有测试通过！")
    print("=" * 50)


if __name__ == "__main__":
    asyncio.run(main())
