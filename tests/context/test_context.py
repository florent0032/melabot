"""
轮内上下文压缩管线测试（无需网络，用 FakeProvider）。

覆盖：
- 低于软阈值不压缩
- 工具结果压缩：keep/compress/drop + 保护最近 + 维持 tool 配对
- 中间摘要：护头护尾
- 截断兜底
- tool_use/tool_result 配对完整性
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from flagent.core.context import ContextManager, MessageCompressor, MiddleSummaryCompressor
from flagent.core.context.truncator import ContextTruncator
from flagent.core.agent.run_context import RunContextWrapper
from flagent.core.configs.schemas import (
    UserMessage,
    AssistantMessage,
    SystemMessage,
    ToolMessage,
    TextBlock,
    LLMResponse,
    TokenUsage,
)
from flagent.core.configs.schemas.tool import ToolUseBlock, ToolResultBlock


class FakeAgent:
    """假 agent：provider.chat 返回可控文本。"""

    def __init__(self, reply: str):
        self.model = "fake"
        self.provider = self
        self._reply = reply
        self.calls = 0

    async def chat(self, messages, model, tools=None, **kwargs):
        self.calls += 1
        return LLMResponse(
            id="x", model="fake", stop_reason="stop",
            content=[self._reply], tool_use=[],
            usage=TokenUsage(input_tokens=5, output_tokens=5, total_tokens=10),
        )


def _ctx(threshold: int) -> RunContextWrapper:
    return RunContextWrapper(context={}, context_threshold=threshold)


def _convo_with_tools(n_tools: int):
    """构造 system + 首轮 + n 个工具往返 的对话。"""
    msgs = [
        SystemMessage(content=[TextBlock(text="你是助手")]),
        UserMessage(content=[TextBlock(text="开始任务")]),
        AssistantMessage(content=[TextBlock(text="好的")], tool_calls=[]),
    ]
    for i in range(n_tools):
        msgs.append(AssistantMessage(
            content=[TextBlock(text=f"调用{i}")],
            tool_calls=[ToolUseBlock(id=f"t{i}", name="search", input={"q": i})],
        ))
        msgs.append(ToolMessage(content=[ToolResultBlock(
            name="search", tool_call_id=f"t{i}", content="很长的工具结果" * 50,
        )]))
    return msgs


# ---------------- 不压缩 ----------------

async def test_no_compress_below_threshold():
    agent = FakeAgent("不该被调用")
    cm = ContextManager(agent, _ctx(threshold=100000))
    msgs = _convo_with_tools(2)
    out = await cm.process(msgs)
    assert out is msgs  # 原样返回
    assert agent.calls == 0  # 没调 LLM


# ---------------- 工具结果压缩 ----------------

async def test_tool_result_compression_decisions():
    # LLM 返回：t0 丢弃(3)、t1 压缩(2)、t2 保留(1)
    decisions = {
        "t0": {"case": "3", "content": ""},
        "t1": {"case": "2", "content": "压缩后的简短内容"},
        "t2": {"case": "1", "content": ""},
    }
    agent = FakeAgent(json.dumps(decisions, ensure_ascii=False))
    ctx = _ctx(threshold=1000)
    comp = MessageCompressor(agent, ctx, protect_recent=1)  # 保护最近1条(t3)
    msgs = _convo_with_tools(4)  # t0..t3
    out = await comp.compress(msgs)

    # 取出各 tool_result
    results = {b.tool_call_id: b for m in out if isinstance(m, ToolMessage) for b in m.content}
    assert "压缩后" in results["t1"].content  # CASE2
    assert results["t0"].content == "[工具结果已省略以节省上下文]"  # CASE3 占位
    assert "很长的工具结果" in results["t2"].content  # CASE1 保留
    assert "很长的工具结果" in results["t3"].content  # 受保护，未送 LLM


async def test_tool_compression_keeps_pairing():
    """压缩后每个 tool_result 仍有配对的 tool_use。"""
    agent = FakeAgent(json.dumps({"t0": {"case": "3", "content": ""}}))
    comp = MessageCompressor(agent, _ctx(1000), protect_recent=0)
    msgs = _convo_with_tools(2)
    out = await comp.compress(msgs)
    out = ContextTruncator().fix_tool_pairs(out)
    call_ids = {tc.id for m in out if isinstance(m, AssistantMessage) for tc in m.tool_calls}
    result_ids = {b.tool_call_id for m in out if isinstance(m, ToolMessage) for b in m.content}
    assert result_ids <= call_ids  # 每个 result 都有配对 call


async def test_tool_compression_bad_json_skips():
    """LLM 返回非 JSON 时跳过该步，原样返回。"""
    agent = FakeAgent("我无法理解这个请求")
    comp = MessageCompressor(agent, _ctx(1000), protect_recent=1)
    msgs = _convo_with_tools(3)
    out = await comp.compress(msgs)
    # 内容未变
    for m in out:
        if isinstance(m, ToolMessage):
            assert "很长的工具结果" in m.content[0].content


# ---------------- 中间摘要 ----------------

async def test_middle_summary_protects_head_tail():
    agent = FakeAgent("【任务进展】做了一些事")
    comp = MiddleSummaryCompressor(agent, _ctx(1000), tail_keep_turns=2)
    msgs = _convo_with_tools(8)  # 远超 头1+尾2
    out = await comp.compress(msgs)

    # system 仍在最前
    assert isinstance(out[0], SystemMessage) and out[0].content[0].text == "你是助手"
    # 出现一条摘要 SystemMessage
    summaries = [m for m in out if isinstance(m, SystemMessage) and "中间历史摘要" in m.content[0].text]
    assert len(summaries) == 1
    # 压缩后更短
    assert len(out) < len(msgs)


async def test_middle_summary_skips_when_short():
    agent = FakeAgent("摘要")
    comp = MiddleSummaryCompressor(agent, _ctx(1000), tail_keep_turns=4)
    msgs = _convo_with_tools(2)  # 不够长
    out = await comp.compress(msgs)
    assert out is msgs
    assert agent.calls == 0


# ---------------- 截断器 ----------------

async def test_truncator_fix_tool_pairs():
    """孤立的 tool_result（无配对 call）应被丢弃。"""
    t = ContextTruncator()
    msgs = [
        SystemMessage(content=[TextBlock(text="s")]),
        ToolMessage(content=[ToolResultBlock(name="x", tool_call_id="orphan", content="孤儿")]),
        UserMessage(content=[TextBlock(text="hi")]),
    ]
    out = t.fix_tool_pairs(msgs)
    assert not any(isinstance(m, ToolMessage) for m in out)  # 孤儿被丢


# ---------------- 全管线 ----------------

async def test_full_pipeline_reduces_tokens():
    agent = FakeAgent(json.dumps({f"t{i}": {"case": "3", "content": ""} for i in range(20)}))
    cm = ContextManager(agent, _ctx(threshold=500))  # 低阈值，必触发
    msgs = _convo_with_tools(10)
    before = cm.estimate_tokens(msgs)
    out = await cm.process(msgs)
    after = cm.estimate_tokens(out)
    assert after < before, f"压缩后 token 应下降: {before} -> {after}"
    # tool 链仍完整
    out = ContextTruncator().fix_tool_pairs(out)
    result_ids = {b.tool_call_id for m in out if isinstance(m, ToolMessage) for b in m.content}
    call_ids = {tc.id for m in out if isinstance(m, AssistantMessage) for tc in m.tool_calls}
    assert result_ids <= call_ids


TESTS = [
    test_no_compress_below_threshold,
    test_tool_result_compression_decisions,
    test_tool_compression_keeps_pairing,
    test_tool_compression_bad_json_skips,
    test_middle_summary_protects_head_tail,
    test_middle_summary_skips_when_short,
    test_truncator_fix_tool_pairs,
    test_full_pipeline_reduces_tokens,
]


if __name__ == "__main__":
    from tests._harness import main
    main(TESTS, "context")
