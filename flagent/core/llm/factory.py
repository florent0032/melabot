from typing import Optional, Dict, Type
from .adapter import *

llm_plans = {
    
}

class LLMFactory:
    """
    简单工厂模式：统一管理所有适配器的实例化
    """
    _ADAPTER_MAP: Dict[str, Type[LLMAdapter]] = {
        "zhipu": ZhipuAdapter,
        "tencent": TencentAIAdapter,
        "youdao": NeteaseAIAdapter,
        "bailian":BailianAIAdapter,
        "modelscope":ModelScopeAdapter,
        "fangzhou":FangzhouAdapter,
        "mango":MangoAdapter,
        "nvidia":NVIDIALLMAdapter,
        "cloudflare":CloudFlareAdapter,
        "free":FreeModelAdapter,
        "freellmapi":FreeLLMAPIAdapter,
        "icompify":ICompifyAdapter
        # 如果有 deepseek 或 qwen，直接在这里加一行即可
    }

    @classmethod
    def create(cls, provider: str, **kwargs) -> LLMAdapter:
        """
        根据供应商名称创建适配器实例
        :param provider: 供应商名称 (如 'openai', 'gemini')
        :param kwargs: 传递给适配器构造函数的参数 (api_key, base_url 等)
        """
        adapter_class = cls._ADAPTER_MAP.get(provider.lower())
        
        if not adapter_class:
            supported = ", ".join(cls._ADAPTER_MAP.keys())
            raise ValueError(
                f"不支持的供应商: '{provider}'。目前支持: [{supported}]"
            )

        return adapter_class(**kwargs)