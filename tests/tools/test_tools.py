"""
工具层测试（无需网络）：ToolRegistry 注册/查询/调用/反注册 + schema 生成。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from flagent.core.tools import ToolRegistry, WeatherTool


async def test_register_and_query():
    reg = ToolRegistry()
    reg.register(WeatherTool())
    assert reg.has("get_weather")
    assert "get_weather" in reg.tool_names
    assert reg.get("get_weather") is not None
    assert reg.get("不存在") is None


async def test_openai_schema():
    reg = ToolRegistry()
    reg.register(WeatherTool())
    schema = reg.get_openai_style_schema()
    assert isinstance(schema, list) and len(schema) == 1
    fn = schema[0]["function"]
    assert fn["name"] == "get_weather"
    assert "city" in fn["parameters"]["properties"]


async def test_execute():
    reg = ToolRegistry()
    reg.register(WeatherTool())
    result = await reg.execute("get_weather", {"city": "北京"})
    assert isinstance(result, dict)
    assert "temperature" in result and "condition" in result


async def test_execute_unknown_tool():
    reg = ToolRegistry()
    result = await reg.execute("没有这个工具", {})
    # 未知工具返回 json 错误串，不抛异常
    assert "error" in str(result)


async def test_unregister():
    reg = ToolRegistry()
    reg.register(WeatherTool())
    assert reg.has("get_weather")
    reg.unregister("get_weather")
    assert not reg.has("get_weather")
    assert len(reg) == 0


async def test_duplicate_registration_rejected():
    reg = ToolRegistry()
    reg.register(WeatherTool())
    reg.register(WeatherTool())  # 同名（有 toolset）应被拒绝，不报错
    assert len(reg) == 1


TESTS = [
    test_register_and_query,
    test_openai_schema,
    test_execute,
    test_execute_unknown_tool,
    test_unregister,
    test_duplicate_registration_rejected,
]


if __name__ == "__main__":
    from tests._harness import main
    main(TESTS, "tools")
