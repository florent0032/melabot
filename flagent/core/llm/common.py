import json
import time
from dataclasses import dataclass
from typing import Any, AsyncIterator, List, Optional, Dict

from openai import AsyncOpenAI
from google import genai
import asyncio
import json
from loguru import logger

from flagent.core.configs.schemas import LLMResponse, LLMChatOptions, ToolUseBlock, TokenUsage,  TextBlock, ToolUseBlock, ToolResultBlock, ContentBlock, LLMMessage, AssistantMessage


"""
    单个消息message:LLMMessage的格式形如：
    {
        "role": "user",
        "content": [
            {
                "type": "text",
                "text": "告诉我1+1等于几"
            }
        ]
    }
    需要转换成OpenAI API要求的格式：
    [
    {"role": "user", "content": "告诉我1+1等于几"}
    ]
"""

## TODO： 把AssistantMessage重构一下，tool_call与content分离

async def chat_with_openai_style(
    messages: List[dict],
    api_key: str,
    base_url: str,
    model: str,
    tools: Optional[List[Dict]] = None,
    timeout: float = 60,
    **kwargs
):

    client = AsyncOpenAI(
        api_key=api_key,
        base_url=base_url if base_url else None,
        timeout=timeout,
    )

    message_list = messages

    logger.debug("当前的openai格式对话为:{}".format(message_list))

    payload: Dict[str, Any] = {
        "model": model,
        "messages": message_list,
    }

    # 只有 tools 非空时才传
    if tools:
        payload["tools"] = tools

    # 常用 OpenAI 参数
    supported_keys = {
        "temperature",
        "top_p",
        "max_tokens",
        "stream",
        "tool_choice",
        "response_format",
        "presence_penalty",
        "frequency_penalty",
        "stop",
        "seed",
    }

    for key, value in kwargs.items():

        if (
            key in supported_keys
            and value is not None
        ):
            payload[key] = value

    try:

        resp = await client.chat.completions.create(
            **payload
        )
        return resp

    except asyncio.TimeoutError as e:

        raise RuntimeError(
            f"LLM request timeout "
            f"(model={model}, timeout={timeout}s)"
        ) from e

    except Exception as e:

        raise RuntimeError(
            f"OpenAI-style request failed "
            f"(model={model}, base_url={base_url}) "
            f"error={str(e)}"
        ) from e


async def from_openai_response(
    resp: Any,
    model_name: str
) -> LLMResponse:

    choice = resp.choices[0]
    message = choice.message

    tool_blocks = []

    stop_reason = "end_turn"

    if message.tool_calls:

        stop_reason = "tool_use"

        for tool_call in message.tool_calls:

            tool_blocks.append(
                ToolUseBlock(
                    id=tool_call.id,
                    name=tool_call.function.name,
                    input=json.loads(tool_call.function.arguments)
                )
            )

    if choice.finish_reason == "length":
        stop_reason = "max_tokens"

    usage = TokenUsage(
        input_tokens=resp.usage.prompt_tokens,
        output_tokens=resp.usage.completion_tokens,
        total_tokens=resp.usage.total_tokens
    )

    return LLMResponse(
        id=resp.id or f"resp-{int(time.time())}",
        content=[message.content] if message.content else [],
        tool_use=tool_blocks,
        model=model_name,
        stop_reason=stop_reason,
        usage=usage
    )


def _try_repair_malformed_json(raw: str) -> Optional[Dict[str, Any]] | None:
    """尝试从畸形 JSON 字符串中提取参数。

    某些 LLM（特别是国产模型）在生成长 tool call 时可能返回截断的 JSON。
    此函数尝试从原始字符串中提取 key-value 对。

    Returns:
        修复后的 dict，或 None（无法修复）。
    """
    import re

    if not raw or not raw.strip():
        return None

    # 策略 1: 尝试补全截断的 JSON（缺少闭合括号）
    for suffix in ['"}', '"}', '}]', "}"]:
        try:
            return json.loads(raw + suffix)
        except json.JSONDecodeError:
            continue

    # 策略 2: 用正则提取 "key": "value" 对
    pairs = re.findall(r'"(\w+)"\s*:\s*"((?:[^"\\]|\\.)*)"', raw)
    if pairs:
        return {k: v for k, v in pairs}

    # 策略 3: 提取 "key": value（非字符串值）
    pairs = re.findall(r'"(\w+)"\s*:\s*([^,}\]]+)', raw)
    if pairs:
        result = {}
        for k, v in pairs:
            v = v.strip()
            if v.startswith('"') and v.endswith('"'):
                v = v[1:-1]
            elif v in ('true', 'false'):
                v = v == 'true'
            else:
                try:
                    v = json.loads(v)
                except (json.JSONDecodeError, ValueError):
                    pass
            result[k] = v
        return result

    return None


