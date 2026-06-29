"""
Lifecycle Hooks 测试。

验证：
1. HookContext 构建正确
2. fire_hooks 并行触发 run-level 和 agent-level hooks
3. 7 个回调在 runner.run() 中按正确顺序触发
4. 不传 hooks 时向后兼容（无报错）
5. HookContext 的 turn_index / total_tokens 在循环中正确更新
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from flagent.core.agent.hook_context import HookContext, fire_hooks
from flagent.core.agent.hook import AgentHook
from flagent.core.agent.run_hooks import RunHooks
from flagent.core.agent import Agent, AgentRunner, AgentConfig, RunContextWrapper
from flagent.core.configs.schemas import LLMResponse, TokenUsage
from flagent.core.memory import SessionManager


# ---- 辅助：记录所有 hook 调用 ----

class RecordingRunHooks(RunHooks):
    """记录所有 run-level hook 调用顺序和参数。"""

    def __init__(self):
        self.calls: list[tuple] = []

    async def on_agent_start(self, ctx: HookContext):
        self.calls.append(("run:agent_start", ctx.turn_index, ctx.session_id))

    async def on_agent_end(self, ctx: HookContext, output=None):
        self.calls.append(("run:agent_end", output, ctx.total_tokens))

    async def on_llm_start(self, ctx: HookContext, system_prompt=None):
        self.calls.append(("run:llm_start", ctx.turn_index, bool(system_prompt)))

    async def on_llm_end(self, ctx: HookContext, response_text="", usage=None):
        self.calls.append(("run:llm_end", response_text[:30], usage))

    async def on_tool_start(self, ctx: HookContext, tool_name="", tool_input=None):
        self.calls.append(("run:tool_start", tool_name))

    async def on_tool_end(self, ctx: HookContext, tool_name="", tool_result="", is_error=False):
        self.calls.append(("run:tool_end", tool_name, is_error))

    async def on_handoff(self, ctx: HookContext, from_agent="", to_agent=""):
        self.calls.append(("run:handoff", from_agent, to_agent))


class RecordingAgentHook(AgentHook):
    """记录所有 agent-level hook 调用顺序。"""

    def __init__(self):
        self.calls: list[tuple] = []

    async def on_agent_start(self, ctx: HookContext):
        self.calls.append(("agent:agent_start", ctx.turn_index))

    async def on_agent_end(self, ctx: HookContext, output=None):
        self.calls.append(("agent:agent_end", output))

    async def on_llm_start(self, ctx: HookContext, system_prompt=None):
        self.calls.append(("agent:llm_start", ctx.turn_index))

    async def on_llm_end(self, ctx: HookContext, response_text="", usage=None):
        self.calls.append(("agent:llm_end", response_text[:30]))

    async def on_tool_start(self, ctx: HookContext, tool_name="", tool_input=None):
        self.calls.append(("agent:tool_start", tool_name))

    async def on_tool_end(self, ctx: HookContext, tool_name="", tool_result="", is_error=False):
        self.calls.append(("agent:tool_end", tool_name))


# ---- 辅助：FakeProvider ----

class FakeProvider:
    """不联网的假 provider：直接回复文本。"""

    def __init__(self, response_text="假回复"):
        self._text = response_text

    async def chat(self, messages, model, tools=None, **kwargs):
        return LLMResponse(
            id="fake", model="fake", stop_reason="stop",
            content=[self._text], tool_use=[],
            usage=TokenUsage(input_tokens=3, output_tokens=2, total_tokens=5),
        )


class FakeToolProvider:
    """假 provider：第一轮返回工具调用，第二轮返回文本。"""

    def __init__(self):
        self.calls = 0

    async def chat(self, messages, model, tools=None, **kwargs):
        self.calls += 1
        if self.calls == 1:
            # 返回一个工具调用
            from flagent.core.configs.schemas import ToolUseBlock
            return LLMResponse(
                id="fake", model="fake", stop_reason="tool_use",
                content=[], tool_use=[
                    ToolUseBlock(id="t1", name="weather", input={"city": "北京"}),
                ],
                usage=TokenUsage(input_tokens=5, output_tokens=3, total_tokens=8),
            )
        else:
            return LLMResponse(
                id="fake", model="fake", stop_reason="stop",
                content=["天气晴朗"], tool_use=[],
                usage=TokenUsage(input_tokens=4, output_tokens=2, total_tokens=6),
            )


def _make_agent(hook=None) -> Agent:
    agent = Agent(
        name="test-agent",
        provider="zhipu",
        model="",
        instruction="你是测试助手。",
        config=AgentConfig(name="test-agent", model="", maxTurns=3, temperature=0.0),
    )
    agent.provider = FakeProvider()
    if hook:
        agent.hook = hook
    return agent


def _tmp_db() -> str:
    return os.path.join(tempfile.gettempdir(), f"flagent_hooks_{uuid.uuid4().hex}.db")


# ---- 测试用例 ----

async def test_hook_context_basic():
    """HookContext 字段赋值正确。"""
    ctx = HookContext(session_id="s1", user_key="u1", turn_index=0)
    assert ctx.session_id == "s1"
    assert ctx.user_key == "u1"
    assert ctx.turn_index == 0
    assert ctx.total_tokens == 0
    assert ctx.messages_count == 0
    assert ctx.extra == {}

    # extra 可写
    ctx.extra["key"] = "value"
    assert ctx.extra["key"] == "value"


async def test_fire_hooks_both():
    """fire_hooks 同时触发 run-level 和 agent-level hooks。"""
    run_calls = []
    agent_calls = []

    class R(RunHooks):
        async def on_agent_start(self, ctx):
            run_calls.append("run")

    class A(AgentHook):
        async def on_agent_start(self, ctx):
            agent_calls.append("agent")

    await fire_hooks(R(), A(), "on_agent_start", HookContext())
    assert run_calls == ["run"]
    assert agent_calls == ["agent"]


async def test_fire_hooks_run_only():
    """fire_hooks 只传 run_hooks 时不报错。"""
    calls = []

    class R(RunHooks):
        async def on_agent_start(self, ctx):
            calls.append("run")

    await fire_hooks(R(), None, "on_agent_start", HookContext())
    assert calls == ["run"]


async def test_fire_hooks_agent_only():
    """fire_hooks 只传 agent_hook 时不报错。"""
    calls = []

    class A(AgentHook):
        async def on_agent_start(self, ctx):
            calls.append("agent")

    await fire_hooks(None, A(), "on_agent_start", HookContext())
    assert calls == ["agent"]


async def test_fire_hooks_none():
    """fire_hooks 两个都不传时不报错。"""
    await fire_hooks(None, None, "on_agent_start", HookContext())


async def test_runner_no_hooks_backward_compatible():
    """不传 hooks 时 runner.run() 正常工作（向后兼容）。"""
    agent = _make_agent()
    runner = AgentRunner()
    ctx = RunContextWrapper(context={})
    result = await runner.run("你好", agent, ctx, auto_compact=False)
    assert result.success
    assert "假回复" in result.messages[-1].content[0].text


async def test_runner_run_hooks_order():
    """RunHooks 7 个回调按正确顺序触发。"""
    agent = _make_agent()
    hooks = RecordingRunHooks()
    runner = AgentRunner()
    ctx = RunContextWrapper(context={})

    result = await runner.run("你好", agent, ctx, auto_compact=False, hooks=hooks)

    assert result.success
    names = [c[0] for c in hooks.calls]

    # 验证顺序
    assert names[0] == "run:agent_start"
    assert names[1] == "run:llm_start"
    assert names[2] == "run:llm_end"
    assert names[-1] == "run:agent_end"

    # 验证 agent_start 时 turn_index=0
    assert hooks.calls[0][1] == 0

    # 验证 llm_start 有 system_prompt
    assert hooks.calls[1][2] is True  # system_prompt 存在

    # 验证 llm_end 有 response_text
    assert "假回复" in hooks.calls[2][1]

    # 验证 agent_end 有 output
    assert "假回复" in hooks.calls[-1][1]


async def test_runner_agent_hook_order():
    """AgentHook 7 个回调按正确顺序触发。"""
    agent_hook = RecordingAgentHook()
    agent = _make_agent(hook=agent_hook)
    runner = AgentRunner()
    ctx = RunContextWrapper(context={})

    result = await runner.run("你好", agent, ctx, auto_compact=False)

    assert result.success
    names = [c[0] for c in agent_hook.calls]

    assert names[0] == "agent:agent_start"
    assert names[1] == "agent:llm_start"
    assert names[2] == "agent:llm_end"
    assert names[-1] == "agent:agent_end"


async def test_runner_both_hooks_fire():
    """RunHooks 和 AgentHook 同时触发。"""
    run_hooks = RecordingRunHooks()
    agent_hook = RecordingAgentHook()
    agent = _make_agent(hook=agent_hook)
    runner = AgentRunner()
    ctx = RunContextWrapper(context={})

    result = await runner.run("你好", agent, ctx, auto_compact=False, hooks=run_hooks)

    assert result.success
    # 两者都应该被调用
    assert len(run_hooks.calls) > 0
    assert len(agent_hook.calls) > 0
    # 顺序一致
    assert run_hooks.calls[0][0] == "run:agent_start"
    assert agent_hook.calls[0][0] == "agent:agent_start"


async def test_runner_hook_ctx_updates():
    """HookContext 的 turn_index 在每轮递增。"""
    class MultiTurnProvider:
        def __init__(self):
            self.calls = 0

        async def chat(self, messages, model, tools=None, **kwargs):
            self.calls += 1
            if self.calls <= 2:
                # 前两轮返回工具调用（触发循环）
                from flagent.core.configs.schemas import ToolUseBlock
                return LLMResponse(
                    id="f", model="f", stop_reason="tool_use",
                    content=[], tool_use=[
                        ToolUseBlock(id=f"t{self.calls}", name="echo", input={"text": f"round{self.calls}"}),
                    ],
                    usage=TokenUsage(input_tokens=2, output_tokens=1, total_tokens=3),
                )
            else:
                return LLMResponse(
                    id="f", model="f", stop_reason="stop",
                    content=["完成"], tool_use=[],
                    usage=TokenUsage(input_tokens=2, output_tokens=1, total_tokens=3),
                )

    turn_indices = []

    class TrackHooks(RunHooks):
        async def on_llm_start(self, ctx, system_prompt=None):
            turn_indices.append(ctx.turn_index)

    agent = _make_agent()
    agent.provider = MultiTurnProvider()
    runner = AgentRunner()
    ctx = RunContextWrapper(context={})

    result = await runner.run("测试多轮", agent, ctx, auto_compact=False, hooks=TrackHooks())

    assert result.success
    # 应该有 3 轮 LLM 调用，turn_index 分别为 0, 1, 2
    assert turn_indices == [0, 1, 2], f"实际: {turn_indices}"


async def test_runner_hook_total_tokens():
    """HookContext 的 total_tokens 在 on_agent_end 时正确累计。"""
    final_tokens = []

    class TokenHooks(RunHooks):
        async def on_agent_end(self, ctx, output=None):
            final_tokens.append(ctx.total_tokens)

    agent = _make_agent()
    runner = AgentRunner()
    ctx = RunContextWrapper(context={})

    await runner.run("你好", agent, ctx, auto_compact=False, hooks=TokenHooks())

    # FakeProvider 返回 total_tokens=5
    assert final_tokens == [5], f"实际: {final_tokens}"


TESTS = [
    test_hook_context_basic,
    test_fire_hooks_both,
    test_fire_hooks_run_only,
    test_fire_hooks_agent_only,
    test_fire_hooks_none,
    test_runner_no_hooks_backward_compatible,
    test_runner_run_hooks_order,
    test_runner_agent_hook_order,
    test_runner_both_hooks_fire,
    test_runner_hook_ctx_updates,
    test_runner_hook_total_tokens,
]


if __name__ == "__main__":
    from tests._harness import main
    main(TESTS, "hooks")
