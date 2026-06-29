from __future__ import annotations
import asyncio
import functools
from dataclasses import dataclass
from typing import Any, Callable, Awaitable, Dict, List, Union
from loguru import logger
from mcp.types import TextContent, ImageContent , AudioContent , ToolUseContent , ToolResultContent

# 假设这些是你的基础类定义
from flagent.core.utils.logger import trace_error
from .session import StdioMCPClient, HttpMCPClient 
from ..base import Tool  # 假设你的基类

@dataclass
class MCPToolSpec:
    name: str          # 全局唯一名 (例如: "weather_server:get_weather")
    original_name: str # Server 内部原始名 (例如: "get_weather")
    description: str
    inputSchema: dict
    server_name: str   # 所属 Server 的标识

class MCPTool(Tool):
    def __init__(self, 
                 spec: MCPToolSpec, 
                 server_instance: Union[StdioMCPClient, HttpMCPClient]):
        self._spec = spec
        # 核心：持有 server 实例，确保调用时连接可用
        self._server = server_instance

    @property
    def name(self):
        return self._spec.name

    @property
    def description(self):
        return self._spec.description

    @property
    def parameters(self):
        return self._spec.inputSchema

    @property
    def toolset(self):
        return f"mcp:{self._spec.server_name}"

    async def execute(self, params) -> Dict[str, Any]:
        """执行工具调用，直接委托给持有的 server 实例"""
        logger.debug(f"Invoking MCP tool: {self._spec.name} with args: {params}")
        try:
            # 调用时使用原始名称 (original_name)
            results = await self._server.call_tool_with_reconnect(
                self._spec.original_name, 
                params
            )
            
            formatted_results = []
            
            for content in results.content:
                if isinstance(content, TextContent):
                    formatted_results.append(
                        {
                        "content":content.text,
                         "meta":content.meta
                         }
                    )
                else:
                    continue
                    
            
            logger.info("工具调用的结果是{}".format(results.content))
                
            return {"state":"success", "info": formatted_results}
        except Exception as e:
            error_info = f"Error executing MCP tool {self._spec.name}: {e}"
            logger.error(error_info)
            return {"state":"error", "info":error_info}

async def convert_mcp_tools(servers: Dict[str, Union[StdioMCPClient, HttpMCPClient]]) -> List[MCPTool]:
    """
    将 Agent 内部已有的 mcp_servers 实例列表转化为可用的 MCPTool 列表。
    
    Args:
        servers: Dict[server_name, client_instance] 
                 要求传入的 client 应该是已经初始化好配置但尚未 cleanup 的实例。
    """
    available_mcp_tools: List[MCPTool] = []
    
    for server_name, client in servers.items():
        try:
            # 1. 确保连接已建立 (如果 client 内部有状态检查，这里会很快)
            # 注意：此处不调用 cleanup()
            if not client.session or not client.active:
                logger.warning(f"未连接{server_name},已跳过...")
                continue
            # 2. 获取该 Server 的所有工具定义
            # 假设 list_tools() 返回的对象有个属性叫 tools，每个 tool 有 name, description, inputSchema
            mcp_result = await client.list_tools_and_save() 
            
            if not mcp_result or not hasattr(mcp_result, 'tools'):
                logger.warning(f"No tools found for MCP server: {server_name}")
                continue

            for tool_info in mcp_result.tools:
                # 3. 构造全局唯一名称，防止多个 server 都有 "search" 工具时发生冲突
                unique_tool_name = f"{server_name}:{tool_info.name}"
                
                spec = MCPToolSpec(
                    name=unique_tool_name,
                    original_name=tool_info.name,
                    description=tool_info.description,
                    inputSchema=tool_info.inputSchema,
                    server_name=server_name
                )
                
                # 4. 创建工具实例，注入对应的 client 引用
                mcp_tool = MCPTool(
                    spec=spec,
                    server_instance=client
                )
                
                available_mcp_tools.append(mcp_tool)
                logger.info(f"Registered MCP tool: {unique_tool_name}")

        except Exception as e:
            logger.error(f"Failed to fetch tools from MCP server '{server_name}': {str(e)}")
            trace_error(e)
            # 继续尝试下一个 server，不要因为一个 server 挂了就让整个 Agent 崩溃
            continue

    logger.info(f"Successfully converted {len(available_mcp_tools)} tools from {len(servers)} servers.")
    
    
    return available_mcp_tools