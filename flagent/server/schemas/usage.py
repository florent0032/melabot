"""用量查询 schema（精确到每个供应商每个模型）。"""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class UsageEvent(BaseModel):
    id: int
    ts: str
    userKey: str
    sessionId: Optional[str] = None
    provider: str
    model: str
    agentName: str = ""
    inputTokens: int = 0
    outputTokens: int = 0
    totalTokens: int = 0
    latencyMs: float = 0.0
    source: str = "chat"


class UsageByModel(BaseModel):
    provider: str
    model: str
    calls: int = 0
    inputTokens: int = 0
    outputTokens: int = 0
    totalTokens: int = 0
    cost: float = 0.0


class UsageByProvider(BaseModel):
    provider: str
    calls: int = 0
    inputTokens: int = 0
    outputTokens: int = 0
    totalTokens: int = 0
    cost: float = 0.0
    models: List[UsageByModel] = Field(default_factory=list)


class UsageSeriesPoint(BaseModel):
    date: str  # YYYY-MM-DD
    provider: Optional[str] = None
    model: Optional[str] = None
    inputTokens: int = 0
    outputTokens: int = 0
    totalTokens: int = 0
    calls: int = 0


class UsageSummary(BaseModel):
    rangeStart: str
    rangeEnd: str
    totalCalls: int = 0
    totalInputTokens: int = 0
    totalOutputTokens: int = 0
    totalTokens: int = 0
    totalCost: float = 0.0
    byProvider: List[UsageByProvider] = Field(default_factory=list)
    series: List[UsageSeriesPoint] = Field(default_factory=list)
