"""重试引擎。

借鉴 OpenAI SDK 的 RetryPolicy 和 Hermes 的 jittered_backoff：
- 指数退避 + jitter 防止惊群
- 错误分类驱动重试决策
- 上下文压缩集成（context_overflow 时自动压缩后重试）
- Hook 集成（每次重试触发 on_error hook）
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from loguru import logger

from .errors import ClassifiedError, ErrorKind, classify_error


@dataclass
class RetryConfig:
    """重试配置。"""

    max_retries: int = 3           # 最大重试次数（不含首次调用）
    initial_delay: float = 1.0     # 初始延迟（秒）
    max_delay: float = 30.0        # 最大延迟（秒）
    multiplier: float = 2.0        # 退避倍数
    jitter: bool = True            # 是否添加随机抖动


def compute_delay(attempt: int, config: RetryConfig) -> float:
    """计算指数退避延迟。

    公式: min(initial_delay * multiplier^(attempt-1), max_delay)
    jitter: ±25% 随机抖动
    """
    delay = min(
        config.initial_delay * (config.multiplier ** max(attempt - 1, 0)),
        config.max_delay,
    )
    if config.jitter:
        delay *= random.uniform(0.75, 1.25)
    return delay


# 类型别名
RetryCallback = Callable[[int, float, ClassifiedError], Any]  # (attempt, delay, error)
CompressCallback = Callable[[], Any]  # 无参数，触发上下文压缩


async def retry_with_backoff(
    fn: Callable[[], Any],
    config: Optional[RetryConfig] = None,
    on_retry: Optional[RetryCallback] = None,
    on_error: Optional[RetryCallback] = None,
    context_compress: Optional[CompressCallback] = None,
) -> Any:
    """带指数退避的重试包装器。

    Args:
        fn: 要重试的异步函数（无参数，调用方通过闭包传入参数）
        config: 重试配置，默认 RetryConfig()
        on_retry: 每次重试前的回调 (attempt, delay, classified_error)
        on_error: 每次错误时的回调（包括最后一次不可重试的错误）
        context_compress: 上下文压缩函数，当 should_compress=True 时调用

    Returns:
        fn 的返回值

    Raises:
        最后一次错误（如果所有重试都失败）
    """
    if config is None:
        config = RetryConfig()

    last_error: Optional[Exception] = None
    last_classified: Optional[ClassifiedError] = None

    for attempt in range(config.max_retries + 1):
        try:
            return await fn()
        except Exception as e:
            last_error = e
            classified = classify_error(e)
            last_classified = classified

            # 触发 on_error hook
            if on_error:
                try:
                    result = on_retry(attempt, 0, classified)
                    if asyncio.iscoroutine(result):
                        await result
                except Exception:
                    pass  # hook 错误不影响主流程

            # 不可重试：直接抛出
            if not classified.retryable:
                logger.error(
                    "LLM 调用失败（不可重试，{}）: {}",
                    classified.kind.value,
                    classified.message[:200],
                )
                raise

            # 已达最大重试次数
            if attempt >= config.max_retries:
                logger.error(
                    "LLM 调用失败（重试次数耗尽，{}/{}）: {}",
                    attempt,
                    config.max_retries,
                    classified.message[:200],
                )
                raise

            # 需要压缩上下文
            if classified.should_compress and context_compress:
                logger.info("错误提示需要压缩上下文，尝试压缩后重试...")
                try:
                    result = context_compress()
                    if asyncio.iscoroutine(result):
                        await result
                except Exception as compress_err:
                    logger.warning("上下文压缩失败，跳过: {}", compress_err)

            # 计算延迟
            delay = compute_delay(attempt + 1, config)
            if classified.retry_after:
                delay = max(delay, classified.retry_after)

            logger.warning(
                "LLM 调用失败（{}），{}/{} 次重试，等待 {:.1f}s: {}",
                classified.kind.value,
                attempt + 1,
                config.max_retries,
                delay,
                classified.message[:200],
            )

            # 触发 on_retry 回调
            if on_retry:
                try:
                    result = on_retry(attempt + 1, delay, classified)
                    if asyncio.iscoroutine(result):
                        await result
                except Exception:
                    pass  # hook 错误不影响主流程

            await asyncio.sleep(delay)

    # 不应到达，但作为安全网
    if last_error:
        raise last_error
    raise RuntimeError("重试次数耗尽")
