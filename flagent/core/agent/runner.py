
import asyncio
from datetime import datetime
from typing import List, Generic, Any
from collections import defaultdict
import json
from uuid import uuid4
from loguru import logger
from pathlib import Path

from flagent.core.utils.logger import trace_error
from .run_context import TContext, RunContextWrapper
from flagent.core.configs.schemas import(
    AgentRunResult,
    LLMChatOptions,
    LLMToolDef,
    ToolCallRecord,
    TokenUsage,
    TextInput,
    LLMMessage,
    )
from flagent.core.tools.tool_search import ToolSearchEngine, ToolSearchConfig
from .hook import AgentHook
from .hook_context import HookContext, fire_hooks
from .run_hooks import RunHooks
from .events import RunEvent, OnEvent, emit
from flagent.core.tools.tool_registry import ToolRegistry
from flagent.core.tools.tool_executor import ToolExecutor
from flagent.core.llm.adapter import LLMAdapter
from flagent.core.context import (
    ContextManager
)
from flagent.core.memory.session import BaseSession, SessionItem
from flagent.core.memory.session_manager import SessionManager
from flagent.core.memory.session_note import SessionNoteTaker
from .agent import Agent
from .message import construct_system_message, construct_user_message
from .run_loop import run_single_step, CurrentStepResponse

TOOL_RESULT_MAX_ESTIMATED_TOKENS = 1024 * 4

## runner的messages只管流动，一个一个堆积，session可以形成message的记忆，保存状态，进行消息压缩、skill等内容的处理

