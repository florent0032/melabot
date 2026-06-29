import os
from abc import ABC, abstractmethod
import asyncio


from flagent.core.configs.schemas import (
    LLMMessage,
    LLMResponse,
)
from .common import from_openai_response, chat_with_openai_style, stream_openai_style
from typing import Any, AsyncIterator, List, AsyncIterable, Dict, Optional
from dataclasses import dataclass
from loguru import logger
import time
from dotenv import load_dotenv
import os

load_dotenv()

@dataclass
class ModelHealthStatus:
    model: str
    success: bool
    latency_ms: float
    error: Optional[str] = None


## 定义接口
class LLMAdapter(ABC):
    name: str
    @abstractmethod
    
    async def chat(
        self,
        messages: List[dict],
        model: str,
        tools: List[Dict] = [],
        **kwargs
    ) -> Any:
        pass

    # 非 abstract：默认不支持流式。子类按需覆写。
    # 不能加 @abstractmethod，否则会破坏只实现 chat 的现有/测试 provider。
    async def chat_stream(
        self,
        messages: List[dict],
        model: str,
        tools: List[Dict] = None,
        **kwargs,
    ) -> AsyncIterator[Dict[str, Any]]:
        raise NotImplementedError(
            f"{type(self).__name__} 未实现流式 chat_stream"
        )
        # 让函数成为 async generator（保持类型一致，理论上不会执行到）
        yield  # pragma: no cover


class OpenAICompatibleAdapter(LLMAdapter, ABC):
    name: str
    models: List[str]
    base_url: str
    
    api_key: str
    base_url: str
    
    async def chat(
        self, 
        messages: List[dict],
        model: str = "",
        tools: List[Dict] = [],
        **kwargs
    ):
        if not model:
            model = self.models[0]
        
        resp = await chat_with_openai_style(
            messages, 
            self.api_key, 
            self.base_url,
            model,
            tools,
            **kwargs
        )
        
        response: LLMResponse = await from_openai_response(resp, model)

        return response

    async def chat_stream(
        self,
        messages: List[dict],
        model: str = "",
        tools: List[Dict] = None,
        **kwargs,
    ):
        """OpenAI 兼容的流式调用，凭证取自实例的 api_key/base_url。

        子类（含 registry 的 DynamicOpenAIAdapter）无需覆写即可获得流式能力。
        """
        if not model:
            model = self.models[0]

        async for piece in stream_openai_style(
            messages,
            self.api_key,
            self.base_url,
            model,
            tools,
            **kwargs,
        ):
            yield piece

    async def _test_single_model(
        self,
        model: str
    ) -> ModelHealthStatus:

        start = time.perf_counter()

        try:

            # 直接用 OpenAI 兼容的 dict 消息格式；传 LLMMessage 对象
            # OpenAI 客户端无法序列化，会导致健康检查永远失败。
            await chat_with_openai_style(
                messages=[{"role": "user", "content": "ping"}],
                api_key=self.api_key,
                base_url=self.base_url,
                model=model,
                max_tokens=1,
            )

            latency = (
                time.perf_counter() - start
            ) * 1000
            
            logger.success(
                f"[{self.name}] "
                f"model={model} "
                f"status=healthy "
                f"latency={latency:.2f}ms"
            )

            return ModelHealthStatus(
                model=model,
                success=True,
                latency_ms=latency
            )

        except Exception as e:

            latency = (
                time.perf_counter() - start
            ) * 1000
            
            logger.error(
                f"[{self.name}] "
                f"model={model} "
                f"status=failed "
                f"latency={latency:.2f}ms "
                f"error={str(e)}"
            )

            return ModelHealthStatus(
                model=model,
                success=False,
                latency_ms=latency,
                error=str(e)
            )

    async def test_all_connections(
        self
    ) -> List[ModelHealthStatus]:

        tasks = [
            self._test_single_model(model)
            for model in self.models
        ]

        results = await asyncio.gather(*tasks)

        return results
    
class ZhipuAdapter(OpenAICompatibleAdapter):
    def __init__(self) -> None:
        self.name = "zhipu"
        self.models = ["glm-4.5-air"]
        self.base_url = os.getenv("ZHIPU_BASE_URL", "")
        self.api_key = os.getenv("ZHIPU_API_KEY", "")
        
class TencentAIAdapter(OpenAICompatibleAdapter):
    def __init__(self) -> None:
        self.name = "tencent-ai"
        self.models = ["kimi-k2.6","hy3-preview"]
        self.base_url = os.getenv("TENCENT_CLOUD_LLM_BASE_URL", "")
        self.api_key = os.getenv("TENCENT_CLOUD_LLM_API_KEY", "")
        
