import asyncio
from typing import List, Dict, Literal, Any
from dataclasses import field, dataclass
from pydantic import Field
from uuid import uuid4
from loguru import logger
import json

from .agent import Agent
from flagent.core.configs.schemas import (
    LLMMessage,
    LLMResponse,
    TokenUsage,
    ToolUseBlock,
    TextInput,
    InputContent,
    ToolResultBlock,
    ToolCallRecord
)
from .run_context import TContext, RunContextWrapper
from flagent.core.tools import ToolRegistry, ToolExecutor
from flagent.core.tools.tool_search import (
    ToolSearchEngine,
    ToolSearchConfig,
    BRIDGE_TOOL_NAMES,
    TOOL_SEARCH_NAME,
    TOOL_DESCRIBE_NAME,
    TOOL_CALL_NAME,
)
from .message import (
    construct_system_message,
    construct_assistant_message,
    construct_tool_message
)
from .events import RunEvent, OnEvent, emit
from .hook_context import HookContext, fire_hooks
from .run_hooks import RunHooks
from .hook import AgentHook
from .errors import classify_error, ErrorKind
from .retry import RetryConfig, retry_with_backoff
from flagent.core.llm.common import llm_response_from_stream_final
from flagent.core.utils.message import build_openai_message_list
import traceback

_MAX_RECONNECT = 2


async def _stream_llm_response(
    agent: Agent,
    formatted_messages: list[dict[str, Any]],
    tool_schemas,
    options,
    on_event: OnEvent,
) -> LLMResponse:
    """流式调用 agent.provider.chat_stream，逐 token emit，聚合成 LLMResponse。

    - 连接异常且尚未产出 token 时按 _MAX_RECONNECT 重试（emit reconnecting）。
    - provider 未实现 chat_stream（NotImplementedError）时向上抛出，由调用方回退非流式。
    """
    temperature = getattr(options, "temperature", None)
    max_tokens = getattr(options, "max_tokens", None)

    attempt = 0
    while True:
        produced_any = False
        final: dict | None = None
        try:
            async for piece in agent.provider.chat_stream(
                formatted_messages,
                agent.model,
                tools=tool_schemas,
                temperature=temperature,
                max_tokens=max_tokens,
            ):
                if piece["type"] == "text_delta":
                    produced_any = True
                    await emit(
                        on_event,
                        RunEvent("token", {"text": piece["text"]}, phase="generating"),
                    )
                elif piece["type"] == "final":
                    final = piece
            if final is None:
                raise RuntimeError("模型未返回有效响应")
            return llm_response_from_stream_final(final, agent.model)
        except NotImplementedError:
            # 让调用方回退到非流式 chat()
            raise
        except Exception as e:
            if produced_any or attempt >= _MAX_RECONNECT:
                raise
            attempt += 1
            logger.warning("流式调用异常，准备重连（attempt={}）：{}", attempt, e)
            await emit(
                on_event,
                RunEvent(
                    "reconnecting",
                    {"attempt": attempt, "error": str(e)},
                    phase="reconnecting",
                ),
            )

@dataclass
class CurrentStepResponse:
    messages: List[LLMMessage]
    event: str
    usage: TokenUsage = field(default_factory=TokenUsage)
    error: str = ""
    tool_calls: List[ToolCallRecord] = field(default_factory=list)
    tool_use_count: int = 0  # 当前步 LLM 响应中的 tool_use blocks 数量

    
def extract_tool_calls(response: LLMResponse) -> List[ToolUseBlock]:
    items: List[ToolUseBlock] = []
    for item in response.tool_use:
        if isinstance(item, ToolUseBlock) and item.type == "tool_use":
            items.append(item)
    
    return items

def extract_content_messages(response: LLMResponse) -> List[InputContent]:
    responses = [TextInput(text=resp) for resp in response.content]
    return responses
    