class AgentRunner(Generic[TContext]):
    """
    AgentRunner 是一个可调用对象，负责执行 Agent 的主逻辑。
    它会被外部调用来触发 Agent 的运行。
    """
    def __init__(self, 
                 workpath: str = ""
                 ):
        # self.agent = agent
        ...
    
    def _check_tool_repeat(self, threshold: int, tool_calls: List[ToolCallRecord]) -> List[dict]:
        counter = defaultdict(int)
        record_map = {}

        for call in tool_calls:
            # ⚠️ input 是 dict，不能直接作为 key，需要转成可 hash 的形式
            key = (
                call.tool_name,
                json.dumps(call.input, sort_keys=True, ensure_ascii=False)
            )

            counter[key] += 1

            # 保存一份原始信息（用于返回）
            if key not in record_map:
                record_map[key] = {
                    "tool_name": call.tool_name,
                    "input": call.input
                }

        # 筛选超过 threshold 的
        result = []
        for key, count in counter.items():
            if count > threshold:
                item = record_map[key].copy()
                item["count"] = count
                result.append(item)

        return result
    
    def _merge_usage(self, raw: TokenUsage, new: TokenUsage) -> TokenUsage:
        return TokenUsage(
            input_tokens= raw.input_tokens + new.input_tokens,
            output_tokens= raw.output_tokens + new.output_tokens,
            total_tokens= raw.total_tokens + new.total_tokens
        )
    
    def resolve_tools(self, registry: ToolRegistry) -> List[LLMToolDef]:
        tool_names = registry.tool_names
        
        toolDefs: List[LLMToolDef] = [registry.get(t) for t in tool_names]
    
        return toolDefs 
    
    async def persist_messages(
        self,
        session: BaseSession[Any] | None,
        messages: List[LLMMessage],
    ) -> None:
        """增量写入：每产生一批新消息就立刻落库（崩溃不丢、便于后续流式）。"""
        if session is None or not messages:
            return
        await session.insert_batch(messages)

    async def _maybe_compact_session(
        self,
        session: BaseSession[Any] | None,
        agent: Agent[TContext],
        context: RunContextWrapper[Any],
        preserve_last_n: int,
        on_event: OnEvent = None,
    ) -> None:
        """
        run 结束后按需对持久化历史做 summarize 压缩。
        触发条件：active 历史的估算 token 超过 context_threshold。
        summarizer 由 agent 的 provider 注入，session 层仍不绑定 LLM。
        """
        if session is None:
            return
        if not hasattr(session, "compact"):
            return

        from flagent.core.context.token_counter import TokenCounter
        from flagent.core.memory.summarizer import make_llm_summarizer

        active = await session.load()
        if len(active) <= preserve_last_n:
            return

        threshold = getattr(context, "context_threshold", 50000)
        est = TokenCounter().get_total_tokens(active)
        if est < threshold:
            return

        logger.info(
            "session 历史达到压缩阈值（估算 {} tokens >= {}），开始 summarize...",
            est,
            threshold,
        )
        await emit(on_event, RunEvent("compacting", {"estTokens": est}, phase="compacting"))
        try:
            did = await session.compact(
                strategy={"mode": "summarize", "preserve_last_n": preserve_last_n},
                summarizer=make_llm_summarizer(agent),
            )
            if did:
                logger.info("session summarize 压缩完成。")
        except Exception as e:
            logger.warning("session summarize 压缩失败，跳过：{}", e)
            trace_error(e)

    async def load_session_messages(
        self,
        session: BaseSession[Any] | None,
    ) -> list[LLMMessage]:
        if session is None:
            return []

        # session 已经把数据还原成 pydantic message，直接返回。
        return await session.load()

    async def _resolve_session(
        self,
        session: BaseSession[Any] | None,
        session_manager: SessionManager | None,
        user_key: str,
        session_id: str | None,
        agent: Agent[TContext],
    ) -> tuple[BaseSession[Any] | None, str | None]:
        """
        统一会话来源，返回 (store, session_id)：
        - 直接传了 session：原样用（session_id 未知，返回 None）。
        - 传了 session_manager：用指定 session_id，否则取/建该 user 的当前会话。
        - 都没传：无持久化，返回 (None, None)。
        """
        if session is not None:
            return session, None

        if session_manager is not None:
            if session_id is None:
                session_id = await session_manager.get_or_create_current(
                    user_key=user_key,
                    model=agent.model or "",
                )
            elif await session_manager.get_meta(session_id) is None:
                # 指定了 id 但库里没有，建一个同名会话
                await session_manager.new(
                    user_key=user_key,
                    model=agent.model or "",
                    session_id=session_id,
                )
            return session_manager.get_store(session_id), session_id

        return None, None

    async def run(
        self,
        prompt: str,
        agent: Agent[TContext],
        context: RunContextWrapper[Any],
        session: BaseSession[Any] | None = None,
        session_manager: SessionManager | None = None,
        user_key: str = "default",
        session_id: str | None = None,
        auto_compact: bool = True,
        compact_preserve_last_n: int = 20,
        stream: bool = False,
        on_event: OnEvent = None,
        tool_repeat_threshold: int = 3,
        hooks: RunHooks | None = None,
    ) -> AgentRunResult:
        conversation: list[LLMMessage] = []

        # 每次 run 开始时恢复到主模型（fallback 是 run 级别的）
        if hasattr(agent, "_restore_primary"):
            agent._restore_primary()

        registry = await agent.get_tool_registry()
        tools = self.resolve_tools(registry=registry)

        session, resolved_session_id = await self._resolve_session(
            session=session,
            session_manager=session_manager,
            user_key=user_key,
            session_id=session_id,
            agent=agent,
        )

        history_messages = await self.load_session_messages(session)

        # Phase 4: 初始化 SessionNoteTaker（如果有 session 且 agent 有 selector_llm）
        session_note_taker: SessionNoteTaker | None = None
        if resolved_session_id and agent._selector_llm:
            session_note_taker = SessionNoteTaker(
                session_id=resolved_session_id,
                llm_call=agent._selector_llm,
            )

        if history_messages:
            logger.debug(
                "从 session 中加载到之前的消息，数量为：{}",
                len(history_messages),
            )

        chatOptions = LLMChatOptions(
            model=agent.model,
            temperature=agent.config.temperature,
            max_tokens=agent.config.maxTokens,
            tools=tools,
            schema_mode=getattr(agent.config, "schemaMode", "full") or "full",
        )

        usage = TokenUsage(
            input_tokens=0,
            output_tokens=0,
            total_tokens=0,
        )

        # 设置当前用户消息供记忆选择器使用（Phase 3）
        agent._pending_user_query = prompt
        system_prompt = await agent.get_system_prompt()

        # Skill Harness: 自动匹配 skills 并注入指令
        active_skills = agent.match_skills(prompt)
        if active_skills:
            logger.info("Skill Harness 匹配到 {} 个 skills: {}", len(active_skills), [s.name for s in active_skills])
            system_prompt = agent.get_system_prompt_with_active_skills(active_skills)
            agent._active_skills = active_skills

        systemMessage = await construct_system_message(TextInput(text=system_prompt))
        userMessage = await construct_user_message(TextInput(text=prompt))

        # Phase 4: 将历史消息和用户消息计入 token 统计
        if session_note_taker:
            session_note_taker.on_messages(history_messages + [userMessage])
            logger.debug(
                "[SessionNote] 初始化完成, session_id={}, 初始 tokens={:.0f}, 历史消息={}, 用户消息=1",
                resolved_session_id, session_note_taker._total_tokens_seen, len(history_messages),
            )

        # system 永远在最前；历史消息（user/assistant/tool，不含 system）
        # 接在 system 之后、本轮 user 之前。
        conversation = [systemMessage, *history_messages, userMessage]

        # 构建 HookContext，贯穿整个 run
        hook_ctx = HookContext(
            session_id=resolved_session_id,
            user_key=user_key,
            messages_count=len(conversation),
        )

        # on_agent_start：run 开始
        await fire_hooks(hooks, agent.hook, "on_agent_start", hook_ctx)

        # 增量写入：本轮 user 消息先落库（崩溃也不丢这一条）。
        if session is not None:
            await emit(on_event, RunEvent("persisting", {"count": 1}, phase="persisting"))
        await self.persist_messages(session, [userMessage])

        tool_calls = []
        tries = 0
        run_had_error = False

        context_manager = ContextManager(
            agent=agent,
            context=context,
        )

        # Phase 3: 初始化工具搜索引擎
        tool_search_config = ToolSearchConfig.from_raw(
            getattr(agent.config, "toolSearch", None)
        )
        context_length = getattr(agent.config, "contextLength", None) or 128000
        tool_search_engine = None
        if tool_search_config.enabled != "off":
            tool_search_engine = ToolSearchEngine(
                context_length=context_length,
                threshold_pct=tool_search_config.threshold_pct,
                llm_fallback=tool_search_config.llm_fallback,
                llm_fallback_score=tool_search_config.llm_fallback_score,
                llm_fallback_model=tool_search_config.llm_fallback_model,
                llm_fallback_max_tools=tool_search_config.llm_fallback_max_tools,
                llm_adapter=agent.provider,
                llm_model=agent.model,
            )

        while tries < agent.config.maxTurns:
            tries += 1
            hook_ctx.turn_index = tries - 1
            hook_ctx.total_tokens = usage.total_tokens
            hook_ctx.messages_count = len(conversation)

            try:
                # 轮内上下文压缩：超阈值才触发，失败不影响主流程（process 内已兜底）。
                conversation = await context_manager.process(conversation, usage)
            except Exception as e:
                logger.warning("压缩消息出现错误，具体为：{}".format(e))
                trace_error(e)

            currentStepResponse = await run_single_step(
                messages=conversation,
                agent=agent,
                tool_executor=ToolExecutor(agent, context),
                options=chatOptions,
                context=context,
                stream=stream,
                on_event=on_event,
                tool_search_engine=tool_search_engine,
                hooks=hooks,
                hook_ctx=hook_ctx,
            )

            usage = self._merge_usage(usage, currentStepResponse.usage)
            tool_calls.extend(currentStepResponse.tool_calls)

            # error 分支下 run_single_step 返回的是整段输入 conversation，
            # 不能当作“本轮新消息”累计，否则会把 system/历史重复写回。
            if currentStepResponse.event == "error":
                run_had_error = True
                await emit(
                    on_event,
                    RunEvent(
                        "error",
                        {"message": currentStepResponse.error or "运行出错"},
                    ),
                )
                break

            conversation.extend(currentStepResponse.messages)

            # Phase 4: 通知 SessionNoteTaker，尝试后台提取笔记。
            # 使用 LLM 返回的真实 token 用量（比文本估算准确得多）。
            if session_note_taker:
                session_note_taker.add_usage(currentStepResponse.usage.total_tokens)
                session_note_taker.add_tool_calls(currentStepResponse.tool_use_count)
                await session_note_taker.try_extract(conversation)

            # 增量写入：本步新产生的 assistant/tool 消息立刻落库。
            if session is not None and currentStepResponse.messages:
                await emit(
                    on_event,
                    RunEvent(
                        "persisting",
                        {"count": len(currentStepResponse.messages)},
                        phase="persisting",
                    ),
                )
            await self.persist_messages(session, currentStepResponse.messages)

            if currentStepResponse.event != "normal":
                break

            # 循环保护：同名+同入参的工具被反复调用超过阈值则中止，防止死循环。
            if tool_repeat_threshold and tool_repeat_threshold > 0:
                repeated = self._check_tool_repeat(tool_repeat_threshold, tool_calls)
                if repeated:
                    names = ", ".join(r["tool_name"] for r in repeated)
                    logger.warning("检测到工具重复调用，提前中止：{}", names)
                    await emit(
                        on_event,
                        RunEvent(
                            "error",
                            {"message": f"检测到工具重复调用（{names}），已提前中止以避免死循环。"},
                        ),
                    )
                    break

        compress_usage = context_manager.get_usage()
        logger.debug("压缩usage的开销是{}".format(compress_usage))
        usage = self._merge_usage(usage, compress_usage)

        # run 结束后按需对持久化历史做 summarize 压缩（不影响本次返回的 conversation）。
        if auto_compact:
            await self._maybe_compact_session(
                session=session,
                agent=agent,
                context=context,
                preserve_last_n=compact_preserve_last_n,
                on_event=on_event,
            )

        # run 结束：把本轮 token 用量累加回 sessions 元数据表。
        if session_manager is not None and resolved_session_id is not None:
            await session_manager.touch_usage(
                resolved_session_id,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                total_tokens=usage.total_tokens,
            )

        # 收尾事件：用量与完成。
        await emit(
            on_event,
            RunEvent(
                "usage",
                {
                    "inputTokens": usage.input_tokens,
                    "outputTokens": usage.output_tokens,
                    "totalTokens": usage.total_tokens,
                },
            ),
        )
        await emit(
            on_event,
            RunEvent(
                "done",
                {"sessionId": resolved_session_id, "finishReason": "stop"},
            ),
        )

        # on_agent_end：run 结束
        hook_ctx.total_tokens = usage.total_tokens
        hook_ctx.messages_count = len(conversation)
        # 从 conversation 中提取最终 assistant 文本作为 output
        final_output = None
        for msg in reversed(conversation):
            if hasattr(msg, "role") and msg.role == "assistant":
                for block in msg.content:
                    if hasattr(block, "type") and block.type == "text":
                        final_output = block.text
                        break
                if final_output:
                    break
        await fire_hooks(hooks, agent.hook, "on_agent_end", hook_ctx, output=final_output)

        return AgentRunResult(
            success=not run_had_error,
            messages=conversation,
            tokenUsage=usage,
            output=None,
            toolCalls=tool_calls,
            session_id=resolved_session_id,
        )
       
    
