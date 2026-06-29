"""供应商注册表：可编辑配置层（.config/providers.json）+ 动态 adapter + 健康检查。

- 首次启动若无 providers.json，从 core 的 LLMFactory 适配器 + 环境变量自动生成默认配置。
- 前端可增删改供应商/模型、写入 apiKey/baseUrl；运行期用 DynamicOpenAIAdapter 动态构建，
  无需往 core 的 LLMFactory._ADAPTER_MAP 注册新项。
- 健康检查复用 core 的 OpenAICompatibleAdapter.test_all_connections。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import List, Optional

from loguru import logger

from flagent.core.llm.adapter import OpenAICompatibleAdapter
from flagent.core.llm.factory import LLMFactory

from ..config import PROVIDERS_FILE, ensure_dirs
from ..schemas.provider import (
    ModelConfig,
    ModelHealth,
    ModelRef,
    ModelUpsert,
    ProviderConfig,
    ProviderHealth,
    ProviderUpsert,
)

# 已知供应商的展示名 / 环境变量 / 图标（用于首次自动播种）。
_SEED_META: dict[str, tuple[str, str, str, str]] = {
    "zhipu": ("智谱 AI", "ZHIPU_API_KEY", "ZHIPU_BASE_URL", "🦋"),
    "tencent": ("腾讯混元", "TENCENT_CLOUD_LLM_API_KEY", "TENCENT_CLOUD_LLM_BASE_URL", "🐧"),
    "youdao": ("有道智云", "YOUDAO_LLM_API_KEY", "YOUDAO_LLM_BASE_URL", "📖"),
    "bailian": ("阿里百炼", "BAILIAN_LLM_API_KEY", "BAILIAN_LLM_BASE_URL", "☁️"),
    "modelscope": ("ModelScope", "MODELSCOPE_LLM_API_KEY", "MODELSCOPE_LLM_BASE_URL", "🤖"),
    "fangzhou": ("火山方舟", "FANGZHOU_LLM_API_KEY", "FANGZHOU_LLM_BASE_URL", "🌋"),
    "mango": ("芒果大模型", "MANGO_LLM_API_KEY", "MANGO_LLM_BASE_URL", "🥭"),
    "nvidia": ("NVIDIA NIM", "NVIDIA_LLM_API_KEY", "NVIDIA_LLM_BASE_URL", "🟩"),
    "cloudflare": ("Cloudflare", "CLOUDFLARE_API_KEY", "CLOUDFLARE_BASE_URL", "🟧"),
    "free": ("FreeModel", "FREEMODEL_API_KEY", "FREEMODEL_BASE_URL", "🎁"),
    "freellmapi": ("FreeLLMAPI", "FREE_LLM_API_KEY", "FREE_LLM_BASE_URL", "🆓"),
    "icompify": ("iCompify", "ICOMPFY_API_KEY", "ICOMPFY_BASE_URL", "✨"),
}


class DynamicOpenAIAdapter(OpenAICompatibleAdapter):
    """运行期按 ProviderConfig 动态构建的 OpenAI 兼容 adapter。"""

    def __init__(self, name: str, models: List[str], base_url: str, api_key: str) -> None:
        self.name = name
        self.models = models or ["default"]
        self.base_url = base_url
        self.api_key = api_key


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ProviderRegistry:
    def __init__(self) -> None:
        ensure_dirs()
        self._providers: dict[str, ProviderConfig] = {}
        self.load()

    # ---------- 持久化 ----------
    def load(self) -> None:
        if PROVIDERS_FILE.exists():
            try:
                raw = json.loads(PROVIDERS_FILE.read_text(encoding="utf-8"))
                self._providers = {
                    p["id"]: ProviderConfig(**p) for p in raw.get("providers", [])
                }
                return
            except Exception as e:  # 配置损坏不致命，重新播种
                logger.warning("providers.json 解析失败，重新播种：{}", e)
        self._providers = self._seed()
        self.save()

    def save(self) -> None:
        ensure_dirs()
        payload = {"providers": [p.model_dump() for p in self._providers.values()]}
        PROVIDERS_FILE.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def _seed(self) -> dict[str, ProviderConfig]:
        providers: dict[str, ProviderConfig] = {}
        for pid in LLMFactory._ADAPTER_MAP:  # noqa: SLF001 - 受信任内部读取
            name, api_env, url_env, icon = _SEED_META.get(
                pid, (pid.title(), f"{pid.upper()}_API_KEY", f"{pid.upper()}_BASE_URL", "🧩")
            )
            models: List[str] = []
            base_url = os.getenv(url_env, "")
            try:
                adapter = LLMFactory.create(pid)
                models = list(getattr(adapter, "models", []) or [])
                base_url = getattr(adapter, "base_url", "") or base_url
            except Exception as e:
                logger.debug("播种供应商 {} 时无法实例化 adapter：{}", pid, e)
            providers[pid] = ProviderConfig(
                id=pid,
                name=name,
                type="openai_compatible",
                enabled=bool(os.getenv(api_env)),
                baseUrl=base_url or None,
                apiKeyEnv=api_env,
                baseUrlEnv=url_env,
                icon=icon,
                models=[
                    ModelConfig(id=m, name=m, capabilities=["text", "tools"])
                    for m in models
                ],
            )
        return providers

    # ---------- 读取 ----------
    def list_providers(self, include_secrets: bool = False) -> List[ProviderConfig]:
        items = list(self._providers.values())
        return items if include_secrets else [p.public() for p in items]

    def get(self, provider_id: str, include_secrets: bool = False) -> Optional[ProviderConfig]:
        p = self._providers.get(provider_id)
        if p is None:
            return None
        return p if include_secrets else p.public()

    def _raw(self, provider_id: str) -> Optional[ProviderConfig]:
        return self._providers.get(provider_id)

    def list_model_refs(self, only_enabled: bool = True) -> List[ModelRef]:
        refs: List[ModelRef] = []
        for p in self._providers.values():
            if only_enabled and not p.enabled:
                continue
            for m in p.models:
                if only_enabled and not m.enabled:
                    continue
                refs.append(
                    ModelRef(
                        providerId=p.id,
                        providerName=p.name,
                        modelId=m.id,
                        modelName=m.name or m.id,
                        capabilities=m.capabilities,
                        enabled=m.enabled,
                    )
                )
        return refs

    # ---------- 写入 ----------
    def upsert_provider(self, data: ProviderUpsert) -> ProviderConfig:
        pid = data.id
        if not pid:
            raise ValueError("缺少供应商 id")
        existing = self._providers.get(pid)
        if existing is None:
            existing = ProviderConfig(id=pid, name=data.name or pid)
        patch = data.model_dump(exclude_unset=True, exclude_none=True)
        patch.pop("id", None)
        updated = existing.model_copy(update=patch)
        self._providers[pid] = updated
        self.save()
        return updated.public()

    def delete_provider(self, provider_id: str) -> bool:
        if provider_id in self._providers:
            del self._providers[provider_id]
            self.save()
            return True
        return False

    def upsert_model(self, provider_id: str, data: ModelUpsert) -> ModelConfig:
        p = self._providers.get(provider_id)
        if p is None:
            raise ValueError("供应商不存在")
        mid = data.id
        if not mid:
            raise ValueError("缺少模型 id")
        idx = next((i for i, m in enumerate(p.models) if m.id == mid), None)
        if idx is None:
            model = ModelConfig(id=mid, name=data.name or mid)
            patch = data.model_dump(exclude_unset=True, exclude_none=True)
            patch.pop("id", None)
            model = model.model_copy(update=patch)
            p.models.append(model)
        else:
            patch = data.model_dump(exclude_unset=True, exclude_none=True)
            patch.pop("id", None)
            p.models[idx] = p.models[idx].model_copy(update=patch)
            model = p.models[idx]
        self.save()
        return model

    def delete_model(self, provider_id: str, model_id: str) -> bool:
        p = self._providers.get(provider_id)
        if p is None:
            return False
        before = len(p.models)
        p.models = [m for m in p.models if m.id != model_id]
        if len(p.models) != before:
            self.save()
            return True
        return False

    # ---------- 运行期 ----------
    def build_adapter(self, provider_id: str, model: Optional[str] = None) -> DynamicOpenAIAdapter:
        p = self._raw(provider_id)
        if p is None:
            raise ValueError(f"供应商不存在: {provider_id}")
        api_key = p.resolved_api_key()
        base_url = p.resolved_base_url()
        models = [model] if model else [m.id for m in p.models if m.enabled] or [m.id for m in p.models]
        return DynamicOpenAIAdapter(
            name=p.id, models=models, base_url=base_url, api_key=api_key
        )

    def resolve_credentials(self, provider_id: str) -> tuple[str, str]:
        """返回 (base_url, api_key)。"""
        p = self._raw(provider_id)
        if p is None:
            raise ValueError(f"供应商不存在: {provider_id}")
        return p.resolved_base_url(), p.resolved_api_key()

    async def health_check(self, provider_id: str, model: Optional[str] = None) -> ProviderHealth:
        p = self._raw(provider_id)
        if p is None:
            raise ValueError(f"供应商不存在: {provider_id}")
        api_key = p.resolved_api_key()
        base_url = p.resolved_base_url()
        # 确定要检查的模型列表
        if model:
            target_models = [model]
        else:
            target_models = [m.id for m in p.models if m.enabled] or [m.id for m in p.models]
        # 没有配置任何模型，直接返回空结果
        if not target_models:
            return ProviderHealth(
                providerId=provider_id,
                checkedAt=_now(),
                results=[],
                healthy=0,
                total=0,
            )
        # 未配置凭证，跳过真实调用
        if not api_key or not base_url:
            results = [
                ModelHealth(model=m, success=False, error="未配置 apiKey 或 baseUrl")
                for m in target_models
            ]
        else:
            adapter = DynamicOpenAIAdapter(
                name=p.id, models=target_models, base_url=base_url, api_key=api_key
            )
            raw = await adapter.test_all_connections()
            results = [
                ModelHealth(
                    model=r.model,
                    success=r.success,
                    latencyMs=r.latency_ms,
                    error=r.error,
                )
                for r in raw
            ]
        healthy = sum(1 for r in results if r.success)
        return ProviderHealth(
            providerId=provider_id,
            checkedAt=_now(),
            results=results,
            healthy=healthy,
            total=len(results),
        )

    def pricing_for(self, provider_id: str, model_id: str):
        p = self._raw(provider_id)
        if p is None:
            return None
        for m in p.models:
            if m.id == model_id:
                return m.pricing
        return None


_registry: ProviderRegistry | None = None


def get_registry() -> ProviderRegistry:
    global _registry
    if _registry is None:
        _registry = ProviderRegistry()
    return _registry
