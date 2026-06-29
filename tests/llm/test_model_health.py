"""
模型健康检查（需要网络 + .env 里的各 provider key）。

对每个在 LLMFactory 注册的 provider 做一次最小 chat：
- 能拿到非空回复 -> PASS
- 缺 key / 网络不通 / 模型下线 -> SKIP（视为环境问题，不算失败）

注意：这是「外部依赖」测试，默认不计入 CI 的硬失败。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import dotenv

dotenv.load_dotenv()

from flagent.core.llm.factory import LLMFactory
from tests._harness import Skip

# LLMFactory 里注册的全部 provider
PROVIDERS = list(LLMFactory._ADAPTER_MAP.keys())


def _make_case(provider: str):
    async def case():
        try:
            adapter = LLMFactory.create(provider=provider)
        except Exception as e:  # noqa: BLE001
            raise Skip(f"无法实例化 adapter: {e}")

        model = adapter.models[0] if getattr(adapter, "models", None) else ""

        try:
            resp = await adapter.chat(
                [{"role": "user", "content": "只回一个字：好"}],
                model,
                tools=None,
            )
        except Exception as e:  # noqa: BLE001
            # 缺 key / 网络 / 模型下线，都归为环境问题 -> 跳过
            raise Skip(f"{provider}({model}) 调用失败: {type(e).__name__}")

        content = resp.content
        text = content[0] if isinstance(content, list) and content else str(content)
        assert text and str(text).strip(), f"{provider} 返回空内容"

    case.__name__ = f"test_health_{provider}"
    return case


TESTS = [_make_case(p) for p in PROVIDERS]


if __name__ == "__main__":
    from tests._harness import main
    main(TESTS, "model-health")
