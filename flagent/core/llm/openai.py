import os
import json
import time
from typing import Any, List, Optional, Dict
from flagent.core.configs.schemas import (
    LLMMessage, 
    LLMResponse, 
    LLMChatOptions, 
    TokenUsage, 
    TextBlock, 
    ToolUseBlock
)
from .adapter import LLMAdapter
from openai import OpenAI, AsyncOpenAI
from .openai_common import build_openai_message_list 
import dotenv

dotenv.load_dotenv()

class OpenAIAdapter(LLMAdapter):
    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None, async_mode: bool = True):
        self.name = "openai"
        self.api_key = api_key or os.getenv("OPENAI_API_KEY")
        self.base_url = base_url or os.getenv("OPENAI_BASE_URL")
        # 根据模式初始化异步或同步客户端
        self._client = AsyncOpenAI(api_key=self.api_key, base_url=self.base_url) if async_mode else OpenAI(api_key=self.api_key, base_url=self.base_url)

    def _to_openai_tools(self, tools: List[Any]) -> List[Dict[str, Any]]:
        """将框架工具定义转换为 OpenAI 格式"""
        openai_tools = []
        for t in tools:
            openai_tools.append({
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.input_schema
                }
            })
        return openai_tools

    async def chat(self, messages: List[LLMMessage], options: LLMChatOptions) -> LLMResponse:
        """调用 OpenAI 接口"""
        
        # 1. 准备工具
        tools = self._to_openai_tools(options.tools) if options.tools else None
        
        # 2. 发起请求
        completion = self._client.chat.completions.create(
            model=options.model,
            messages=build_openai_message_list(messages),
            max_tokens=options.max_tokens or 4096,
            temperature=options.temperature,
            tools=tools,
            tool_choice="auto" if tools else None,
            stream=False,
            timeout=options.timeout
        )
        
        # 3. 转换为标准 LLMResponse
        return self._from_openai_response(completion, options.model)
    
    async def achat(self, messages: List[LLMMessage], options: LLMChatOptions) -> LLMResponse:
        """调用 OpenAI 接口"""
        
        # 1. 准备工具
        tools = self._to_openai_tools(options.tools) if options.tools else None
        
        # 2. 发起请求
        completion = await self._client.chat.completions.create(
            model=options.model,
            messages=build_openai_message_list(messages, system_prompt=options.systemPrompt),
            max_tokens=options.max_tokens or 4096,
            temperature=options.temperature,
            tools=tools,
            tool_choice="auto" if tools else None,
            stream=False,
            timeout=options.timeout
        )
        
        # 3. 转换为标准 LLMResponse
        return self._from_openai_response(completion, options.model)

    def _from_openai_response(self, completion: Any, model_name: str) -> LLMResponse:
        """解析 OpenAI 原始响应"""
        choice = completion.choices[0]
        message = choice.message
        
        content_blocks = []
        
        # 1. 提取文本内容
        # if message.content:
        #     content_blocks.append(TextBlock(text=message.content))
        
        # 2. 提取工具调用 (Tool Calls)
        stop_reason = "end_turn"
        if message.tool_calls:
            stop_reason = "tool_use"
            for tool_call in message.tool_calls:
                content_blocks.append(ToolUseBlock(
                    id=tool_call.id,
                    name=tool_call.function.name,
                    input=json.loads(tool_call.function.arguments) # OpenAI 返回的是 JSON 字符串
                ))
        
        # 3. 映射停止状态
        if choice.finish_reason == "length":
            stop_reason = "max_tokens"
        elif choice.finish_reason == "tool_calls":
            stop_reason = "tool_use"
        elif choice.finish_reason == "content_filter":
            stop_reason = "content_filter"

        # 4. 提取 Token 消耗
        usage = TokenUsage(
            input_tokens=completion.usage.prompt_tokens,
            output_tokens=completion.usage.completion_tokens,
            total_tokens=completion.usage.total_tokens
        )

        return LLMResponse(
            id=completion.id,
            content=[message.content],
            tool_use=content_blocks,
            model=model_name,
            stop_reason=stop_reason,
            usage=usage
        )