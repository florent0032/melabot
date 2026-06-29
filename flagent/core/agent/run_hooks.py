"""Run-wide 生命周期回调。

RunHooks 传给 AgentRunner.run()，覆盖整个 run（跨 agent）。
与 AgentHook（per-agent）配合使用，两者通过 asyncio.gather() 同时触发。

借鉴 OpenAI Agents SDK 的双层 hook 设计：
- RunHooks:   run-wide，传给 Runner.run(hooks=...)
- AgentHook:  per-agent，设置在 agent.hook 上

所有方法默认 no-op，子类按需覆盖。
"""

from __future__ import annotations

from .hook_context import HookContext


class RunHooks:
    """Run-wide 生命周期回调基类。"""

    async def on_agent_start(self, ctx: HookContext) -> None:
        """Agent 开始运行时调用。"""

    async def on_agent_end(self, ctx: HookContext, output: str | None = None) -> None:
        """Agent 运行结束时调用。"""

    async def on_llm_start(self, ctx: HookContext, system_prompt: str | None = None) -> None:
        """LLM 调用开始前。"""

    async def on_llm_end(
        self,
        ctx: HookContext,
        response_text: str = "",
        usage: dict | None = None,
    ) -> None:
        """LLM 调用结束后。"""

    async def on_tool_start(
        self,
        ctx: HookContext,
        tool_name: str = "",
        tool_input: dict | None = None,
    ) -> None:
        """工具执行开始前。"""

    async def on_tool_end(
        self,
        ctx: HookContext,
        tool_name: str = "",
        tool_result: str = "",
        is_error: bool = False,
    ) -> None:
        """工具执行结束后。"""

    async def on_handoff(
        self,
        ctx: HookContext,
        from_agent: str = "",
        to_agent: str = "",
    ) -> None:
        """Agent 切换时调用（预留）。"""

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