async def run_single_step(
    messages: List[LLMMessage],
    agent: Agent,
    tool_executor: ToolExecutor,
    options,
    context: RunContextWrapper[TContext],
    prepend_openai_messages: list[dict[str, Any]] | None = None,
    stream: bool = False,
    on_event: OnEvent = None,
    tool_search_engine: ToolSearchEngine | None = None,
    hooks: RunHooks | None = None,
    hook_ctx: HookContext | None = None,
    ) -> CurrentStepResponse:

    ERROR, TOOL_CALL = False, False

    new_messages = []
    tool_parts = []  # 当前步的 tool_use blocks，用于计数

    try:
        schema_mode = getattr(options, "schema_mode", "full")
        raw_schemas = agent.tool_registry.get_schema(schema_mode)

        # --- Phase 3: 渐进式工具披露 ---
        tool_schemas = raw_schemas
        search_activated = False
        if tool_search_engine is not None:
            tool_schemas, search_activated = tool_search_engine.assemble(raw_schemas)
            if search_activated:
                logger.info(
                    "[Phase3] 工具搜索已激活: {} 个原始工具 → {} 个（{} 核心 + 3 桥接）",
                    len(raw_schemas), len(tool_schemas), len(tool_schemas) - 3,
                )
            else:
                logger.debug(
                    "[Phase3] 未激活: {} 个工具, 阈值未达到",
                    len(raw_schemas),
                )

        formatted_messages: list[dict[str, Any]] = []

        if prepend_openai_messages:
            formatted_messages.extend(prepend_openai_messages)

        formatted_messages.extend(build_openai_message_list(messages))

        # 进入一轮 LLM 调用：先告知"思考中"。
        await emit(on_event, RunEvent("thinking", phase="thinking"))

        # on_llm_start hook
        if hook_ctx is not None:
            system_prompt_text = None
            if messages and hasattr(messages[0], "content"):
                for block in messages[0].content:
                    if hasattr(block, "text"):
                        system_prompt_text = block.text
                        break
            await fire_hooks(hooks, agent.hook, "on_llm_start", hook_ctx, system_prompt=system_prompt_text)

        # --- LLM 调用（带重试） ---
        async def _do_llm_call():
            if stream:
                try:
                    return await _stream_llm_response(
                        agent=agent,
                        formatted_messages=formatted_messages,
                        tool_schemas=tool_schemas,
                        options=options,
                        on_event=on_event,
                    )
                except NotImplementedError:
                    # provider 不支持流式：回退非流式
                    logger.debug("provider 不支持 chat_stream，回退非流式 chat()")
                    resp = await agent.provider.chat(
                        formatted_messages,
                        agent.model,
                        tools=tool_schemas,
                    )
                    if resp.content:
                        await emit(
                            on_event,
                            RunEvent(
                                "token",
                                {"text": resp.content[0]},
                                phase="generating",
                            ),
                        )
                    return resp
            else:
                return await agent.provider.chat(
                    formatted_messages,
                    agent.model,
                    tools=tool_schemas,
                )

        async def _on_retry(attempt, delay, classified):
            # 通知前端正在重试
            await emit(
                on_event,
                RunEvent(
                    "reconnecting",
                    {
                        "attempt": attempt,
                        "error": classified.message[:200],
                        "kind": classified.kind.value,
                        "delay": round(delay, 1),
                    },
                    phase="reconnecting",
                ),
            )
            # 触发 on_error hook
            if hook_ctx is not None:
                await fire_hooks(
                    hooks, agent.hook, "on_error", hook_ctx,
                    error=classified.original,
                    error_kind=classified.kind.value,
                    will_retry=True,
                )

        retry_config = RetryConfig(max_retries=3, initial_delay=1.0, max_delay=30.0)

        try:
            response = await retry_with_backoff(
                _do_llm_call,
                config=retry_config,
                on_retry=_on_retry,
            )
        except Exception as e:
            # 重试耗尽或不可重试：触发 on_error hook 并标记错误
            classified = classify_error(e)
            if hook_ctx is not None:
                await fire_hooks(
                    hooks, agent.hook, "on_error", hook_ctx,
                    error=e,
                    error_kind=classified.kind.value,
                    will_retry=False,
                )
            raise

        ## 提取本轮的ai回复中的文本等信息，提取工具的信息
        tool_parts: List[ToolUseBlock] = extract_tool_calls(response=response)
        content_parts: List[InputContent] = extract_content_messages(response=response)

        # on_llm_end hook
        if hook_ctx is not None:
            response_text = " ".join(response.content) if response.content else ""
            usage_dict = {
                "input_tokens": response.usage.input_tokens,
                "output_tokens": response.usage.output_tokens,
                "total_tokens": response.usage.total_tokens,
            } if response.usage else None
            await fire_hooks(hooks, agent.hook, "on_llm_end", hook_ctx, response_text=response_text, usage=usage_dict)

        assistantMessage =  await construct_assistant_message(content_parts, tool_parts)

        logger.debug("此时添加的llm回复是：{}".format(assistantMessage))

        new_messages.append(assistantMessage)

        TOOL_CALL = (len(tool_parts) > 0)

        if TOOL_CALL:
            ## 逐个执行工具：每个工具调用前后 emit 事件（非事件场景 on_event=None 即 no-op）。
            tool_results: List[ToolResultBlock] = []
            for tub in tool_parts:
                await emit(
                    on_event,
                    RunEvent(
                        "tool_call",
                        {"id": tub.id, "name": tub.name, "input": tub.input},
                        phase="tool_calling",
                        tool=tub.name,
                    ),
                )

                # on_tool_start hook
                if hook_ctx is not None:
                    await fire_hooks(hooks, agent.hook, "on_tool_start", hook_ctx, tool_name=tub.name, tool_input=tub.input)

                # --- Phase 3: 桥接工具拦截 ---
                block = await _handle_tool_call(
                    tub, tool_executor, tool_search_engine, search_activated,
                )

                tool_results.append(block)
                await emit(
                    on_event,
                    RunEvent(
                        "tool_result",
                        {
                            "id": tub.id,
                            "name": block.name,
                            "content": block.content,
                            "isError": block.is_error,
                        },
                        tool=tub.name,
                    ),
                )

                # on_tool_end hook
                if hook_ctx is not None:
                    await fire_hooks(hooks, agent.hook, "on_tool_end", hook_ctx, tool_name=tub.name, tool_result=block.content, is_error=block.is_error)

            toolMessage = await construct_tool_message(tool_results)

            new_messages.append(toolMessage)

    except Exception as e:
        logger.error("出现了错误!")
        logger.error(f"异常类型: {type(e)}")
        logger.error(f"异常内容: {e}")
        logger.error("完整堆栈:\n" + traceback.format_exc())
        logger.error(f"run_loop发生错误:{e}")
        ERROR = True

    event = "normal"

    if ERROR:
        event = "error"
        error_usage = TokenUsage()
        loop_response = CurrentStepResponse(
            messages=messages,
            usage=error_usage,
            event=event,
            tool_calls = tool_executor.tool_calls,
            tool_use_count = len(tool_parts),
        )
        return loop_response
    elif not TOOL_CALL:
        event = "quit"

    loop_response = CurrentStepResponse(
        messages=new_messages,
        usage=response.usage,
        event=event,
        tool_calls = tool_executor.tool_calls,
        tool_use_count = len(tool_parts),
    )

    return loop_response


