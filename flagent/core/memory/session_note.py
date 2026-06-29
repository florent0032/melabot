"""Session Memory：后台自动维护当前对话的结构化笔记。

参考 Claude Code 的 SessionMemory 设计：
- 后台运行，不阻塞主对话流
- 定期提取关键信息到结构化 Markdown 文件
- 压缩时可直接用作摘要（Phase 7）
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, List, Optional

from loguru import logger

from flagent.core.configs.schemas import LLMMessage

# 类型别名
LLMCallFn = Callable[[List[dict], str], Awaitable[str]]

# 默认模板
DEFAULT_TEMPLATE = """# 会话笔记

## 当前状态
{current_state}

## 任务描述
{task_spec}

## 涉及文件
{files}

## 工作流程
{workflow}

## 错误和修正
{errors}

## 学到的知识
{learnings}

## 关键结果
{key_results}

## 工作日志
{worklog}
"""

# 提取 prompt
_EXTRACT_PROMPT = """你是一个会话笔记提取器。根据以下对话内容，更新会话笔记。

当前笔记：
{current_note}

最近的对话消息：
{recent_messages}

请用 JSON 格式更新笔记的每个部分。只更新有新信息的部分，保留已有内容。
格式：
{{
  "current_state": "...",
  "task_spec": "...",
  "files": "...",
  "workflow": "...",
  "errors": "...",
  "learnings": "...",
  "key_results": "...",
  "worklog": "..."
}}

