# mcp/session.py
import asyncio
import os
import sys
import anyio
import logging
from typing import Optional, Literal, TypedDict, NotRequired, Union, Any
from loguru import logger
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamablehttp_client
from mcp.types import LoggingMessageNotificationParams, CallToolResult
from mcp import ClientSession, ListToolsResult, Tool
from contextlib import AsyncExitStack
from datetime import timedelta
from loguru import logger
from abc import ABC, abstractmethod
from .util import *

from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

"""mcp规范

## stdio规范
{
  "name": "local-python-mcp",
  "transport": {
    "type": "stdio",
    "command": ["python", "-m", "my_mcp_server"],
    "cwd": "./servers/python-server",
    "env": {
      "PYTHONUNBUFFERED": "1"
    }
  },
  "auto_start": true,
  "enabled_tools": ["tool_a", "tool_b"]
}


"""

class MCPServerStreamableHttpParams(TypedDict):
    """Mirrors the params in`mcp.client.streamable_http.streamablehttp_client`."""

    url: str
    """The URL of the server."""

    headers: NotRequired[dict[str, str]]
    """The headers to send to the server."""

    timeout: NotRequired[timedelta | float]
    """The timeout for the HTTP request. Defaults to 5 seconds."""

    sse_read_timeout: NotRequired[timedelta | float]
    """The timeout for the SSE connection, in seconds. Defaults to 5 minutes."""

    terminate_on_close: NotRequired[bool]
    """Terminate on close"""

    ignore_initialized_notification_failure: NotRequired[bool]
    """Whether to ignore failures when sending the best-effort
    ``notifications/initialized`` POST.

    Defaults to ``False``. When set to ``True``, initialized-notification failures are
    logged and ignored so subsequent requests on the same transport can continue.
    """
    
class MCPServerStdioParams(TypedDict):
    """Mirrors `mcp.client.stdio.StdioServerParameters`, but lets you pass params without another
    import.
    """

    command: str
    """The executable to run to start the server. For example, `python` or `node`."""

    args: NotRequired[list[str]]
    """Command line args to pass to the `command` executable. For example, `['foo.py']` or
    `['server.js', '--port', '8080']`."""

    env: NotRequired[dict[str, str]]
    """The environment variables to set for the server. ."""

    cwd: NotRequired[str | Path]
    """The working directory to use when spawning the process."""

    encoding: NotRequired[str]
    """The text encoding used when sending/receiving messages to the server. Defaults to `utf-8`."""

    encoding_error_handler: NotRequired[Literal["strict", "ignore", "replace"]]
    """The text encoding error handler. Defaults to `strict`.

    See https://docs.python.org/3/library/codecs.html#codec-base-classes for
    explanations of possible values.
    """

class MCPClient(ABC):
    def __init__(
        self, 
        name: Optional[str] = None, 
        params: Optional[Union[MCPServerStreamableHttpParams, MCPServerStdioParams]] = None
    ):
        self.name = name  # Client instance name
        self.params = params
        self._server_name = ""   # Remote server name
        self.session: Optional[ClientSession] = None
        self.exit_stack = AsyncExitStack()
        self.active: bool = False
        self.server_errlogs: list[str] = []
        self.tools: list[Tool] = []
        self._old_exit_stacks: list[AsyncExitStack] = []
        self.running_event = asyncio.Event()
        self.active_event = asyncio.Event()
        
        self._reconnect_lock = asyncio.Lock()
        self._reconnecting: bool = False
        self._cleanup_lock = asyncio.Lock()
        self.params: Any

    @abstractmethod
    async def _create_transport_session(self, cfg: dict) -> ClientSession:
        """Subclasses implement this to create the specific transport (SSE or Stdio)"""
        pass

    def _logging_callback(self, msg: str | LoggingMessageNotificationParams) -> None:
        if isinstance(msg, LoggingMessageNotificationParams):
            if msg.level in ("warning", "error", "critical", "alert", "emergency"):
                log_msg = f"[{msg.level.upper()}] {str(msg.data)}"
                self.server_errlogs.append(log_msg)
                
    async def __aenter__(self):
        await self.connect_to_server(self.name or "")
        return self
    
    async def __aexit__(self, exc_type, exc, tb):
        await self.cleanup()
        return None

    async def connect_to_server(self, name: str = ""): 
        if self.active: # 增加状态检查，防止重复初始化导致 exit_stack 混乱
            return      
        if not self.params:
            raise Exception("No configuration found for MCP client")
        self._server_name = name
        
        # Create transport and session via subclass implementation
        self.session = await self._create_transport_session(self.params)
        
        # Initialize MCP protocol
        await self.session.initialize()
        self.active = True
        self.running_event.clear()
        self.active_event.set()
        logger.info(f"Connected to MCP server: {name}")

    async def list_tools_and_save(self) -> ListToolsResult:
        if not self.session:
            raise Exception("MCP client is not initialized")

        @retry(
            retry=retry_if_exception_type(anyio.ClosedResourceError),
            stop=stop_after_attempt(2),
            wait=wait_exponential(multiplier=1, min=1, max=3),
            before_sleep=before_sleep_log(logger, logging.WARNING),
            reraise=True,
        )
        async def _list_tools_with_retry():
            try:
                response = await self.session.list_tools()
                self.tools = response.tools
                return response
            except anyio.ClosedResourceError:
                logger.warning(f"Connection closed while listing tools, triggering reconnect...")
                await self._reconnect()
                raise

        return await _list_tools_with_retry()

    async def _reconnect(self) -> None:
        async with self._reconnect_lock:
            if self._reconnecting:
                return

            if not self.params:
                raise Exception("Cannot reconnect: missing configuration")

            self._reconnecting = True
            try:
                logger.info(f"Attempting to reconnect to {self._server_name}...")
                
                # Push current stack to cleanup list
                self._old_exit_stacks.append(self.exit_stack)
                self.session = None
                self.exit_stack = AsyncExitStack()

                await self.connect_to_server(self._server_name)
                await self.list_tools_and_save()
                
                self.active = True
                self.active_event.set()
                
            except Exception as e:
                logger.error(f"Reconnection failed: {e}")
                raise
            finally:
                self._reconnecting = False

    async def call_tool_with_reconnect(
        self,
        tool_name: str,
        arguments: dict,
        read_timeout_seconds: Optional[Union[timedelta, float]] = None,
    ) -> CallToolResult:
        @retry(
            retry=retry_if_exception_type(anyio.ClosedResourceError),
            stop=stop_after_attempt(2),
            wait=wait_exponential(multiplier=1, min=1, max=3),
            before_sleep=before_sleep_log(logger, logging.WARNING),
            reraise=True,
        )
        async def _call_with_retry():
            if not self.session:
                await self._reconnect()
                if not self.session:
                    raise ValueError("Session unavailable after reconnect attempt.")

            try:
                return await self.session.call_tool(
                    name=tool_name,
                    arguments=arguments,
                    read_timeout_seconds=read_timeout_seconds,
                )
            except anyio.ClosedResourceError:
                logger.warning(f"Connection closed for {tool_name}, triggering reconnect...")
                await self._reconnect()
                raise

        return await _call_with_retry()

    async def cleanup(self) -> None:
        await self.exit_stack.aclose()
        for old_stack in self._old_exit_stacks:
            await old_stack.aclose()
        self._old_exit_stacks.clear()
        self.active = False
        self.running_event.set()
        self.active_event.clear()


