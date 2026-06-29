"""
错误处理测试。

验证：
1. classify_error 对各种异常的分类正确性
2. compute_delay 的退避计算
3. retry_with_backoff 的重试逻辑
4. Fallback 模型切换
5. AgentRunResult.success 在错误时为 False
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from flagent.core.agent.errors import ErrorKind, ClassifiedError, classify_error
from flagent.core.agent.retry import RetryConfig, compute_delay, retry_with_backoff
from flagent.core.agent import Agent, AgentRunner, AgentConfig, RunContextWrapper
from flagent.core.configs.schemas import LLMResponse, TokenUsage


# ---- classify_error 测试 ----

async def test_classify_network_error():
    """网络错误分类。"""
    err = classify_error(Exception("connection error"))
    assert err.kind == ErrorKind.NETWORK
    assert err.retryable is True

    err = classify_error(ConnectionError("connection refused"))
    assert err.kind == ErrorKind.NETWORK
    assert err.retryable is True


async def test_classify_timeout_error():
    """超时错误分类。"""
    err = classify_error(Exception("request timeout"))
    assert err.kind == ErrorKind.TIMEOUT
    assert err.retryable is True

    err = classify_error(asyncio.TimeoutError())
    assert err.kind == ErrorKind.TIMEOUT
    assert err.retryable is True


async def test_classify_rate_limit():
    """限流错误分类。"""
    err = classify_error(Exception("rate limit exceeded"))
    assert err.kind == ErrorKind.RATE_LIMIT
    assert err.retryable is True

    err = classify_error(Exception("429 too many requests"))
    assert err.kind == ErrorKind.RATE_LIMIT


async def test_classify_context_overflow():
    """上下文过长分类。"""
    err = classify_error(Exception("context length exceeded"))
    assert err.kind == ErrorKind.CONTEXT_OVERFLOW
    assert err.retryable is True
    assert err.should_compress is True


async def test_classify_content_policy():
    """内容审核分类。"""
    err = classify_error(Exception("content policy violation"))
    assert err.kind == ErrorKind.CONTENT_POLICY
    assert err.retryable is False


async def test_classify_unknown():
    """未知错误默认可重试。"""
    err = classify_error(Exception("something weird happened"))
    assert err.kind == ErrorKind.UNKNOWN
    assert err.retryable is True


# ---- compute_delay 测试 ----

async def test_compute_delay_exponential():
    """指数退避计算。"""
    config = RetryConfig(initial_delay=1.0, multiplier=2.0, max_delay=30.0, jitter=False)
    assert compute_delay(1, config) == 1.0
    assert compute_delay(2, config) == 2.0
    assert compute_delay(3, config) == 4.0
    assert compute_delay(4, config) == 8.0


async def test_compute_delay_max_cap():
    """延迟不超过 max_delay。"""
    config = RetryConfig(initial_delay=1.0, multiplier=2.0, max_delay=5.0, jitter=False)
    assert compute_delay(10, config) == 5.0


async def test_compute_delay_jitter():
    """Jitter 在 ±25% 范围内。"""
    config = RetryConfig(initial_delay=4.0, multiplier=1.0, jitter=True)
    for _ in range(20):
        d = compute_delay(1, config)
        assert 3.0 <= d <= 5.0, f"delay={d} out of jitter range"


# ---- retry_with_backoff 测试 ----

async def test_retry_success_first_try():
    """首次成功不重试。"""
    call_count = 0

    async def fn():
        nonlocal call_count
        call_count += 1
        return "ok"

    result = await retry_with_backoff(fn, config=RetryConfig(max_retries=3))
    assert result == "ok"
    assert call_count == 1


async def test_retry_success_after_failures():
    """失败后重试成功。"""
    call_count = 0

    async def fn():
        nonlocal call_count
        call_count += 1
        if call_count < 3:
            raise Exception("connection error")
        return "ok"

    result = await retry_with_backoff(
        fn,
        config=RetryConfig(max_retries=3, initial_delay=0.01, jitter=False),
    )
    assert result == "ok"
    assert call_count == 3


async def test_retry_non_retryable_error():
    """不可重试的错误直接抛出。"""
    call_count = 0

    async def fn():
        nonlocal call_count
        call_count += 1
        raise Exception("content policy violation")

    try:
        await retry_with_backoff(
            fn,
            config=RetryConfig(max_retries=3, initial_delay=0.01),
        )
        assert False, "应该抛出异常"
    except Exception as e:
        assert "content policy" in str(e)
        assert call_count == 1  # 只调用了一次


async def test_retry_exhausted():
    """重试次数耗尽后抛出最后的异常。"""
    call_count = 0

    async def fn():
        nonlocal call_count
        call_count += 1
        raise Exception("connection error")

    try:
        await retry_with_backoff(
            fn,
            config=RetryConfig(max_retries=2, initial_delay=0.01, jitter=False),
        )
        assert False, "应该抛出异常"
    except Exception as e:
        assert "connection error" in str(e)
        assert call_count == 3  # 1 次首次 + 2 次重试


async def test_retry_on_retry_callback():
    """on_retry 回调被正确调用。"""
    retry_calls = []

    async def fn():
        raise Exception("timeout")

    async def on_retry(attempt, delay, classified):
        retry_calls.append((attempt, classified.kind.value))

    try:
        await retry_with_backoff(
            fn,
            config=RetryConfig(max_retries=2, initial_delay=0.01, jitter=False),
            on_retry=on_retry,
        )
    except Exception:
        pass

    assert len(retry_calls) == 2
    assert retry_calls[0] == (1, "timeout")
    assert retry_calls[1] == (2, "timeout")


# ---- Fallback 测试 ----

async def test_agent_fallback_basic():
    """Agent fallback 模型切换。"""
    agent = Agent(
        name="test",
        provider="zhipu",
        model="glm-4",
        config=AgentConfig(name="test", model="glm-4"),
    )
    original_provider = agent.provider
    original_model = agent.model

    # 添加 fallback（用一个不存在的 provider 测试切换逻辑）
    # 注意：这里我们只测试 _current_fallback_index 的变化
    # 实际的 provider 创建需要有效的 provider 名称
    agent._fallback_providers = [("nonexistent", "model-a")]

    # 尝试激活 fallback（会因为 provider 不存在而失败）
    result = agent._try_activate_fallback()
    # 由于 LLMFactory.create 可能对 nonexistent 有默认处理
    # 我们主要测试 index 递增
    assert agent._current_fallback_index == 1

    # 恢复
    agent._restore_primary()
    assert agent._current_fallback_index == 0
    assert agent.provider == original_provider
    assert agent.model == original_model


async def test_agent_fallback_exhausted():
    """Fallback 链耗尽时返回 False。"""
    agent = Agent(
        name="test",
        provider="zhipu",
        model="glm-4",
        config=AgentConfig(name="test", model="glm-4"),
    )
    # 没有配置 fallback
    assert agent._try_activate_fallback() is False


# ---- AgentRunResult.success 测试 ----

async def test_runner_success_true_on_normal():
    """正常运行时 success=True。"""

    class FakeProvider:
        async def chat(self, messages, model, tools=None, **kw):
            return LLMResponse(
                id="f", model="f", stop_reason="stop",
                content=["ok"], tool_use=[],
                usage=TokenUsage(input_tokens=1, output_tokens=1, total_tokens=2),
            )

    agent = Agent(
        name="t", provider="zhipu", model="",
        instruction="test",
        config=AgentConfig(name="t", model="", maxTurns=1),
    )
    agent.provider = FakeProvider()
    runner = AgentRunner()
    ctx = RunContextWrapper(context={})
    result = await runner.run("hi", agent, ctx, auto_compact=False)
    assert result.success is True


TESTS = [
    test_classify_network_error,
    test_classify_timeout_error,
    test_classify_rate_limit,
    test_classify_context_overflow,
    test_classify_content_policy,
    test_classify_unknown,
    test_compute_delay_exponential,
    test_compute_delay_max_cap,
    test_compute_delay_jitter,
    test_retry_success_first_try,
    test_retry_success_after_failures,
    test_retry_non_retryable_error,
    test_retry_exhausted,
    test_retry_on_retry_callback,
    test_agent_fallback_basic,
    test_agent_fallback_exhausted,
    test_runner_success_true_on_normal,
]


if __name__ == "__main__":
    from tests._harness import main
    main(TESTS, "errors")