async def _handle_tool_call(
    tub: ToolUseBlock,
    tool_executor: ToolExecutor,
    engine: ToolSearchEngine | None,
    search_activated: bool,
) -> ToolResultBlock:
    """处理单个工具调用：桥接工具由引擎 dispatch，其余走正常 executor。"""

    if not search_activated or tub.name not in BRIDGE_TOOL_NAMES:
        # 正常工具调用
        return await tool_executor.execute_single_tool(tub)

    # --- 桥接工具 dispatch ---
    if tub.name == TOOL_SEARCH_NAME:
        result_json = await engine.dispatch_tool_search(tub.input)
        parsed = json.loads(result_json)
        logger.info(
            "[Phase3] tool_search: query=\"{}\" → 匹配 {}/{} 个工具 (method={})",
            tub.input.get("query", ""), len(parsed.get("matches", [])),
            parsed.get("total_available", 0), parsed.get("search_method", "bm25"),
        )
        return ToolResultBlock(
            name=tub.name,
            tool_call_id=tub.id,
            content=result_json,
            is_error=False,
        )

    if tub.name == TOOL_DESCRIBE_NAME:
        target = tub.input.get("name", "")
        result_json = engine.dispatch_tool_describe(tub.input)
        logger.info("[Phase3] tool_describe: name=\"{}\"", target)
        return ToolResultBlock(
            name=tub.name,
            tool_call_id=tub.id,
            content=result_json,
            is_error=False,
        )

    if tub.name == TOOL_CALL_NAME:
        real_name, real_args, err = engine.dispatch_tool_call(tub.input)
        if err:
            logger.warning("[Phase3] tool_call 解析失败: {}", err)
            return ToolResultBlock(
                name=tub.name,
                tool_call_id=tub.id,
                content=json.dumps({"error": err}, ensure_ascii=False),
                is_error=True,
            )
        logger.info(
            "[Phase3] tool_call: 桥接 → 转发给真实工具 \"{}\", args={}",
            real_name, json.dumps(real_args, ensure_ascii=False)[:200],
        )
        # 转发给实际工具执行
        real_tub = ToolUseBlock(id=tub.id, name=real_name, input=real_args)
        return await tool_executor.execute_single_tool(real_tub)

    # 不应到达
    return ToolResultBlock(
        name=tub.name,
        tool_call_id=tub.id,
        content=json.dumps({"error": f"Unknown bridge tool: {tub.name}"}),
        is_error=True,
    )
    
    
    
    
            
            

            

        