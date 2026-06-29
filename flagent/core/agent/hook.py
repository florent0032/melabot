"""Per-agent 生命周期回调。

AgentHook 设置在 Agent 实例上，只覆盖该 agent 的事件。
与 RunHooks（run-wide，覆盖整个 run）配合使用，两者通过 asyncio.gather() 同时触发。

所有方法默认 no-op，子类按需覆盖。
"""

from __future__ import annotations

from .hook_context import HookContext


class AgentHook:
    """Per-agent 生命周期回调基类。"""

    async def on_agent_start(self, ctx: HookContext) -> None:
        """Agent 开始运行时调用（每轮 run 开始时）。"""

    async def on_agent_end(self, ctx: HookContext, output: str | None = None) -> None:
        """Agent 运行结束时调用。

        Args:
            ctx: 上下文信息
            output: 最终输出文本（如果有的话）
        """

    async def on_llm_start(self, ctx: HookContext, system_prompt: str | None = None) -> None:
        """LLM 调用开始前。

        Args:
            ctx: 上下文信息
            system_prompt: 本次使用的系统 prompt
        """

    async def on_llm_end(
        self,
        ctx: HookContext,
        response_text: str = "",
        usage: dict | None = None,
    ) -> None:
        """LLM 调用结束后。

        Args:
            ctx: 上下文信息
            response_text: LLM 返回的文本内容
            usage: token 用量 {"input_tokens": N, "output_tokens": N, "total_tokens": N}
        """

    async def on_tool_start(
        self,
        ctx: HookContext,
        tool_name: str = "",
        tool_input: dict | None = None,
    ) -> None:
        """工具执行开始前。

        Args:
            ctx: 上下文信息
            tool_name: 工具名称
            tool_input: 工具输入参数
        """

    async def on_tool_end(
        self,
        ctx: HookContext,
        tool_name: str = "",
        tool_result: str = "",
        is_error: bool = False,
    ) -> None:
        """工具执行结束后。

        Args:
            ctx: 上下文信息
            tool_name: 工具名称
            tool_result: 工具返回结果
            is_error: 是否出错
        """

    async def on_handoff(
        self,
        ctx: HookContext,
        from_agent: str = "",
        to_agent: str = "",
    ) -> None:
        """Agent 切换时调用（预留，多 Agent 编排时使用）。

        Args:
            ctx: 上下文信息
            from_agent: 切出的 agent 名称
            to_agent: 切入的 agent 名称
        """

    async def on_error(
        self,
        ctx: HookContext,
        error: Exception | None = None,
        error_kind: str = "",
        will_retry: bool = False,
    ) -> None:
        """错误发生时调用。

        Args:
            ctx: 上下文信息
            error: 原始异常
            error_kind: 错误分类（ErrorKind.value）
            will_retry: 是否将重试
        """
