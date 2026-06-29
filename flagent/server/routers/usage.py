"""用量查询：明细 + 按供应商×模型聚合 + 日序列。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from ..deps import current_user_key
from ..schemas.common import ListResponse
from ..schemas.usage import UsageEvent, UsageSummary
from ..services.provider_registry import get_registry
from ..services.usage_service import get_usage_service

router = APIRouter(prefix="/api/usage", tags=["usage"])


@router.get("/summary", response_model=UsageSummary)
async def usage_summary(days: int = 30, user_key: str = Depends(current_user_key)) -> UsageSummary:
    registry = get_registry()
    return get_usage_service().summary(
        user_key, days=days, pricing_lookup=registry.pricing_for
    )


@router.get("/events", response_model=ListResponse[UsageEvent])
async def usage_events(
    limit: int = 100, offset: int = 0, user_key: str = Depends(current_user_key)
) -> ListResponse[UsageEvent]:
    events, total = get_usage_service().list_events(user_key, limit=limit, offset=offset)
    return ListResponse[UsageEvent](items=events, total=total, pageSize=limit)
