"""MCP 服务器管理：列出 / 增删改 / 启停 / 测试连接。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ..deps import current_user_key
from ..schemas.advanced import MCPServerDTO, MCPServerUpsert
from ..schemas.common import ListResponse, OkResponse
from ..services.mcp_service import get_mcp_service

router = APIRouter(prefix="/api/mcp", tags=["mcp"])


@router.get("/servers", response_model=ListResponse[MCPServerDTO])
async def list_servers(_: str = Depends(current_user_key)) -> ListResponse[MCPServerDTO]:
    items = get_mcp_service().list_servers()
    return ListResponse[MCPServerDTO](items=items, total=len(items))


@router.put("/servers/{name}", response_model=MCPServerDTO)
async def upsert_server(
    name: str, data: MCPServerUpsert, _: str = Depends(current_user_key)
) -> MCPServerDTO:
    data.name = name
    return get_mcp_service().upsert_server(data)


@router.delete("/servers/{name}", response_model=OkResponse)
async def delete_server(name: str, _: str = Depends(current_user_key)) -> OkResponse:
    ok = get_mcp_service().delete_server(name)
    return OkResponse(ok=ok, message="已删除" if ok else "不存在")


@router.post("/servers/{name}/toggle", response_model=OkResponse)
async def toggle_server(
    name: str, disabled: bool, _: str = Depends(current_user_key)
) -> OkResponse:
    ok = get_mcp_service().set_disabled(name, disabled)
    if not ok:
        raise HTTPException(status_code=404, detail="不存在")
    return OkResponse(ok=True)


@router.post("/connect", response_model=ListResponse[MCPServerDTO])
async def connect_all(_: str = Depends(current_user_key)) -> ListResponse[MCPServerDTO]:
    """触发（惰性）连接所有未禁用的 MCP server，并返回最新状态。"""
    svc = get_mcp_service()
    await svc.ensure_started()
    await svc._refresh_status()  # noqa: SLF001
    items = svc.list_servers()
    return ListResponse[MCPServerDTO](items=items, total=len(items))
