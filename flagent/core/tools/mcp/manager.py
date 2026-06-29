# mcp/manager.py
import asyncio
import json
import os
from typing import Dict, Optional, List, Any
from pathlib import Path
from loguru import logger
from asyncio import Event
from dataclasses import dataclass


from flagent.core.tools import ToolRegistry
from .session import MCPClient
from .mcp_meta import load_mcp_meta
from .session import StdioMCPClient, HttpMCPClient


@dataclass
class _MCPServerRuntime:
    name: str
    client: MCPClient
    shutdown_event: asyncio.Event
    lifecycle_task: asyncio.Task[None]

class MCPManager:
    def __init__(self, 
                 registry: ToolRegistry
                 ):
        self.registry = registry
        
        self._all_clients: set[MCPClient] =  set() 
        self._active_clients: set[MCPClient] = set()
        self._failed_clients: set[MCPClient] = set()
        
        # 运行锁
        self._runtime_lock = asyncio.Lock()
        ## 正在运行的mcp的名称
        self._mcp_starting : set[str] = set()
        ## 运行的mcp server字典
        self._mcp_server_runtime: dict[str, _MCPServerRuntime] = {}
        
    @property
    def active_clients(self) -> List[MCPClient]:
        return list(self._active_clients)
        
    @property
    def all_clients(self) -> List[MCPClient]:
        return list(self._all_clients)
    
    def get_client_by_name(self, name: str) -> Optional[MCPClient]:
        for client in self._active_clients:
            if client.name == name:
                return client
        return None
    
    async def __aenter__(self):
        await self.init_mcp_server()
        return self
    
    async def __aexit__(self, exc_type, exc, tb):
        await self.cleanup_all_mcp_servers()
        return None


        
    async def init_mcp_server(self):
        # Load MCP server configurations
        mcp_meta = load_mcp_meta()
        
        for server_name, server_config in mcp_meta.get("mcpServers", {}).items():
            if not server_config.get("disabled", False):
                ## 按照每一个meta的参数创建StdioMCPClient或者HttpMCPClient的实例并且放入self._all_clients中
                if "command" in server_config:
                    client = StdioMCPClient(name=server_name, params=server_config)
                elif "url" in server_config:
                    client = HttpMCPClient(name=server_name, params=server_config)
                else:
                    logger.error(f"MCP server config for {server_name} is missing both 'command' and 'url'. Skipping.")
                    continue
                self._all_clients.add(client)
                    

        for client in self._all_clients:
            logger.debug(f"Attempting to start MCP server: {client.name}")
            await self._start_mcp_server(client)
            
    async def _start_mcp_server(self, client: MCPClient):
        
        ## 避免重复启动同一个mcp server
        async with self._runtime_lock:
            if client in self._active_clients:
                logger.warning(f"MCP server {client.name} is already active.")
                return
            
            if client in self._failed_clients:
                logger.warning(f"MCP server {client.name} has previously failed. Skipping.")
                return
            
            if client.name in self._mcp_starting:
                logger.warning(f"MCP server {client.name} is already starting. Skipping.")
                return
            
            self._mcp_starting.add(client.name)
        
        ## 连接并启动MCP服务器
        try:
            await client.connect_to_server() 
            available_tools = await client.list_tools_and_save()
        
            logger.info(f"MCP server {client.name} is available with tools: {available_tools}")
            
            async with self._runtime_lock:
                self._active_clients.add(client)
                logger.info(f"MCP server {client.name} started successfully.")
        except Exception as e:
            async with self._runtime_lock:
                self._failed_clients.add(client)
                await self._cleanup_mcp_server(client) 
                logger.error(f"Failed to start MCP server {client.name}: {e}")
        finally:
            async with self._runtime_lock:
                self._mcp_starting.discard(client)
                
    async def cleanup_all_mcp_servers(self):
        async with self._runtime_lock:
            clients_to_cleanup = list(self._active_clients)
        
        for client in clients_to_cleanup:
            await self._cleanup_mcp_server(client)
            
    async def _cleanup_mcp_server(self, client: MCPClient):
        # async with self._runtime_lock:
        #     if client not in self._active_clients:
        #         logger.warning(f"MCP server {client.name} is not active. Skipping cleanup.")
        #         return
            
        #     self._active_clients.discard(client)
        
        try:
            await client.cleanup()
            logger.info(f"MCP server {client.name} cleaned up successfully.")
        except Exception as e:
            logger.error(f"Failed to clean up MCP server {client.name}: {e}")
            