async def stream_openai_style(
    messages: List[dict],
    api_key: str,
    base_url: str,
    model: str,
    tools: Optional[List[Dict]] = None,
    timeout: float = 120.0,
    **kwargs,
) -> AsyncIterator[Dict[str, Any]]:
    """OpenAI 兼容的流式调用（stream=True）。

    内部累积文本与工具调用增量，对外 yield 结构化事件：
    - {"type": "text_delta", "text": str}
    - {"type": "final", "text": str, "tool_calls": [{id,name,input}],
       "usage": {input_tokens,output_tokens,total_tokens}, "finish_reason": str}

    注意：必须用 AsyncOpenAI，避免同步客户端阻塞事件循环。
    """
    client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=timeout)

    payload: Dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if tools:
        payload["tools"] = tools

    # 透传常用采样参数（与 chat_with_openai_style 对齐）
    supported_keys = {
        "temperature",
        "top_p",
        "max_tokens",
        "tool_choice",
        "response_format",
        "presence_penalty",
        "frequency_penalty",
        "stop",
        "seed",
    }
    for key, value in kwargs.items():
        if key in supported_keys and value is not None:
            payload[key] = value

    full_text = ""
    finish_reason = "stop"
    # index -> {"id", "name", "arguments"}
    tool_acc: Dict[int, Dict[str, str]] = {}
    usage: Dict[str, int] = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}

    try:
        stream = await client.chat.completions.create(**payload)
    except TypeError:
        # 个别第三方 base_url 不支持 stream_options，去掉重试
        payload.pop("stream_options", None)
        stream = await client.chat.completions.create(**payload)

    async for chunk in stream:
        # usage 通常只在最后一个 chunk 出现
        if getattr(chunk, "usage", None):
            u = chunk.usage
            usage = {
                "input_tokens": getattr(u, "prompt_tokens", 0) or 0,
                "output_tokens": getattr(u, "completion_tokens", 0) or 0,
                "total_tokens": getattr(u, "total_tokens", 0) or 0,
            }

        if not getattr(chunk, "choices", None):
            continue
        choice = chunk.choices[0]
        if getattr(choice, "finish_reason", None):
            finish_reason = choice.finish_reason

        delta = getattr(choice, "delta", None)
        if delta is None:
            continue

        text = getattr(delta, "content", None)
        if text:
            full_text += text
            yield {"type": "text_delta", "text": text}

        for tc in getattr(delta, "tool_calls", None) or []:
            idx = getattr(tc, "index", 0) or 0
            slot = tool_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
            if getattr(tc, "id", None):
                slot["id"] = tc.id
            fn = getattr(tc, "function", None)
            if fn is not None:
                if getattr(fn, "name", None):
                    slot["name"] = fn.name
                if getattr(fn, "arguments", None):
                    slot["arguments"] += fn.arguments

    tool_calls: List[Dict[str, Any]] = []
    for idx in sorted(tool_acc):
        slot = tool_acc[idx]
        if not slot["name"]:
            continue
        try:
            parsed = json.loads(slot["arguments"]) if slot["arguments"] else {}
        except json.JSONDecodeError:
            # JSON 解析失败：尝试从畸形 JSON 中提取关键字段
            raw = slot["arguments"]
            parsed = _try_repair_malformed_json(raw)
            if parsed is None:
                # 无法修复，记录警告并将原始内容作为 _raw 传递
                logger.warning(
                    "Tool '{}' 的参数 JSON 解析失败，原始内容: {}",
                    slot["name"], raw[:200],
                )
                parsed = {"_raw": raw}
        tool_calls.append(
            {"id": slot["id"] or f"call_{idx}", "name": slot["name"], "input": parsed}
        )

    yield {
        "type": "final",
        "text": full_text,
        "tool_calls": tool_calls,
        "usage": usage,
        "finish_reason": finish_reason,
    }


def llm_response_from_stream_final(final: Dict[str, Any], model_name: str) -> LLMResponse:
    """把 stream_openai_style 的 final 事件聚合成 LLMResponse。

    stop_reason 规则与 from_openai_response 对齐：
    - 有 tool_calls → "tool_use"
    - finish_reason == "length" → "max_tokens"
    - 否则 → "end_turn"
    """
    tool_calls = final.get("tool_calls") or []
    tool_blocks = [
        ToolUseBlock(id=tc["id"], name=tc["name"], input=tc["input"])
        for tc in tool_calls
    ]

    if tool_blocks:
        stop_reason = "tool_use"
    elif final.get("finish_reason") == "length":
        stop_reason = "max_tokens"
    else:
        stop_reason = "end_turn"

    u = final.get("usage") or {}
    usage = TokenUsage(
        input_tokens=u.get("input_tokens", 0) or 0,
        output_tokens=u.get("output_tokens", 0) or 0,
        total_tokens=u.get("total_tokens", 0) or 0,
    )

    text = final.get("text") or ""
    return LLMResponse(
        id=f"stream-{int(time.time())}",
        content=[text] if text else [],
        tool_use=tool_blocks,
        model=model_name,
        stop_reason=stop_reason,
        usage=usage,
    )
