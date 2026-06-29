"""
轮内上下文管理器：每次调用 LLM 前，把 conversation 压到 token 预算内。

渐进式降级管线（只在超阈值时触发，能不压就不压）：
  0. 估算整段 token；< 0.8 * 阈值 → 原样返回
  1. 工具结果压缩（MessageCompressor）—— agent 场景 token 大头，优先且省最多
  2. 仍超阈值 → 护头护尾 + 中间摘要（MiddleSummaryCompressor，Hermes 式）
  3. 仍超阈值 → 按轮截断 / 对半砍兜底（ContextTruncator，AstrBot 式）
每步之后都 fix_tool_pairs，保证 tool_use/tool_result 配对不被破坏。
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, List

from loguru import logger

from .compressor import MessageCompressor, MiddleSummaryCompressor
from .token_counter import TokenCounter
from .truncator import ContextTruncator
from flagent.core.configs.schemas import LLMMessage, TokenUsage
from flagent.core.utils.logger import trace_error
from flagent.core.utils.usage import merge_usages

if TYPE_CHECKING:
    from flagent.core.agent.agent import Agent
    from flagent.core.agent.run_context import RunContextWrapper


# 软阈值：达到 阈值 * SOFT_RATIO 才开始压缩
SOFT_RATIO = 0.8
# 截断兜底时保留的轮数
FALLBACK_KEEP_TURNS = 6


class ContextManager:
    """在每次调用 LLM 前自动控制上下文大小（渐进降级），保证不爆 token、尽量保留信息。"""

    def __init__(self, agent: Agent, context: RunContextWrapper[Any]) -> None:
        self.agent = agent
        self.run_context = context

        self.message_compressor = MessageCompressor(agent=agent, context=context)
        self.middle_summary = MiddleSummaryCompressor(agent=agent, context=context)
        self.truncator = ContextTruncator()
        self.counter = TokenCounter()

        self.times: int = 0
        self.usage_accumulated = TokenUsage()

    # ---------- token 估算 ----------

    def estimate_tokens(self, messages: List[LLMMessage]) -> int:
        """估算整段 conversation 的 token（手动逐条计算，稳定可靠）。"""
        return self.counter.get_total_tokens(messages)

    def get_usage(self) -> TokenUsage:
        """两个压缩器在压缩过程中调用 LLM 产生的额外用量。"""
        return merge_usages([
            self.usage_accumulated,
            self.message_compressor.get_usage(),
            self.middle_summary.get_usage(),
        ])

    # ---------- 主入口 ----------

    async def process(
        self,
        messages: List[LLMMessage],
        usage: TokenUsage = TokenUsage(),
    ) -> List[LLMMessage]:
        threshold = self.run_context.context_threshold
        soft = threshold * SOFT_RATIO

        est = self.estimate_tokens(messages)
        logger.debug("当前上下文估算 token={}, 软阈值={}", est, int(soft))

        if est < soft:
            return messages  # 不压

        self.times += 1
        logger.info("[第{}次压缩] est={} >= soft={}，进入降级管线", self.times, est, int(soft))

        work = messages

        # 1) 工具结果压缩
        work = await self._safe_step("工具结果压缩", self.message_compressor.compress, work)
        if self.estimate_tokens(work) < threshold:
            logger.info("工具结果压缩后已达标")
            return work

        # 2) 中间摘要
        work = await self._safe_step("中间摘要", self.middle_summary.compress, work)
        if self.estimate_tokens(work) < threshold:
            logger.info("中间摘要后已达标")
            return work

        # 3) 截断兜底
        logger.info("仍超阈值，按轮截断兜底")
        work = self.truncator.truncate_by_turns(work, keep_turns=FALLBACK_KEEP_TURNS)
        if self.estimate_tokens(work) >= threshold:
            # 还超 → 对半砍消息数
            half = max(2, len(work) // 2)
            logger.warning("截断后仍超阈值，对半砍到 {} 条", half)
            work = self.truncator.truncate_by_messages(work, max_messages=half)

        return work

    async def _safe_step(self, name: str, fn, messages: List[LLMMessage]) -> List[LLMMessage]:
        """执行一步压缩；出错则记录并原样返回（绝不让压缩拖垮主流程）。每步后修 tool 链。"""
        try:
            result = await fn(messages)
            result = self.truncator.fix_tool_pairs(result)
            logger.debug("[{}] {} -> {} 条", name, len(messages), len(result))
            return result
        except Exception as e:  # noqa: BLE001
            logger.warning("[{}] 压缩出错，跳过：{}", name, e)
            trace_error(e)
            return messages
