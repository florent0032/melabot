from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import threading
from dataclasses import asdict, is_dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, ClassVar, Generic, TypeVar
from uuid import UUID

from pydantic import BaseModel

from .session import BaseSession, CompactionStrategy
from .message_serializer import MessageSerializer

TItem = TypeVar("TItem")


_TABLE_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


def _validate_table_name(name: str) -> str:
    """
    SQLite 表名不能用 ? 参数绑定，所以必须手动校验。
    只允许普通标识符，避免 SQL 注入。
    """
    if not _TABLE_NAME_RE.match(name):
        raise ValueError(f"Invalid table name: {name}")
    return name


class SQLiteSessionStore(BaseSession[TItem], Generic[TItem]):
    """
    SQLite 版 Agent Session 存储。

    设计原则：
    - 一个 SQLiteSessionStore 实例对应一个 session_id
    - 对外接口与 BaseSession 对齐
    - insert/load/delete_last/clear 都不再额外接收 session_id
    - session_id 存在 self.session_id 中

    适合用在：
    - Agent 多轮对话历史
    - 工具调用记录
    - summary item
    - prompt 历史窗口
    """

    _locks: ClassVar[dict[str, threading.RLock]] = {}
    _lock_guard: ClassVar[threading.Lock] = threading.Lock()

    def __init__(
        self,
        session_id: str,
        db_path: str | Path = ":memory:",
        messages_table: str = "messages",
    ) -> None:
        super().__init__(session_id=session_id)

        self.db_path = str(db_path)
        self.messages_table = _validate_table_name(messages_table)

        self._local = threading.local()
        self._closed = False

        self._lock = self._get_lock(self.db_path)

        self._init_db()

    # =====================
    # lock
    # =====================

    @classmethod
    def _get_lock(cls, key: str) -> threading.RLock:
        with cls._lock_guard:
            if key not in cls._locks:
                cls._locks[key] = threading.RLock()
            return cls._locks[key]

    # =====================
    # connection
    # =====================

    def _conn(self) -> sqlite3.Connection:
        if self._closed:
            raise RuntimeError("SQLiteSessionStore is closed")

        if not hasattr(self._local, "conn"):
            conn = sqlite3.connect(
                self.db_path,
                check_same_thread=False,
            )
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = conn

        return self._local.conn

    # =====================
    # schema
    # =====================

    def _init_db(self) -> None:
        with self._lock:
            conn = self._conn()

            conn.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {self.messages_table} (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT,
                    item_type TEXT NOT NULL DEFAULT 'message',
                    tool_call_id TEXT,
                    tool_name TEXT,
                    active INTEGER NOT NULL DEFAULT 1,
                    data TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )

            # 旧库迁移：早期 messages 表没有 tool_call_id/tool_name/active 列，
            # 这里幂等补列，避免老的 test.db 直接报错。
            self._ensure_column(conn, "tool_call_id", "TEXT")
            self._ensure_column(conn, "tool_name", "TEXT")
            self._ensure_column(conn, "active", "INTEGER NOT NULL DEFAULT 1")

            conn.execute(
                f"""
                CREATE INDEX IF NOT EXISTS idx_{self.messages_table}_session_id_id
                ON {self.messages_table} (session_id, id)
                """
            )

            conn.execute(
                f"""
                CREATE INDEX IF NOT EXISTS idx_{self.messages_table}_session_id_type
                ON {self.messages_table} (session_id, item_type)
                """
            )

            conn.commit()

    def _ensure_column(
        self,
        conn: sqlite3.Connection,
        column: str,
        ddl_type: str,
    ) -> None:
        cursor = conn.execute(f"PRAGMA table_info({self.messages_table})")
        existing = {row[1] for row in cursor.fetchall()}
        if column not in existing:
            conn.execute(
                f"ALTER TABLE {self.messages_table} ADD COLUMN {column} {ddl_type}"
            )

    # =====================
    # serialization
    # =====================

    def _json_default(self, obj: Any) -> Any:
        """
        处理 json.dumps 默认不支持的类型。
        """
        if is_dataclass(obj):
            return asdict(obj)

        if isinstance(obj, Path):
            return str(obj)

        if isinstance(obj, UUID):
            return str(obj)

        if isinstance(obj, datetime):
            return obj.isoformat()

        return str(obj)

    def _serialize(self, item: TItem) -> str:
        # 中立 message schema（pydantic）走 MessageSerializer：
        # 它会带上 __message_type__ 标记，load 时能精确还原成对应的 Message 类，
        # 而不是退化成普通 dict。其它类型仍走通用 json。
        if isinstance(item, BaseModel):
            return MessageSerializer.dumps(item)

        return json.dumps(
            item,
            ensure_ascii=False,
            default=self._json_default,
        )

    def _deserialize(self, data: str) -> TItem:
        obj = json.loads(data)

        # MessageSerializer 写入的数据带 __message_type__，
        # 还原成 pydantic Message；其它数据按普通 dict 返回。
        if isinstance(obj, dict) and "__message_type__" in obj:
            return MessageSerializer.loads(data)

        return obj

    def _extract_role(self, item: TItem) -> str | None:
        """
        尝试从 item 中提取 role。
        支持：
        - dict item: {"role": "..."}
        - object item: item.role
        """
        if isinstance(item, dict):
            role = item.get("role")
            return str(role) if role is not None else None

        role = getattr(item, "role", None)
        return str(role) if role is not None else None

    def _extract_item_type(self, item: TItem) -> str:
        """
        尝试从 item 中提取 item_type。
        如果没有，就默认 message。
        """
        if isinstance(item, dict):
            item_type = item.get("item_type") or item.get("type")
            return str(item_type) if item_type is not None else "message"

        item_type = getattr(item, "item_type", None) or getattr(item, "type", None)
        return str(item_type) if item_type is not None else "message"

    def _extract_tool_fields(self, item: TItem) -> tuple[str | None, str | None]:
        """
        从 message 中提取 (tool_call_id, tool_name)，提成独立列方便按工具查询/审计。
        - AssistantMessage：取第一个 tool_call 的 id / name
        - ToolMessage：取第一个 tool_result 的 tool_call_id / name
        - dict：尽力从常见字段里取
        其它情况返回 (None, None)。
        """
        # pydantic message
        tool_calls = getattr(item, "tool_calls", None)
        if tool_calls:
            first = tool_calls[0]
            return (
                str(getattr(first, "id", "")) or None,
                getattr(first, "name", None),
            )

        content = getattr(item, "content", None)
        if isinstance(content, list) and content:
            first = content[0]
            tcid = getattr(first, "tool_call_id", None)
            if tcid:
                return (str(tcid) or None, getattr(first, "name", None))

        # dict 兼容
        if isinstance(item, dict):
            tcid = item.get("tool_call_id")
            tname = item.get("tool_name") or item.get("name")
            if tcid or tname:
                return (str(tcid) if tcid else None, str(tname) if tname else None)

        return (None, None)

    # =====================
    # BaseSession required methods
    # =====================

    async def load(self, include_inactive: bool = False) -> list[TItem]:
        """
        加载当前 session 的历史。
        默认只返回 active=1 的消息（软删/压缩后的旧消息被排除）；
        include_inactive=True 时返回全部（审计用）。
        """

        active_clause = "" if include_inactive else "AND active = 1"

        def _run() -> list[TItem]:
            with self._lock:
                conn = self._conn()
                cursor = conn.execute(
                    f"""
                    SELECT data
                    FROM {self.messages_table}
                    WHERE session_id = ?
                    {active_clause}
                    ORDER BY
                        CASE WHEN item_type = 'summary' THEN 0 ELSE 1 END,
                        id ASC
                    """,
                    (self.session_id,),
                )
                rows = cursor.fetchall()
                return [self._deserialize(row[0]) for row in rows]

        return await asyncio.to_thread(_run)

    async def insert(self, item: TItem, item_type_override: str | None = None) -> None:
        """
        给当前 session 追加一条记录。
        item_type_override：强制指定 item_type 列（如 "summary"），
        不影响 data 里序列化的真实消息内容。
        """

        item = await self.on_before_add(item)

        role = self._extract_role(item)
        item_type = item_type_override or self._extract_item_type(item)
        tool_call_id, tool_name = self._extract_tool_fields(item)
        data = self._serialize(item)

        def _run() -> None:
            with self._lock:
                conn = self._conn()
                conn.execute(
                    f"""
                    INSERT INTO {self.messages_table}
                    (session_id, role, item_type, tool_call_id, tool_name, data)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self.session_id,
                        role,
                        item_type,
                        tool_call_id,
                        tool_name,
                        data,
                    ),
                )
                conn.commit()

        await asyncio.to_thread(_run)
        await self.on_after_add(item)

    async def insert_batch(self, items: list[TItem]) -> None:
        """
        给当前 session 批量追加记录。
        会执行 on_before_add / on_after_add。
        """

        processed_items: list[TItem] = []

        for item in items:
            processed_items.append(await self.on_before_add(item))

        rows = []
        for item in processed_items:
            tool_call_id, tool_name = self._extract_tool_fields(item)
            rows.append(
                (
                    self.session_id,
                    self._extract_role(item),
                    self._extract_item_type(item),
                    tool_call_id,
                    tool_name,
                    self._serialize(item),
                )
            )

        def _run() -> None:
            with self._lock:
                conn = self._conn()
                conn.executemany(
                    f"""
                    INSERT INTO {self.messages_table}
                    (session_id, role, item_type, tool_call_id, tool_name, data)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
                conn.commit()

        await asyncio.to_thread(_run)

        for item in processed_items:
            await self.on_after_add(item)

    async def delete_last(self) -> TItem | None:
        """
        删除当前 session 的最后一条记录，并返回被删除的 item。
        """

        def _run() -> TItem | None:
            with self._lock:
                conn = self._conn()

                cursor = conn.execute(
                    f"""
                    SELECT id, data
                    FROM {self.messages_table}
                    WHERE session_id = ?
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (self.session_id,),
                )

                row = cursor.fetchone()

                if row is None:
                    return None

                message_id, data = row

                conn.execute(
                    f"""
                    DELETE FROM {self.messages_table}
                    WHERE id = ?
                    """,
                    (message_id,),
                )
                conn.commit()

                return self._deserialize(data)

        return await asyncio.to_thread(_run)

    async def clear(self) -> None:
        """
        清空当前 session。
        """

        await self.on_clear()

        def _run() -> None:
            with self._lock:
                conn = self._conn()
                conn.execute(
                    f"""
                    DELETE FROM {self.messages_table}
                    WHERE session_id = ?
                    """,
                    (self.session_id,),
                )
                conn.commit()

        await asyncio.to_thread(_run)

    # =====================
    # optimized helpers
    # =====================

    async def size(self) -> int:
        """
        当前 session 的消息数量。
        比 BaseSession 默认的 len(await load()) 更高效。
        """

        def _run() -> int:
            with self._lock:
                conn = self._conn()
                cursor = conn.execute(
                    f"""
                    SELECT COUNT(*)
                    FROM {self.messages_table}
                    WHERE session_id = ?
                    """,
                    (self.session_id,),
                )
                return int(cursor.fetchone()[0])

        return await asyncio.to_thread(_run)

    async def get_recent(self, k: int) -> list[TItem]:
        """
        获取当前 session 最近 k 条消息（只取 active=1）。
        """

        if k <= 0:
            return []

        def _run() -> list[TItem]:
            with self._lock:
                conn = self._conn()
                cursor = conn.execute(
                    f"""
                    SELECT data
                    FROM {self.messages_table}
                    WHERE session_id = ?
                    AND active = 1
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (self.session_id, k),
                )
                rows = list(reversed(cursor.fetchall()))
                return [self._deserialize(row[0]) for row in rows]

        return await asyncio.to_thread(_run)

    async def deactivate_before(self, keep_last_n: int) -> int:
        """
        把除最近 keep_last_n 条之外的 active 消息标记为 active=0（软删，保审计）。
        返回被软删的条数。压缩/摘要时用：旧消息软删，summary 另行 insert。
        """

        if keep_last_n < 0:
            raise ValueError("keep_last_n must be >= 0")

        def _run() -> int:
            with self._lock:
                conn = self._conn()
                cursor = conn.execute(
                    f"""
                    UPDATE {self.messages_table}
                    SET active = 0
                    WHERE session_id = ?
                    AND active = 1
                    AND id NOT IN (
                        SELECT id
                        FROM {self.messages_table}
                        WHERE session_id = ?
                        AND active = 1
                        ORDER BY id DESC
                        LIMIT ?
                    )
                    """,
                    (self.session_id, self.session_id, keep_last_n),
                )
                conn.commit()
                return cursor.rowcount

        return await asyncio.to_thread(_run)

    async def get_by_type(self, item_type: str, limit: int | None = None) -> list[TItem]:
        """
        按 item_type 获取记录。

        例如：
        - message
        - tool_call
        - tool_result
        - summary
        - event
        """

        def _run() -> list[TItem]:
            with self._lock:
                conn = self._conn()

                if limit is None:
                    cursor = conn.execute(
                        f"""
                        SELECT data
                        FROM {self.messages_table}
                        WHERE session_id = ?
                        AND item_type = ?
                        ORDER BY id ASC
                        """,
                        (self.session_id, item_type),
                    )
                else:
                    cursor = conn.execute(
                        f"""
                        SELECT data
                        FROM {self.messages_table}
                        WHERE session_id = ?
                        AND item_type = ?
                        ORDER BY id DESC
                        LIMIT ?
                        """,
                        (self.session_id, item_type, limit),
                    )

                rows = cursor.fetchall()

                if limit is not None:
                    rows = list(reversed(rows))

                return [self._deserialize(row[0]) for row in rows]

        return await asyncio.to_thread(_run)

    async def update_last(self, item: TItem) -> bool:
        """
        替换当前 session 的最后一条记录。
        常用于：
        - 修正最后一条 assistant 消息
        - 把最后一个 tool_result 替换成压缩版本

        返回：
        - True: 更新成功
        - False: 当前 session 没有任何记录
        """

        item = await self.on_before_add(item)

        role = self._extract_role(item)
        item_type = self._extract_item_type(item)
        data = self._serialize(item)

        def _run() -> bool:
            with self._lock:
                conn = self._conn()

                cursor = conn.execute(
                    f"""
                    SELECT id
                    FROM {self.messages_table}
                    WHERE session_id = ?
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (self.session_id,),
                )
                row = cursor.fetchone()

                if row is None:
                    return False

                message_id = row[0]

                conn.execute(
                    f"""
                    UPDATE {self.messages_table}
                    SET role = ?, item_type = ?, data = ?
                    WHERE id = ?
                    """,
                    (
                        role,
                        item_type,
                        data,
                        message_id,
                    ),
                )
                conn.commit()
                return True

        ok = await asyncio.to_thread(_run)

        if ok:
            await self.on_after_add(item)

        return ok

    # =====================
    # compaction
    # =====================

    async def compact(
        self,
        strategy: CompactionStrategy | None = None,
        summarizer: "Callable[[list[TItem]], Awaitable[str]] | None" = None,
    ) -> bool:
        """
        压缩当前 session 历史。

        模式：
        - rolling_window / truncate：硬删，只保留最近 preserve_last_n 条。
        - summarize：对「旧消息」调用 summarizer 生成摘要 → append 一条 summary →
          把旧消息软删（active=0，保审计），保留最近 preserve_last_n 条 active。

        summarize 模式下 session_db 仍不绑定任何 LLM：
        总结逻辑由调用方通过 summarizer 回调注入（输入旧消息，返回摘要文本）。

        返回：是否真正执行了压缩。
        """

        strategy = strategy or {
            "mode": "rolling_window",
            "preserve_last_n": 50,
        }

        mode = strategy.get("mode", "rolling_window")
        preserve_last_n = int(strategy.get("preserve_last_n", 50))

        if preserve_last_n <= 0:
            raise ValueError("preserve_last_n must be greater than 0")

        if mode not in {"rolling_window", "truncate", "summarize"}:
            raise NotImplementedError(
                f"Unsupported compaction mode: {mode}. "
                f"Supported: rolling_window/truncate/summarize."
            )

        # ---- summarize：先摘要、再软删 ----
        if mode == "summarize":
            if summarizer is None:
                raise ValueError("summarize 模式必须提供 summarizer 回调")

            active = await self.load()  # 只取 active=1
            if len(active) <= preserve_last_n:
                return False  # 没有需要压缩的旧消息

            old_messages = active[:-preserve_last_n]

            summary_text = await summarizer(old_messages)
            if summary_text:
                await self.append_summary(summary_text)

            # 旧消息软删（保留最近 preserve_last_n 条 active）。
            # 刚 append 的 summary 是最新的一条，必然在保留窗口内，不会被软删。
            await self.deactivate_before(keep_last_n=preserve_last_n + 1)
            return True

        # ---- rolling_window / truncate：硬删 ----
        def _run() -> None:
            with self._lock:
                conn = self._conn()

                conn.execute(
                    f"""
                    DELETE FROM {self.messages_table}
                    WHERE session_id = ?
                    AND id NOT IN (
                        SELECT id
                        FROM {self.messages_table}
                        WHERE session_id = ?
                        ORDER BY id DESC
                        LIMIT ?
                    )
                    """,
                    (
                        self.session_id,
                        self.session_id,
                        preserve_last_n,
                    ),
                )

                conn.commit()

        await asyncio.to_thread(_run)
        return True

    async def append_summary(self, content: str, meta: dict[str, Any] | None = None) -> None:
        """
        追加一条 summary item（存为 SystemMessage，item_type 标 'summary'）。
        只负责存，不负责调用 LLM 总结。

        存成 SystemMessage 的好处：load() 回来就是标准 pydantic message，
        能直接拼进 conversation 喂 LLM，无需再做格式转换。
        meta 通过 SystemMessage 里额外字段无法承载，故记录进日志/由调用方维护。
        """
        from flagent.core.configs.schemas import SystemMessage, TextBlock

        prefix = "[历史对话摘要]\n"
        summary_msg = SystemMessage(content=[TextBlock(text=prefix + content)])

        await self.insert(summary_msg, item_type_override="summary")  # type: ignore[arg-type]

    async def load_for_prompt(
        self,
        recent_k: int = 20,
        include_summary: bool = True,
    ) -> list[TItem]:
        """
        专门给 Agent 拼 prompt 用。

        默认逻辑：
        - 取最后一条 summary
        - 再取最近 recent_k 条消息
        - 合并返回

        注意：
        - 这个方法不负责真正拼 prompt
        - 只是返回适合拼 prompt 的 session items
        """

        recent_items = await self.get_recent(recent_k)

        if not include_summary:
            return recent_items

        summaries = await self.get_by_type("summary", limit=1)

        if not summaries:
            return recent_items

        return summaries + recent_items

    # =====================
    # session-level helpers
    # =====================

    async def list_sessions(self) -> list[str]:
        """
        列出当前 db 中所有 session_id。

        注意：
        虽然当前实例只管理一个 session，
        但是 SQLite 文件里可以存多个 session。
        所以这个方法对调试很有用。
        """

        def _run() -> list[str]:
            with self._lock:
                conn = self._conn()
                cursor = conn.execute(
                    f"""
                    SELECT DISTINCT session_id
                    FROM {self.messages_table}
                    ORDER BY session_id ASC
                    """
                )
                return [row[0] for row in cursor.fetchall()]

        return await asyncio.to_thread(_run)

    async def delete_session(self) -> None:
        """
        删除当前 session 的所有记录。
        等价于 clear()，只是语义更明确。
        """

        await self.clear()

    async def close(self) -> None:
        """
        关闭当前线程持有的 SQLite 连接。

        注意：
        因为这里用了 threading.local，
        每个线程可能有自己的连接。
        这个 close 只能关闭当前线程上的连接。
        对一般测试和单线程 Agent 使用已经够了。
        """

        self._closed = True

        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            del self._local.conn

    async def __aenter__(self) -> SQLiteSessionStore[TItem]:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()