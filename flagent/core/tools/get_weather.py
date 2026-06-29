from .base import Tool
from typing import Dict, Any, List
from .tool_registry import registry

class WeatherTool(Tool):
    @property
    def name(self) -> str:
        return "get_weather"

    @property
    def description(self) -> str:
        return "获取指定城市的天气信息"
    
    @property
    def toolset(self) -> str:
        return "For testing"

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "city": {"type": "string", "description": "要查询天气的城市名称"}
            },
            "required": ["city"]
        }

    async def execute(self, params: Dict[str, Any]) -> Dict[str, Any]:
        # 统一调用约定：handler 接收单个 input dict（与 MCP/KB/shell 工具一致）。
        city = params.get("city") if isinstance(params, dict) else params
        # 这里可以调用实际的天气 API 获取数据，示例中返回模拟数据
        return {
            "city": city,
            "temperature": "25°C",
            "condition": "晴朗"
        }
        




