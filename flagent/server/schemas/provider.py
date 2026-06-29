"""供应商与模型配置 schema（可编辑配置层 .config/providers.json）。"""

from __future__ import annotations

from typing import Any, List, Optional

from pydantic import BaseModel, Field


class ModelPricing(BaseModel):
    """每百万 token 价格（前向兼容计费）。"""

    input: float = 0.0
    output: float = 0.0
    currency: str = "CNY"
    unit: str = "1M_tokens"


class ModelConfig(BaseModel):
    id: str
    name: str = ""
    enabled: bool = True
    contextWindow: Optional[int] = None
    maxOutputTokens: Optional[int] = None
    # 能力（多模态预留）：text/tools/vision/audio/reasoning ...
    capabilities: List[str] = Field(default_factory=lambda: ["text", "tools"])
    pricing: ModelPricing = Field(default_factory=ModelPricing)
    tags: List[str] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)


class ProviderConfig(BaseModel):
    id: str
    name: str = ""
    type: str = "openai_compatible"  # 预留：anthropic/gemini_native/...
    enabled: bool = True
    baseUrl: Optional[str] = None
    # apiKey 优先级：inline apiKey > 环境变量 apiKeyEnv
    apiKey: Optional[str] = None
    apiKeyEnv: Optional[str] = None
    baseUrlEnv: Optional[str] = None
    icon: Optional[str] = None
    description: str = ""
    models: List[ModelConfig] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)

    def public(self) -> "ProviderConfig":
        """脱敏副本：apiKey 只回显是否已配置。"""
        clone = self.model_copy(deep=True)
        clone.apiKey = "***" if self.resolved_api_key() else None
        return clone

    def resolved_api_key(self) -> str:
        import os

        if self.apiKey:
            return self.apiKey
        if self.apiKeyEnv:
            return os.getenv(self.apiKeyEnv, "")
        return ""

    def resolved_base_url(self) -> str:
        import os

        if self.baseUrl:
            return self.baseUrl
        if self.baseUrlEnv:
            return os.getenv(self.baseUrlEnv, "")
        return ""


class ProviderUpsert(BaseModel):
    """新增/更新供应商（不含 models，模型单独管理）。"""

    id: Optional[str] = None
    name: Optional[str] = None
    type: Optional[str] = None
    enabled: Optional[bool] = None
    baseUrl: Optional[str] = None
    apiKey: Optional[str] = None
    apiKeyEnv: Optional[str] = None
    baseUrlEnv: Optional[str] = None
    icon: Optional[str] = None
    description: Optional[str] = None


class ModelUpsert(BaseModel):
    id: Optional[str] = None
    name: Optional[str] = None
    enabled: Optional[bool] = None
    contextWindow: Optional[int] = None
    maxOutputTokens: Optional[int] = None
    capabilities: Optional[List[str]] = None
    pricing: Optional[ModelPricing] = None
    tags: Optional[List[str]] = None


class ModelHealth(BaseModel):
    model: str
    success: bool
    latencyMs: float = 0.0
    error: Optional[str] = None


class ProviderHealth(BaseModel):
    providerId: str
    checkedAt: str
    results: List[ModelHealth] = Field(default_factory=list)
    healthy: int = 0
    total: int = 0


class ModelRef(BaseModel):
    """扁平的「供应商:模型」引用，给选择器用。"""

    providerId: str
    providerName: str
    modelId: str
    modelName: str
    capabilities: List[str] = Field(default_factory=list)
    enabled: bool = True
