"""插件管理（前向兼容 stub）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ..deps import current_user_key
from ..schemas.advanced import PluginDTO
from ..schemas.common import ListResponse
from ..services.plugin_service import get_plugin_service

router = APIRouter(prefix="/api/plugins", tags=["plugins"])


@router.get("", response_model=ListResponse[PluginDTO])
async def list_plugins(_: str = Depends(current_user_key)) -> ListResponse[PluginDTO]:
    items = get_plugin_service().list()
    return ListResponse[PluginDTO](items=items, total=len(items))


@router.post("/{plugin_id}/toggle", response_model=PluginDTO)
async def toggle_plugin(
    plugin_id: str, enabled: bool, _: str = Depends(current_user_key)
) -> PluginDTO:
    p = get_plugin_service().set_enabled(plugin_id, enabled)
    if not p:
        raise HTTPException(status_code=404, detail="插件不存在")
    return p
