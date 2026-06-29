import os
import json
import time
from typing import Any, List, Dict, Optional
from flagent.core.configs.schemas import (
    LLMMessage, 
    LLMResponse, 
    LLMChatOptions, 
    TokenUsage, 
    TextBlock, 
    ToolUseBlock
)
from .adapter import LLMAdapter
from zai import ZaiClient, ZhipuAiClient
from .openai_common import build_openai_message_list
import dotenv

dotenv.load_dotenv()

class ZhiPuAdapter(LLMAdapter):
    """智谱 AI 适配器
    文档：
    - 流式输出：https://docs.bigmodel.cn/cn/guide/capabilities/streaming
    - 工具调用：https://docs.bigmodel.cn/cn/guide/capabilities/function-calling

    Args:
        LLMAdapter (_type_): _description_
    """
    def __init__(self, api_key: Optional[str] = None, name: Optional[str] = "zhipu"):
        self.name = name if name else "zhipu"
        self.api_key = api_key or os.getenv("ZHIPU_API_KEY")
        # 智谱的新 SDK 同时支持 ZhipuAiClient 和 ZaiClient
        self._client = ZhipuAiClient(api_key=self.api_key) if self.name == "zhipu" else ZaiClient(api_key=self.api_key)

    def _to_zhipu_tools(self, tools: List[Any]) -> List[Dict[str, Any]]:
        """将框架工具定义转换为智谱格式"""
        zhipu_tools = []
        for t in tools:
            zhipu_tools.append({
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.input_schema if hasattr(t, "input_schema") else t.schema 
                }
            })
        return zhipu_tools

    async def chat(self, messages: List[LLMMessage], options: LLMChatOptions) -> LLMResponse:
        
        # 转换工具定义
        tools = self._to_zhipu_tools(options.tools) if options.tools else None
        
        ## 文本转化为openai格式
        format_messages = build_openai_message_list(messages)
        
        # 调用 API
        # 注意：build_openai_message_list 应该已经处理了 tool_use 和 tool_result 逻辑
        response = self._client.chat.completions.create(
            model=options.model,
            messages=format_messages,
            temperature=options.temperature,
            max_tokens=options.max_tokens,
            tools=tools,
            tool_choice="auto" if tools else None,
            timeout=options.timeout,
            stream=False
        )
        
        # 3. 转换并返回标准格式
        return await self._from_zhipu_response(response, options.model)

    async def _from_zhipu_response(self, resp: Any, model_name: str) -> LLMResponse:
        """从智谱的 Completion 对象转换回框架的 LLMResponse"""
        choice = resp.choices[0]
        message = choice.message
        
        content_blocks = []
        
        # 1. 处理文本内容
        
        # 2. 处理工具调用 (Tool Calls)
        stop_reason = "end_turn"
        if message.tool_calls:
            stop_reason = "tool_use"
            for tool_call in message.tool_calls:
                content_blocks.append(ToolUseBlock(
                    id=tool_call.id,
                    name=tool_call.function.name,
                    input=json.loads(tool_call.function.arguments)
                ))
        
        # 3. 映射停止原因
        if choice.finish_reason == "length":
            stop_reason = "max_tokens"
        elif choice.finish_reason == "tool_calls":
            stop_reason = "tool_use"

        # 4. 封装 Usage
        usage = TokenUsage(
            input_tokens=resp.usage.prompt_tokens,
            output_tokens=resp.usage.completion_tokens,
            total_tokens=resp.usage.total_tokens
        )

        return LLMResponse(
            id=resp.id or f"zhipu-{int(time.time())}",
            content=[message.content],
            tool_use=content_blocks,
            model=model_name,
            stop_reason=stop_reason,
            usage=usage
        )