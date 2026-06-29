import os
from time import time
import time
from typing import Any, Dict, List, AsyncIterable, Optional
from httpx import options
from openai import OpenAI
from flagent.core.configs.schemas import LLMMessage, LLMResponse, StreamEvent, LLMChatOptions, TokenUsage, TextBlock
from .adapter import LLMAdapter
from google import genai
import dotenv
from google.genai import types

dotenv.load_dotenv()


class GeminiAdapter(LLMAdapter):
    """
    Gemini适配器实现，负责与Gemini API进行交互，处理请求和响应的转换。
    Args:
        LLMAdapter (_type_): 
        
    工具调用：https://ai.google.dev/gemini-api/docs/tool-combination?hl=zh-cn
    普通调用：
        文本：https://ai.google.dev/gemini-api/docs/text-generation?hl=zh-cn
        
    """
    def __init__(self, api_key: Optional[str] = None, async_mode: bool = True):
        self.name = "gemini"
        self.api_key = api_key if api_key else os.getenv("GEMINI_API_KEY")
        self._client = genai.Client(api_key=self.api_key) if async_mode else genai.Client(api_key=self.api_key)
        # 初始化OpenAI客户端，例如：
        # self.client = Open
    
    def chat(self, messages: List[LLMMessage], options: LLMChatOptions) -> Any:
        # completion = await self._client.models.
        response = self._client.models.generate_content(
            model=options.model,
            config=self._build_config(options),
            contents=self._to_gemini_contents(messages)
        )
        
        return self._from_gemini_response(response, options.model)
    
    def _to_gemini_contents(self, messages: List[LLMMessage]) -> List[Dict[str, Any]]:
        """
        将通用消息格式转换为 Gemini 的 contents 格式。
        """
        gemini_msgs = []
        for msg in messages:
            # 角色转换: assistant -> model
            role = "model" if msg.role == "assistant" else "user"
            parts = []
            for block in msg.content:
                if block.type == "text":
                    parts.append({"text": block.text})
                elif block.type == "image":
                    parts.append({
                        "inline_data": {
                            "mime_type": block.source.media_type,
                            "data": block.source.data
                        }
                    })
                # 此处可扩展 tool_use 和 tool_result 的逻辑
            gemini_msgs.append({"role": role, "parts": parts})
        return gemini_msgs
    
    
    def _from_gemini_response(self, response: Any, model_name: str) -> LLMResponse:
        """
        将 Gemini 原始响应转换为框架定义的 LLMResponse
        """
        candidate = response.candidates[0]
        
        # 1. 提取内容块
        
        content_blocks = []
        tool_use_blocks = []
        for part in candidate.content.parts:
            if part.text:
                # 假设你的 TextBlock 结构是 {"type": "text", "text": "..."}
                content_blocks.append(TextBlock(text=part.text))
            
            # 如果后续有工具调用，在这里判断 if part.function_call
        
        # 2. 映射停止原因
        # Gemini 的 FinishReason 是枚举，我们需要转为字符串
        stop_reason = "end_turn"
        if candidate.finish_reason == "MAX_TOKENS":
            stop_reason = "max_tokens"
        elif candidate.finish_reason == "SAFETY":
            stop_reason = "content_filter"
        
        # 3. 提取 Token 使用情况
        usage = TokenUsage(
            input_tokens=response.usage_metadata.prompt_token_count or 0,
            output_tokens=response.usage_metadata.candidates_token_count or 0,
            total_tokens=response.usage_metadata.total_token_count or 0
        )

        # 4. 构造最终响应
        return LLMResponse(
            id=response.response_id or f"gemini-{int(time.time())}",
            content=content_blocks,
            tool_use=[],
            model=model_name,
            stop_reason=stop_reason,
            usage=usage
        )
    
    
    def _build_config(self, options: LLMChatOptions) -> types.GenerateContentConfig:
        """
        构建 Gemini 生成配置。
        """
        # 如果有工具定义，进行转换
        tools = None
        if options.tools:
            # 这里的转换逻辑取决于你 LLMToolDef 的具体结构
            # Gemini 期待的是 List[types.Tool] 格式
            declarations = [
                types.FunctionDeclaration(
                    name=t.name,
                    description=t.description,
                    parameters=t.input_schema # 确保这里是符合 JSON Schema 的字典
                ) for t in options.tools
            ]
            tools = [types.Tool(function_declarations=declarations)]
        
        return types.GenerateContentConfig(
            system_instruction=options.systemPrompt,
            temperature=options.temperature,
            max_output_tokens=options.max_tokens or 2048,
            tools=tools
        )