class HttpMCPClient(MCPClient):
    """Client for HTTP + SSE transport."""
    
    def __init__(self, name: Optional[str] = None, params: Optional[MCPServerStreamableHttpParams] = None):
        super().__init__(name, params=params)
        # self.params = params

    async def _create_transport_session(self, cfg: dict) -> ClientSession:
        self.params = MCPServerStreamableHttpParams(**cfg)

        transport = str(self.params.get("type", "")).lower()
        use_streamable = transport in ("streamablehttp", "streamable_http", "http", "streamable-http")

        # 1. Setup transport: Streamable HTTP 或 SSE
        if use_streamable:
            self._stream_context = streamablehttp_client(
                url=self.params["url"],
                headers=self.params.get("headers"),
                timeout=timedelta(seconds=float(self.params.get("timeout", 30.0))),
                sse_read_timeout=timedelta(seconds=float(self.params.get("sse_read_timeout", 300.0))),
            )
        else:
            self._stream_context = sse_client(
                url=self.params["url"],
                headers=self.params.get("headers"),
                timeout=float(self.params.get("timeout", 5.0)),
                sse_read_timeout=float(self.params.get("sse_read_timeout", 300.0))
            )

        ctx = await self.exit_stack.enter_async_context(self._stream_context)
        # streamablehttp_client 返回 (read, write, get_session_id)；sse_client 返回 (read, write)
        read_stream, write_stream = ctx[0], ctx[1]

        # 2. Create Session
        read_timeout = cfg.get("session_read_timeout", 60.0)

        return await self.exit_stack.enter_async_context(
            ClientSession(
                read_stream,
                write_stream,
                read_timeout_seconds=timedelta(seconds=read_timeout),
                logging_callback=self._logging_callback
            )
        )

_WIN_CMD_EXTS = {".cmd", ".bat", ".exe"}
_NODE_LAUNCHERS = {"npx", "npm", "node", "pnpm", "yarn", "bun"}


def normalize_command(command: str) -> str:
    """
    跨平台规整 MCP 启动命令。

    配置里常写成 Windows 形式（如 "npx.cmd"），但在 Linux/macOS 上没有这个可执行文件。
    - 非 Windows：去掉 .cmd/.bat/.exe 后缀（npx.cmd -> npx）。
    - Windows：node 系命令（npx/npm/...）若没带后缀，补成 .cmd（npm 在 Windows 是 .cmd 包装）。
    这样同一份 mcp_servers.json 在三端都能用。
    """
    if not command:
        return command

    base, ext = os.path.splitext(command)
    is_win = sys.platform == "win32"

    if is_win:
        if ext.lower() not in _WIN_CMD_EXTS and base.lower() in _NODE_LAUNCHERS:
            return command + ".cmd"
        return command

    # 非 Windows
    if ext.lower() in _WIN_CMD_EXTS:
        return base
    return command


class StdioMCPClient(MCPClient):
    """Client for local process stdio transport."""

    def __init__(self, name: Optional[str] = None, params: Optional[MCPServerStdioParams] = None):
        super().__init__(name, params=params)
        # self.params: Optional[MCPServerStdioParams] = None

    async def _create_transport_session(self, cfg: dict) -> ClientSession:
        # Filter keys to match StdioServerParameters
        self.params = MCPServerStdioParams(**cfg)
        server_params = StdioServerParameters(
            command=normalize_command(self.params["command"]),
            args=self.params.get("args", []),
            env=self.params.get("env"),
            cwd=self.params.get("cwd")
        )

        # 1. Setup Stdio Transport
        stdio_transport = await self.exit_stack.enter_async_context(
            stdio_client(server_params)
        )
        
        # 2. Create Session
        return await self.exit_stack.enter_async_context(
            ClientSession(
                *stdio_transport, 
                logging_callback=self._logging_callback
            )
        )
    