每个字段用简洁的要点形式填写，不要太长。如果某个部分没有新信息，保持原样。
"""

# 触发条件阈值默认值
DEFAULT_MIN_TOKENS_TO_INIT = 20000          # 首次提取所需最小 token 数
DEFAULT_MIN_TOKENS_BETWEEN_UPDATE = 1000    # 两次提取间最小 token 增长
DEFAULT_MIN_TOOL_CALLS_BETWEEN_UPDATE = 2  # 两次提取间最小工具调用数


def _estimate_tokens(text: str) -> float:
    """简易 token 估算。"""
    cn = sum(1 for c in text if "一" <= c <= "鿿")
    other = len(text) - cn
    return (cn * 1.0 + other * 0.5) * 1.1


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _messages_to_text(messages: List[LLMMessage], max_chars: int = 8000) -> str:
    """将消息列表转为可读文本（截断到 max_chars）。"""
    lines = []
    total = 0
    for msg in messages:
        role = getattr(msg, "role", "unknown")
        # 提取文本内容
        content = ""
        if hasattr(msg, "content"):
            if isinstance(msg.content, str):
                content = msg.content
            elif isinstance(msg.content, list):
                parts = []
                for block in msg.content:
                    if hasattr(block, "text"):
                        parts.append(block.text)
                    elif isinstance(block, dict) and "text" in block:
                        parts.append(block["text"])
                content = " ".join(parts)

        if not content:
            continue

        line = f"[{role}] {content[:500]}"
        if total + len(line) > max_chars:
            break
        lines.append(line)
        total += len(line)

    return "\n".join(lines)


class SessionNoteTaker:
    """后台会话笔记提取器。

    使用方法：
        note_taker = SessionNoteTaker(session_id, llm_call, data_dir=".data")
        note_taker.on_messages(messages)  # 每轮对话后调用
        await note_taker.try_extract()    # 满足条件时自动提取
    """

    def __init__(
        self,
        session_id: str,
        llm_call: Optional[LLMCallFn] = None,
        data_dir: str = ".data",
        template: str = DEFAULT_TEMPLATE,
        # 触发条件阈值
        min_tokens_to_init: int = DEFAULT_MIN_TOKENS_TO_INIT,
        min_tokens_between_update: int = DEFAULT_MIN_TOKENS_BETWEEN_UPDATE,
        min_tool_calls_between_update: int = DEFAULT_MIN_TOOL_CALLS_BETWEEN_UPDATE,
    ):
        self.session_id = session_id
        self._llm_call = llm_call
        self._template = template

        # 笔记文件路径
        self._note_dir = Path(data_dir) / "session_notes"
        self._note_path = self._note_dir / f"{session_id}.md"

        # 触发阈值
        self._min_tokens_to_init = min_tokens_to_init
        self._min_tokens_between_update = min_tokens_between_update
        self._min_tool_calls_between_update = min_tool_calls_between_update

        # 追踪状态
        self._total_tokens_seen = 0.0
        self._tokens_since_last_update = 0.0
        self._tool_calls_since_last_update = 0
        self._initialized = False
        self._current_note = ""
        self._extracting = False

    def on_messages(self, messages: List[LLMMessage]) -> None:
        """接收新消息，通过文本估算更新内部计数器（用于无真实 usage 的场景，如历史消息）。
        对于有真实 token 用量的步骤，应优先使用 add_usage()。"""
        for msg in messages:
            content = ""
            if hasattr(msg, "content"):
                if isinstance(msg.content, str):
                    content = msg.content
                elif isinstance(msg.content, list):
                    for block in msg.content:
                        if hasattr(block, "text"):
                            content += block.text
                        elif isinstance(block, dict) and "text" in block:
                            content += block["text"]

            tokens = _estimate_tokens(content)
            self._total_tokens_seen += tokens
            self._tokens_since_last_update += tokens

            # 统计工具调用：检查 content 中的 tool_use blocks
            role = getattr(msg, "role", "unknown")
            if role == "assistant" and isinstance(msg.content, list):
                for block in msg.content:
                    btype = getattr(block, "type", None) or (block.get("type") if isinstance(block, dict) else None)
                    if btype == "tool_use":
                        self._tool_calls_since_last_update += 1
            elif role == "tool":
                # tool 消息也算一次工具调用（对应一次工具执行结果）
                self._tool_calls_since_last_update += 1

            if tokens > 0:
                logger.debug(
                    "[SessionNote] msg: role={}, content_len={}, tokens={:.0f}",
                    role, len(content), tokens,
                )

        logger.debug(
            "[SessionNote] on_messages: total={:.0f}, delta={:.0f}, tool_calls={}",
            self._total_tokens_seen,
            self._tokens_since_last_update,
            self._tool_calls_since_last_update,
        )

    def add_usage(self, token_count: int) -> None:
        """直接添加 LLM 返回的真实 token 用量（比 on_messages 估算更准确）。

        在 runner 每步执行后调用，传入 response.usage.total_tokens。
        """
        self._total_tokens_seen += token_count
        self._tokens_since_last_update += token_count
        logger.debug(
            "[SessionNote] add_usage: added={}, total={:.0f}, delta={:.0f}",
            token_count,
            self._total_tokens_seen,
            self._tokens_since_last_update,
        )

    def add_tool_calls(self, count: int) -> None:
        """直接添加实际工具调用次数。"""
        self._tool_calls_since_last_update += count
        logger.debug(
            "[SessionNote] add_tool_calls: added={}, total={}",
            count,
            self._tool_calls_since_last_update,
        )

    def should_extract(self) -> bool:
        """判断是否应该触发提取。"""
        if self._extracting:
            logger.debug("[SessionNote] 正在提取中，跳过")
            return False
        if not self._llm_call:
            logger.debug("[SessionNote] 无 LLM 调用函数，跳过")
            return False

        if not self._initialized:
            should = self._total_tokens_seen >= self._min_tokens_to_init
            logger.debug(
                "[SessionNote] 首次检查: total_tokens={:.0f} / {}, should={}",
                self._total_tokens_seen, self._min_tokens_to_init, should,
            )
            return should

        should = (
            self._tokens_since_last_update >= self._min_tokens_between_update
            and self._tool_calls_since_last_update >= self._min_tool_calls_between_update
        )
        logger.debug(
            "[SessionNote] 更新检查: delta_tokens={:.0f}/{}, tool_calls={}/{}, should={}",
            self._tokens_since_last_update, self._min_tokens_between_update,
            self._tool_calls_since_last_update, self._min_tool_calls_between_update,
            should,
        )
        return should

    async def try_extract(self, messages: Optional[List[LLMMessage]] = None) -> bool:
        """如果满足条件，后台提取笔记。返回是否触发了提取。"""
        if not self.should_extract():
            return False

        logger.info("[SessionNote] 触发提取，启动后台任务 session_id={}", self.session_id)
        self._extracting = True
        try:
            # 在后台运行，不阻塞主线程
            asyncio.create_task(self._do_extract(messages or []))
            return True
        except Exception as e:
            logger.warning("[SessionNote] 启动提取任务失败: {}", e)
            self._extracting = False
            return False

    async def _do_extract(self, messages: List[LLMMessage]) -> None:
        """实际的提取逻辑。"""
        try:
            logger.info("[SessionNote] 开始提取 session_id={}", self.session_id)

            # 加载已有笔记
            self._current_note = self._load_note()

            # 准备最近消息文本
            recent_text = _messages_to_text(messages[-20:])  # 最近 20 条
            logger.debug("[SessionNote] 最近消息长度: {} chars", len(recent_text))

            # 调用 LLM 提取
            prompt = _EXTRACT_PROMPT.format(
                current_note=self._current_note or "(无)",
                recent_messages=recent_text or "(无消息)",
            )

            response = await self._llm_call(
                [{"role": "user", "content": prompt}],
                "",  # 用默认模型
            )

            # 解析 JSON 响应
            updates = self._parse_response(response)
            if updates:
                self._apply_updates(updates)
                self._save_note()
                logger.info("[SessionNote] 笔记已保存: {}", self._note_path)
            else:
                logger.warning("[SessionNote] LLM 响应解析失败，未更新笔记")

            # 重置计数器
            self._initialized = True
            self._tokens_since_last_update = 0
            self._tool_calls_since_last_update = 0

        except Exception as e:
            logger.warning("[SessionNote] 提取异常: {}", e)
        finally:
            self._extracting = False

    def _parse_response(self, response: str) -> Optional[dict]:
        """解析 LLM 的 JSON 响应。"""
        text = response.strip()
        # 提取 JSON 部分
        if "```" in text:
            parts = text.split("```")
            for part in parts:
                part = part.strip()
                if part.startswith("json"):
                    part = part[4:].strip()
                try:
                    return json.loads(part)
                except json.JSONDecodeError:
                    continue
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return None

    def _apply_updates(self, updates: dict) -> None:
        """将更新应用到当前笔记。"""
        self._current_note = self._template.format(
            current_state=updates.get("current_state", ""),
            task_spec=updates.get("task_spec", ""),
            files=updates.get("files", ""),
            workflow=updates.get("workflow", ""),
            errors=updates.get("errors", ""),
            learnings=updates.get("learnings", ""),
            key_results=updates.get("key_results", ""),
            worklog=updates.get("worklog", ""),
        )

    def _load_note(self) -> str:
        """从文件加载已有笔记。"""
        try:
            if self._note_path.exists():
                return self._note_path.read_text(encoding="utf-8")
        except Exception:
            pass
        return ""

    def _save_note(self) -> None:
        """保存笔记到文件。"""
        try:
            self._note_dir.mkdir(parents=True, exist_ok=True)
            self._note_path.write_text(self._current_note, encoding="utf-8")
        except Exception as e:
            logger.warning("Failed to save session note: {}", e)

    def get_note(self) -> str:
        """获取当前笔记内容。"""
        if not self._current_note:
            self._current_note = self._load_note()
        return self._current_note

    def get_note_path(self) -> str:
        """获取笔记文件路径。"""
        return str(self._note_path)
