"""MCP 服务：读写 .config/mcp_servers.json + 维护一个共享 MCPManager/ToolRegistry。

聊天工具调用直接复用这里已连接的 MCP 工具，避免每次请求重连。
"""

from __future__ import annotations

import json
from typing import List, Optional

from loguru import logger

from flagent.core.tools.mcp.manager import MCPManager
from flagent.core.tools.tool_registry import ToolRegistry

from ..config import MCP_SERVERS_FILE, ensure_dirs
from ..schemas.advanced import MCPServerDTO, MCPServerUpsert


def _load_raw() -> dict:
    ensure_dirs()
    if MCP_SERVERS_FILE.exists():
        try:
            return json.loads(MCP_SERVERS_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {"mcpServers": {}}
    return {"mcpServers": {}}


def _save_raw(data: dict) -> None:
    ensure_dirs()
    MCP_SERVERS_FILE.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _cfg_to_dto(name: str, cfg: dict, status: str = "unknown", tools=None, error=None) -> MCPServerDTO:
    transport = cfg.get("type") or ("stdio" if cfg.get("command") else "streamablehttp")
    return MCPServerDTO(
        name=name,
        transport=transport,
        command=cfg.get("command"),
        args=cfg.get("args", []) or [],
        url=cfg.get("url"),
        env=cfg.get("env", {}) or {},
        headers=cfg.get("headers", {}) or {},
        disabled=bool(cfg.get("disabled", False)),
        status="disabled" if cfg.get("disabled") else status,
        tools=tools or [],
        toolCount=len(tools or []),
        error=error,
    )


class MCPService:
    def __init__(self) -> None:
        self.registry = ToolRegistry()
        self.manager = MCPManager(self.registry)
        self._started = False
        # name -> (status, [tool names], error)
        self._status: dict[str, tuple[str, list[str], Optional[str]]] = {}

    def list_servers(self) -> List[MCPServerDTO]:
        raw = _load_raw().get("mcpServers", {})
        out: List[MCPServerDTO] = []
        for name, cfg in raw.items():
            status, tools, error = self._status.get(name, ("unknown", [], None))
            out.append(_cfg_to_dto(name, cfg, status=status, tools=tools, error=error))
        return out

    def upsert_server(self, data: MCPServerUpsert) -> MCPServerDTO:
        raw = _load_raw()
        servers = raw.setdefault("mcpServers", {})
        cfg: dict = {"disabled": data.disabled}
        if data.transport == "stdio" or data.command:
            cfg["command"] = data.command
            cfg["args"] = data.args
            if data.env:
                cfg["env"] = data.env
        else:
            cfg["type"] = data.transport
            cfg["url"] = data.url
            if data.headers:
                cfg["headers"] = data.headers
        servers[data.name] = cfg
        _save_raw(raw)
        return _cfg_to_dto(data.name, cfg)

    def delete_server(self, name: str) -> bool:
        raw = _load_raw()
        servers = raw.get("mcpServers", {})
        if name in servers:
            del servers[name]
            _save_raw(raw)
            self._status.pop(name, None)
            return True
        return False

    def set_disabled(self, name: str, disabled: bool) -> bool:
        raw = _load_raw()
        servers = raw.get("mcpServers", {})
        if name not in servers:
            return False
        servers[name]["disabled"] = disabled
        _save_raw(raw)
        return True

    async def ensure_started(self) -> None:
        """惰性启动所有未禁用的 MCP server（容错：单个失败不影响其它）。"""
        if self._started:
            return
        self._started = True
        try:
            await self.manager.init_mcp_server()
        except Exception as e:
            logger.warning("MCP 初始化部分失败：{}", e)
        await self._refresh_status()

    async def _refresh_status(self) -> None:
        try:
            active = {c.name for c in self.manager.active_clients}
        except Exception:
            active = set()
        raw = _load_raw().get("mcpServers", {})
        for name, cfg in raw.items():
            if cfg.get("disabled"):
                self._status[name] = ("disabled", [], None)
            elif name in active:
                tools = [t for t in self.registry.tool_names if t.startswith(f"{name}:")]
                self._status[name] = ("active", tools, None)
            else:
                self._status[name] = ("failed", [], "未能连接")

    def tool_registry(self) -> ToolRegistry:
        return self.registry


_mcp_service: MCPService | None = None


def get_mcp_service() -> MCPService:
    global _mcp_service
    if _mcp_service is None:
        _mcp_service = MCPService()
    return _mcp_service