class NeteaseAIAdapter(OpenAICompatibleAdapter):
    def __init__(self) -> None:
        self.name = "youdao"
        self.models = ["deepseek-v4-flash","deepseek-v4-pro","deepseek-v3.2-chat-251201","deepseek-v3.2-reasoner-251201","deepseek-v3.1-chat-250922","deepseek-v3.1-reasoner-250922","qwen3.5-plus","qwen3.6-plus","glm-5","glm-5.1","minimax-m2.5","minimax-m2.7","kimi-k2.5","kimi-k2.6"]
        self.base_url = os.getenv("YOUDAO_LLM_BASE_URL", "")
        self.api_key = os.getenv("YOUDAO_LLM_API_KEY", "")
        
class BailianAIAdapter(OpenAICompatibleAdapter):
    def __init__(self) -> None:
        self.name = "tencent-ai"
        self.models = ["qwen-plus-2025-07-28","qwen3-vl-32b-thinking","qwen-max","glm-5","qwen3-vl-30b-a3b-thinking"]
        self.base_url = os.getenv("BAILIAN_LLM_BASE_URL", "")
        self.api_key = os.getenv("BAILIAN_LLM_API_KEY", "")      
        
class ModelScopeAdapter(OpenAICompatibleAdapter):
    def __init__(self) -> None:
        self.name = "modelscope"
        self.models = [
            "Qwen/Qwen2.5-Coder-32B-Instruct",
            "Qwen/Qwen2.5-Coder-14B-Instruct",
            "Qwen/Qwen2.5-Coder-7B-Instruct",
            "Qwen/Qwen2.5-72B-Instruct",
            "Qwen/Qwen2.5-32B-Instruct",
            "Qwen/Qwen2.5-14B-Instruct",
            "Qwen/Qwen2.5-7B-Instruct",
        ]
        self.base_url = os.getenv("MODELSCOPE_LLM_BASE_URL","")
        self.api_key = os.getenv("MODELSCOPE_LLM_API_KEY", "") 

class FangzhouAdapter(OpenAICompatibleAdapter):
    def __init__(self) -> None:
        self.name = "fangzhou"
        self.models = ["glm-4-7-251222","deepseek-v3-2-251201"]
        
        self.base_url = os.getenv("FANGZHOU_LLM_BASE_URL", "")
        self.api_key = os.getenv("FANGZHOU_LLM_API_KEY", "")


class MangoAdapter(OpenAICompatibleAdapter):
    def __init__(self) -> None:
        self.name = "mango"
        self.models = ["glm-4.7"]
        
        self.base_url = os.getenv("MANGO_LLM_BASE_URL", "")
        self.api_key = os.getenv("MANGO_LLM_API_KEY", "")  
        
class NVIDIALLMAdapter(OpenAICompatibleAdapter):
    def __init__(self) -> None:
        self.name = "nvidia"
        self.models = ["glm-5.1"]
        
        self.base_url = os.getenv("NVIDIA_LLM_BASE_URL", "")
        self.api_key = os.getenv("NVIDIA_LLM_API_KEY", "") 
        
class CloudFlareAdapter(OpenAICompatibleAdapter):
    def __init__(self) -> None:
        self.name = "cloudflare"
        self.models = ["@cf/moonshotai/kimi-k2.6"]
        
        self.base_url = os.getenv("CLOUDFLARE_BASE_URL", "")
        self.api_key = os.getenv("CLOUDFLARE_API_KEY", "") 
        
class FreeModelAdapter(OpenAICompatibleAdapter):
    def __init__(self) -> None:
        self.name = "free"
        self.models = ["gpt-5.5"]
        
        self.base_url = os.getenv("FREEMODEL_BASE_URL", "")
        self.api_key = os.getenv("FREEMODEL_API_KEY", "")     
        
class FreeLLMAPIAdapter(OpenAICompatibleAdapter):
    def __init__(self) -> None:
        self.name = "freellmapi"
        self.models = ["auto", "gemini-2.5-flash", "qwen3.5-plus", "glm-5", "qwen3-vl-30b-a3b-thinking"]
        
        self.base_url = os.getenv("FREE_LLM_BASE_URL", "")
        self.api_key = os.getenv("FREE_LLM_API_KEY", "")
        
class ICompifyAdapter(OpenAICompatibleAdapter):
    def __init__(self) -> None:
        self.name = "icompfy"
        self.models = ["deepseek-v4-pro","deepseek-v4-flash","kimi-k2.6","glm-5.1","deepseek-v3.2","minimax-m2.5","qwen3.5"]
        
        self.base_url = os.getenv("ICOMPFY_BASE_URL", "")
        self.api_key = os.getenv("ICOMPFY_API_KEY", "")