"""错误分类体系。

借鉴 Hermes Agent 的 error_classifier 和 OpenAI SDK 的 RetryPolicy：
- 错误分类驱动恢复策略（重试/压缩/fallback）
- 模式匹配 + HTTP 状态码 + 异常类型三层分类
- 分类结果携带恢复建议（retryable/should_compress/should_fallback）
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from enum import Enum
from typing import Optional


class ErrorKind(Enum):
    """LLM 调用错误分类。"""

    NETWORK = "network"                 # 网络连接错误
    TIMEOUT = "timeout"                 # 请求超时
    RATE_LIMIT = "rate_limit"           # 429 限流
    AUTH = "auth"                       # 401/403 认证失败
    BILLING = "billing"                 # 402 额度耗尽
    MODEL_NOT_FOUND = "model_not_found" # 404 模型不存在
    SERVER_ERROR = "server_error"       # 500/502/503 服务端错误
    CONTEXT_OVERFLOW = "context_overflow"  # 上下文过长
    CONTENT_POLICY = "content_policy"   # 内容审核拦截
    MODEL_ERROR = "model_error"         # 模型行为错误
    UNKNOWN = "unknown"                 # 未知错误


@dataclass
class ClassifiedError:
    """分类后的错误信息，携带恢复建议。"""

    kind: ErrorKind
    message: str
    original: Exception
    retryable: bool = False           # 是否可重试
    should_compress: bool = False     # 是否应压缩上下文后重试
    should_fallback: bool = False     # 是否应切换 fallback 模型
    status_code: Optional[int] = None
    retry_after: Optional[float] = None  # 服务器建议的重试等待秒数


# ---------------------------------------------------------------------------
# 消息模式匹配表
# ---------------------------------------------------------------------------

_NETWORK_PATTERNS = [
    "connection error", "network error", "socket hang up",
    "connection closed", "connection refused", "name resolution",
    "econnrefused", "econnreset", "enotfound", "ehostunreach",
    "connection reset", "broken pipe", "connection aborted",
]

_TIMEOUT_PATTERNS = [
    "timeout", "timed out", "deadline exceeded",
    "etimedout", "request timeout", "read timeout",
    "connect timeout",
]

_RATE_LIMIT_PATTERNS = [
    "rate limit", "too many requests", "429",
    "quota exceeded", "requests per minute",
    "rate_limit_exceeded", "requests per",
]

_CONTEXT_OVERFLOW_PATTERNS = [
    "context length", "context window", "maximum context",
    "token limit", "too long", "context_length_exceeded",
    "maximum token", "max_tokens", "context_length",
    "reduce the length",
]

_CONTENT_POLICY_PATTERNS = [
    "content policy", "safety", "blocked", "filtered",
    "moderation", "harmful", "inappropriate",
    "content_filter", "content moderation",
]


def _match_any(text: str, patterns: list[str]) -> bool:
    """检查文本是否匹配任一模式。"""
    return any(p in text for p in patterns)


def _extract_status_code(error: Exception) -> Optional[int]:
    """从异常中提取 HTTP 状态码。"""
    # httpx / OpenAI SDK 风格
    for attr in ("status_code", "status", "code"):
        val = getattr(error, attr, None)
        if isinstance(val, int) and 100 <= val < 600:
            return val
    # 从消息中提取
    msg = str(error)
    m = re.search(r"\b(4\d{2}|5\d{2})\b", msg)
    if m:
        return int(m.group(1))
    return None


def _extract_retry_after(error: Exception) -> Optional[float]:
    """从异常中提取 retry-after 头。"""
    # httpx 风格
    headers = getattr(error, "headers", None) or getattr(error, "response", None)
    if headers and hasattr(headers, "get"):
        val = headers.get("retry-after") or headers.get("retry-after-ms")
        if val:
            try:
                return float(val)
            except (ValueError, TypeError):
                pass
    # 从消息中提取 "retry after N seconds"
    msg = str(error).lower()
    m = re.search(r"retry(?:\s+after)?\s+(\d+(?:\.\d+)?)\s*s", msg)
    if m:
        return float(m.group(1))
    return None


# ---------------------------------------------------------------------------
# 分类器主入口
# ---------------------------------------------------------------------------

def classify_error(error: Exception) -> ClassifiedError:
    """将异常分类为 ClassifiedError。

    分类优先级：
    1. HTTP 状态码（如果可提取）
    2. 错误消息模式匹配
    3. 异常类型
    4. 默认 unknown（可重试）
    """
    msg = str(error).lower()
    original_msg = str(error)

    # 提取 HTTP 状态码
    status_code = _extract_status_code(error)

    # --- 1. 按状态码分类 ---
    if status_code:
        if status_code == 429:
            return ClassifiedError(
                kind=ErrorKind.RATE_LIMIT,
                message=original_msg,
                original=error,
                retryable=True,
                retry_after=_extract_retry_after(error),
                status_code=status_code,
            )
        if status_code in (401, 403):
            return ClassifiedError(
                kind=ErrorKind.AUTH,
                message=original_msg,
                original=error,
                retryable=False,
                status_code=status_code,
            )
        if status_code == 402:
            return ClassifiedError(
                kind=ErrorKind.BILLING,
                message=original_msg,
                original=error,
                retryable=False,
                should_fallback=True,
                status_code=status_code,
            )
        if status_code == 404:
            return ClassifiedError(
                kind=ErrorKind.MODEL_NOT_FOUND,
                message=original_msg,
                original=error,
                retryable=False,
                should_fallback=True,
                status_code=status_code,
            )
        if status_code == 413:
            return ClassifiedError(
                kind=ErrorKind.CONTEXT_OVERFLOW,
                message=original_msg,
                original=error,
                retryable=True,
                should_compress=True,
                status_code=status_code,
            )
        if status_code in (500, 502, 503):
            return ClassifiedError(
                kind=ErrorKind.SERVER_ERROR,
                message=original_msg,
                original=error,
                retryable=True,
                status_code=status_code,
            )

    # --- 2. 按消息模式分类 ---
    if _match_any(msg, _CONTEXT_OVERFLOW_PATTERNS):
        return ClassifiedError(
            kind=ErrorKind.CONTEXT_OVERFLOW,
            message=original_msg,
            original=error,
            retryable=True,
            should_compress=True,
        )
    if _match_any(msg, _CONTENT_POLICY_PATTERNS):
        return ClassifiedError(
            kind=ErrorKind.CONTENT_POLICY,
            message=original_msg,
            original=error,
            retryable=False,
        )
    if _match_any(msg, _RATE_LIMIT_PATTERNS):
        return ClassifiedError(
            kind=ErrorKind.RATE_LIMIT,
            message=original_msg,
            original=error,
            retryable=True,
            retry_after=_extract_retry_after(error),
        )
    if _match_any(msg, _NETWORK_PATTERNS):
        return ClassifiedError(
            kind=ErrorKind.NETWORK,
            message=original_msg,
            original=error,
            retryable=True,
        )
    if _match_any(msg, _TIMEOUT_PATTERNS):
        return ClassifiedError(
            kind=ErrorKind.TIMEOUT,
            message=original_msg,
            original=error,
            retryable=True,
        )

    # --- 3. 按异常类型分类 ---
    if isinstance(error, (TimeoutError, asyncio.TimeoutError)):
        return ClassifiedError(
            kind=ErrorKind.TIMEOUT,
            message=original_msg,
            original=error,
            retryable=True,
        )
    if isinstance(error, ConnectionError):
        return ClassifiedError(
            kind=ErrorKind.NETWORK,
            message=original_msg,
            original=error,
            retryable=True,
        )
    if isinstance(error, MemoryError):
        return ClassifiedError(
            kind=ErrorKind.CONTEXT_OVERFLOW,
            message=original_msg,
            original=error,
            retryable=True,
            should_compress=True,
        )

    # --- 4. 默认：未知错误，可重试 ---
    return ClassifiedError(
        kind=ErrorKind.UNKNOWN,
        message=original_msg,
        original=error,
        retryable=True,
    )
