"""工具清单：内置工具 + 已连接的 MCP 工具。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from loguru import logger

from ..deps import current_user_key
from ..schemas.advanced import ToolDTO
from ..schemas.common import ListResponse, OkResponse
from ..services.tool_service import get_tool_service

router = APIRouter(prefix="/api/tools", tags=["tools"])


def _builtin_tools() -> list[ToolDTO]:
    out: list[ToolDTO] = []
    try:
        from flagent.core.tools.kb_tool import (
            KBManager,
            UniversalSearchTool,
        )

        classes = [KBManager, UniversalSearchTool]
    except Exception as e:
        logger.warning("加载内置工具失败：{}", e)
        classes = []
    try:
        from flagent.core.tools.get_weather import WeatherTool

        classes.append(WeatherTool)
    except Exception:
        pass
    try:
        from flagent.core.tools.shell import ShellTool

        classes.append(ShellTool)
    except Exception:
        pass
    try:
        from flagent.core.tools.file_tools import (
            ReadFileTool,
            WriteFileTool,
            EditFileTool,
            GlobFileTool,
            GrepFileTool,
        )

        classes.extend([ReadFileTool, WriteFileTool, EditFileTool, GlobFileTool, GrepFileTool])
    except Exception:
        pass
    try:
        from flagent.core.tools.corpus_tool import CorpusListTool, CorpusSearchTool

        classes.extend([CorpusListTool, CorpusSearchTool])
    except Exception:
        pass
    try:
        from flagent.core.tools.memory_tool import MemoryTool

        classes.append(MemoryTool)
    except Exception:
        pass
    for cls in classes:
        try:
            t = cls()
            out.append(
                ToolDTO(
                    name=t.name,
                    toolset=t.toolset,
                    description=t.description,
                    parameters=t.parameters,
                    source="builtin",
                )
            )
        except Exception as e:
            logger.debug("实例化工具 {} 失败：{}", cls, e)
    return out


@router.get("", response_model=ListResponse[ToolDTO])
async def list_tools(_: str = Depends(current_user_key)) -> ListResponse[ToolDTO]:
    items = _builtin_tools()
    # 已连接的 MCP 工具
    try:
        from ..services.mcp_service import get_mcp_service

        svc = get_mcp_service()
        reg = svc.tool_registry()
        for name in reg.tool_names:
            entry = reg.get(name)
            items.append(
                ToolDTO(
                    name=name,
                    toolset="MCP",
                    description=getattr(entry, "description", "") or "",
                    parameters=getattr(entry, "input_schema", {}) or {},
                    source="mcp",
                )
            )
    except Exception:
        pass

    # 标注真实启用状态（全局）
    disabled = get_tool_service().disabled_names()
    for t in items:
        t.enabled = t.name not in disabled
    return ListResponse[ToolDTO](items=items, total=len(items))


@router.post("/{name}/toggle", response_model=OkResponse)
async def toggle_tool(
    name: str, enabled: bool = True, _: str = Depends(current_user_key)
) -> OkResponse:
    """全局启用/禁用某个工具。禁用后，后续对话装配工具时会跳过它。"""
    get_tool_service().set_enabled(name, enabled)
    return OkResponse(ok=True, message=("已启用" if enabled else "已禁用") + f" {name}")
