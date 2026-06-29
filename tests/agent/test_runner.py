"""
AgentRunner 测试。

- 不依赖网络的：用 FakeProvider（monkeypatch agent.provider）验证 runner 控制流、
  session 解析、增量写入、token 回写。
- 依赖网络的：用真实 provider 跑多轮记忆，缺 key/网络则 SKIP。
"""
from __future__ import annotations

import os
import sys
import tempfile
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import dotenv

dotenv.load_dotenv()

from flagent.core.agent import AgentRunner, Agent, RunContextWrapper, AgentConfig
from flagent.core.memory import SessionManager
from flagent.core.configs.schemas import LLMResponse, TokenUsage
from tests._harness import Skip

HEALTHY_PROVIDER = "zhipu"  # 跑真实多轮用的 provider


def _tmp_db() -> str:
    return os.path.join(tempfile.gettempdir(), f"flagent_runner_{uuid.uuid4().hex}.db")


class FakeProvider:
    """不联网的假 provider：第一轮无工具直接回复，便于测 runner 控制流。"""

    def __init__(self):
        self.calls = 0

    async def chat(self, messages, model, tools=None, **kwargs):
        self.calls += 1
        return LLMResponse(
            id="fake",
            model="fake",
            stop_reason="stop",
            content=[f"假回复#{self.calls}"],
            tool_use=[],
            usage=TokenUsage(input_tokens=3, output_tokens=2, total_tokens=5),
        )


def _make_agent(provider: str = HEALTHY_PROVIDER) -> Agent:
    return Agent(
        name="t",
        provider=provider,
        model="",
        instruction="你是简洁的助手。",
        config=AgentConfig(name="t", model="", maxTurns=3, temperature=0.2),
    )


# ---------------- 不联网：FakeProvider ----------------

async def test_runner_basic_fake():
    agent = _make_agent()
    agent.provider = FakeProvider()  # 替换为假 provider
    runner = AgentRunner()
    ctx = RunContextWrapper(context={})
    result = await runner.run("你好", agent, ctx, auto_compact=False)
    assert result.success
    assert "假回复" in result.messages[-1].content[0].text
    assert result.tokenUsage.total_tokens == 5


async def test_runner_session_incremental_write_fake():
    agent = _make_agent()
    agent.provider = FakeProvider()
    runner = AgentRunner()
    ctx = RunContextWrapper(context={})
    sm = SessionManager(db_path=_tmp_db())

    r1 = await runner.run("第一句", agent, ctx, session_manager=sm, user_key="u1", auto_compact=False)
    assert r1.session_id is not None
    hist = await sm.get_store(r1.session_id).load()
    # user + assistant
    assert len(hist) == 2
    # token 回写
    assert (await sm.get_meta(r1.session_id)).total_tokens == 5


async def test_runner_session_continuation_fake():
    agent = _make_agent()
    agent.provider = FakeProvider()
    runner = AgentRunner()
    ctx = RunContextWrapper(context={})
    sm = SessionManager(db_path=_tmp_db())

    r1 = await runner.run("a", agent, ctx, session_manager=sm, user_key="u1", auto_compact=False)
    r2 = await runner.run("b", agent, ctx, session_manager=sm, user_key="u1", auto_compact=False)
    assert r1.session_id == r2.session_id  # 续接同一会话
    hist = await sm.get_store(r1.session_id).load()
    assert len(hist) == 4  # 两轮 user+assistant
    assert (await sm.get_meta(r1.session_id)).total_tokens == 10


# ---------------- 联网：真实多轮记忆 ----------------

async def test_runner_real_memory():
    try:
        agent = _make_agent()
    except Exception as e:  # noqa: BLE001
        raise Skip(f"无法创建 agent: {e}")

    runner = AgentRunner()
    ctx = RunContextWrapper(context={})
    sm = SessionManager(db_path=_tmp_db())

    try:
        r1 = await runner.run(
            "记住一个数字：42。只回复“好”。", agent, ctx,
            session_manager=sm, user_key="u1", auto_compact=False,
        )
        r2 = await runner.run(
            "我刚让你记的数字是多少？只回数字。", agent, ctx,
            session_manager=sm, user_key="u1", auto_compact=False,
        )
    except Exception as e:  # noqa: BLE001
        raise Skip(f"真实 provider 调用失败（缺 key/网络）: {type(e).__name__}")

    ans = r2.messages[-1].content[0].text
    assert r1.session_id == r2.session_id
    assert "42" in ans, f"多轮记忆失败: {ans}"


TESTS = [
    test_runner_basic_fake,
    test_runner_session_incremental_write_fake,
    test_runner_session_continuation_fake,
    test_runner_real_memory,
]


if __name__ == "__main__":
    from tests._harness import main
    main(TESTS, "runner")
