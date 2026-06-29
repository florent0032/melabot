from __future__ import annotations

import asyncio
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, ClassVar
from uuid import uuid4

from .session_db import SQLiteSessionStore, _validate_table_name
from .session_meta import SessionMeta


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class SessionManager:
    """
    会话生命周期管理：sessions 元数据表 + 「当前会话」路由。

    职责（对标 AstrBot ConversationManager）：
    - new / get_store / list / switch / delete / rename / touch_usage
    - 维护 user_key -> 当前 session_id 的内存缓存，DB 兜底
    - 按需创建并复用 SQLiteSessionStore（一个 session_id 一个 store 实例）

    说明：
    - messages 正文仍由 SQLiteSessionStore 管，本类不碰消息表结构。
    - sessions 表与 messages 表同库（同一个 db_path）。
    """

    _locks: ClassVar[dict[str, threading.RLock]] = {}
    _lock_guard: ClassVar[threading.Lock] = threading.Lock()

    def __init__(
        self,
        db_path: str | Path = "flagent.db",
        sessions_table: str = "sessions",
        messages_table: str = "messages",
    ) -> None:
        self.db_path = str(db_path)
        self.sessions_table = _validate_table_name(sessions_table)
        self.messages_table = _validate_table_name(messages_table)

        self._local = threading.local()
        self._lock = self._get_lock(self.db_path)

        # user_key -> current session_id
        self._current: dict[str, str] = {}
        # session_id -> store 实例（复用，避免重复建连接）
        self._stores: dict[str, SQLiteSessionStore[Any]] = {}

        self._init_db()

    @classmethod
    def _get_lock(cls, key: str) -> threading.RLock:
        with cls._lock_guard:
            if key not in cls._locks:
                cls._locks[key] = threading.RLock()
            return cls._locks[key]

    def _conn(self) -> sqlite3.Connection:
        if not hasattr(self._local, "conn"):
            conn = sqlite3.connect(self.db_path, check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = conn
        return self._local.conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._conn()
            conn.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {self.sessions_table} (
                    session_id    TEXT PRIMARY KEY,
                    user_key      TEXT NOT NULL DEFAULT 'default',
                    title         TEXT,
                    model         TEXT,
                    persona_id    TEXT,
                    input_tokens  INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens  INTEGER NOT NULL DEFAULT 0,
                    created_at    TEXT NOT NULL,
                    updated_at    TEXT NOT NULL,
                    archived      INTEGER NOT NULL DEFAULT 0,
                    meta          TEXT NOT NULL DEFAULT '{{}}'
                )
                """
            )
            conn.execute(
                f"""
                CREATE INDEX IF NOT EXISTS idx_{self.sessions_table}_user_updated
                ON {self.sessions_table} (user_key, updated_at DESC)
                """
            )
            conn.commit()

    # =====================
    # 行 <-> SessionMeta
    # =====================

    _COLS = (
        "session_id, user_key, title, model, persona_id, "
        "input_tokens, output_tokens, total_tokens, "
        "created_at, updated_at, archived, meta"
    )

    def _row_to_meta(self, row: tuple) -> SessionMeta:
        import json

        return SessionMeta(
            session_id=row[0],
            user_key=row[1],
            title=row[2] or "",
            model=row[3] or "",
            persona_id=row[4] or "",
            input_tokens=row[5],
            output_tokens=row[6],
            total_tokens=row[7],
            created_at=row[8],
            updated_at=row[9],
            archived=bool(row[10]),
            meta=json.loads(row[11]) if row[11] else {},
        )

    # =====================
    # CRUD
    # =====================

    async def new(
        self,
        user_key: str = "default",
        title: str = "",
        model: str = "",
        persona_id: str = "",
        session_id: str | None = None,
        set_current: bool = True,
    ) -> SessionMeta:
        """创建一个新会话，写入 sessions 表，并（默认）设为当前会话。"""
        import json

        sid = session_id or uuid4().hex
        now = _now_iso()
        meta = SessionMeta(
            session_id=sid,
            user_key=user_key,
            title=title,
            model=model,
            persona_id=persona_id,
            created_at=now,
            updated_at=now,
        )

        def _run() -> None:
            with self._lock:
                conn = self._conn()
                conn.execute(
                    f"""
                    INSERT INTO {self.sessions_table}
                    ({self._COLS})
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        meta.session_id, meta.user_key, meta.title, meta.model,
                        meta.persona_id, meta.input_tokens, meta.output_tokens,
                        meta.total_tokens, meta.created_at, meta.updated_at,
                        int(meta.archived), json.dumps(meta.meta, ensure_ascii=False),
                    ),
                )
                conn.commit()

        await asyncio.to_thread(_run)

        if set_current:
            self._current[user_key] = sid

        return meta

    async def get_meta(self, session_id: str) -> SessionMeta | None:
        def _run() -> SessionMeta | None:
            with self._lock:
                conn = self._conn()
                cursor = conn.execute(
                    f"SELECT {self._COLS} FROM {self.sessions_table} WHERE session_id = ?",
                    (session_id,),
                )
                row = cursor.fetchone()
                return self._row_to_meta(row) if row else None

        return await asyncio.to_thread(_run)

    async def list(
        self,
        user_key: str | None = None,
        include_archived: bool = False,
        limit: int | None = None,
    ) -> list[SessionMeta]:
        """按 user_key 列出会话，最近更新在前。"""

        def _run() -> list[SessionMeta]:
            with self._lock:
                conn = self._conn()
                clauses = []
                params: list[Any] = []
                if user_key is not None:
                    clauses.append("user_key = ?")
                    params.append(user_key)
                if not include_archived:
                    clauses.append("archived = 0")
                where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
                sql = (
                    f"SELECT {self._COLS} FROM {self.sessions_table} "
                    f"{where} ORDER BY updated_at DESC"
                )
                if limit is not None:
                    sql += " LIMIT ?"
                    params.append(limit)
                cursor = conn.execute(sql, tuple(params))
                return [self._row_to_meta(r) for r in cursor.fetchall()]

        return await asyncio.to_thread(_run)

    def get_store(self, session_id: str) -> SQLiteSessionStore[Any]:
        """
        拿到某个会话的消息 store（按需创建并复用）。
        注意：不校验 sessions 表里是否存在该会话，调用方自行保证。
        """
        store = self._stores.get(session_id)
        if store is None:
            store = SQLiteSessionStore(
                session_id=session_id,
                db_path=self.db_path,
                messages_table=self.messages_table,
            )
            self._stores[session_id] = store
        return store

    # =====================
    # 当前会话路由
    # =====================

    async def get_current_id(self, user_key: str = "default") -> str | None:
        """取某 user 的当前会话 id：先看内存缓存，再回落到 DB 里最近更新的一条。"""
        sid = self._current.get(user_key)
        if sid is not None:
            return sid

        sessions = await self.list(user_key=user_key, limit=1)
        if sessions:
            self._current[user_key] = sessions[0].session_id
            return sessions[0].session_id
        return None

    async def get_or_create_current(
        self,
        user_key: str = "default",
        **new_kwargs: Any,
    ) -> str:
        """取当前会话；没有就新建一个。返回 session_id。"""
        sid = await self.get_current_id(user_key)
        if sid is not None:
            return sid
        meta = await self.new(user_key=user_key, **new_kwargs)
        return meta.session_id

    def switch(self, user_key: str, session_id: str) -> None:
        """把某 user 的当前会话切到 session_id（仅改路由，不验存在性）。"""
        self._current[user_key] = session_id

    # =====================
    # 更新
    # =====================

    async def rename(self, session_id: str, title: str) -> None:
        await self._update_fields(session_id, title=title)

    async def archive(self, session_id: str, archived: bool = True) -> None:
        await self._update_fields(session_id, archived=int(archived))

    async def touch_usage(
        self,
        session_id: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        total_tokens: int = 0,
    ) -> None:
        """累加 token 用量并刷新 updated_at（一轮 run 结束后调用）。"""

        def _run() -> None:
            with self._lock:
                conn = self._conn()
                conn.execute(
                    f"""
                    UPDATE {self.sessions_table}
                    SET input_tokens = input_tokens + ?,
                        output_tokens = output_tokens + ?,
                        total_tokens = total_tokens + ?,
                        updated_at = ?
                    WHERE session_id = ?
                    """,
                    (input_tokens, output_tokens, total_tokens, _now_iso(), session_id),
                )
                conn.commit()

        await asyncio.to_thread(_run)

    async def _update_fields(self, session_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = _now_iso()
        cols = ", ".join(f"{k} = ?" for k in fields)
        params = list(fields.values()) + [session_id]

        def _run() -> None:
            with self._lock:
                conn = self._conn()
                conn.execute(
                    f"UPDATE {self.sessions_table} SET {cols} WHERE session_id = ?",
                    tuple(params),
                )
                conn.commit()

        await asyncio.to_thread(_run)

    async def delete(self, session_id: str) -> None:
        """删除会话：清空消息 + 删元数据行 + 清缓存。"""
        store = self.get_store(session_id)
        await store.clear()

        def _run() -> None:
            with self._lock:
                conn = self._conn()
                conn.execute(
                    f"DELETE FROM {self.sessions_table} WHERE session_id = ?",
                    (session_id,),
                )
                conn.commit()

        await asyncio.to_thread(_run)

        self._stores.pop(session_id, None)
        for uk, sid in list(self._current.items()):
            if sid == session_id:
                self._current.pop(uk, None)
