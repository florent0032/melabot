"""供应商与模型配置 + 健康检查。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ..deps import current_user_key
from ..schemas.common import ListResponse, OkResponse
from ..schemas.provider import (
    ModelConfig,
    ModelRef,
    ModelUpsert,
    ProviderConfig,
    ProviderHealth,
    ProviderUpsert,
)
from ..services.provider_registry import get_registry

router = APIRouter(prefix="/api/providers", tags=["providers"])


@router.get("", response_model=ListResponse[ProviderConfig])
async def list_providers(_: str = Depends(current_user_key)) -> ListResponse[ProviderConfig]:
    items = get_registry().list_providers()
    return ListResponse[ProviderConfig](items=items, total=len(items))


@router.get("/models", response_model=ListResponse[ModelRef])
async def list_model_refs(
    only_enabled: bool = True, _: str = Depends(current_user_key)
) -> ListResponse[ModelRef]:
    items = get_registry().list_model_refs(only_enabled=only_enabled)
    return ListResponse[ModelRef](items=items, total=len(items))


@router.get("/{provider_id}", response_model=ProviderConfig)
async def get_provider(provider_id: str, _: str = Depends(current_user_key)) -> ProviderConfig:
    p = get_registry().get(provider_id)
    if not p:
        raise HTTPException(status_code=404, detail="供应商不存在")
    return p


@router.put("/{provider_id}", response_model=ProviderConfig)
async def upsert_provider(
    provider_id: str, data: ProviderUpsert, _: str = Depends(current_user_key)
) -> ProviderConfig:
    data.id = provider_id
    try:
        return get_registry().upsert_provider(data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/{provider_id}", response_model=OkResponse)
async def delete_provider(provider_id: str, _: str = Depends(current_user_key)) -> OkResponse:
    ok = get_registry().delete_provider(provider_id)
    return OkResponse(ok=ok, message="已删除" if ok else "不存在")


# 注意：模型 id 从请求体 / 查询参数获取，而非 URL 路径段。
# 因为模型名常含斜杠（如 "anthropic/claude-3"），放进路径会被 encodeURIComponent
# 编码成 %2F，导致 ASGI 路由匹配失败（404）。
@router.put("/{provider_id}/models", response_model=ModelConfig)
async def upsert_model(
    provider_id: str,
    data: ModelUpsert,
    _: str = Depends(current_user_key),
) -> ModelConfig:
    if not data.id:
        raise HTTPException(status_code=400, detail="缺少模型 id")
    try:
        return get_registry().upsert_model(provider_id, data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/{provider_id}/models", response_model=OkResponse)
async def delete_model(
    provider_id: str, model_id: str, _: str = Depends(current_user_key)
) -> OkResponse:
    ok = get_registry().delete_model(provider_id, model_id)
    return OkResponse(ok=ok, message="已删除" if ok else "不存在")


@router.post("/{provider_id}/health", response_model=ProviderHealth)
async def health_check(
    provider_id: str, model: str | None = None, _: str = Depends(current_user_key)
) -> ProviderHealth:
    try:
        return await get_registry().health_check(provider_id, model=model)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
