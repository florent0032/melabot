"""长期记忆服务：SQLite memories 表 CRUD + 简单检索（前向兼容向量检索）。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import List, Optional
from uuid import uuid4

from ..db import get_db
from ..schemas.advanced import MemoryDTO, MemoryUpsert


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class MemoryService:
    def __init__(self) -> None:
        self.db = get_db()
        self._init()

    def _init(self) -> None:
        self.db.execute(
            """
            CREATE TABLE IF NOT EXISTS memories (
                id TEXT PRIMARY KEY,
                user_key TEXT NOT NULL DEFAULT 'default',
                type TEXT DEFAULT 'fact',
                scope TEXT DEFAULT 'global',
                session_id TEXT,
                content TEXT NOT NULL,
                tags TEXT DEFAULT '[]',
                importance INTEGER DEFAULT 3,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                meta TEXT DEFAULT '{}'
            )
            """
        )

    def _row(self, r) -> MemoryDTO:
        return MemoryDTO(
            id=r["id"],
            userKey=r["user_key"],
            type=r["type"],
            scope=r["scope"],
            sessionId=r["session_id"],
            content=r["content"],
            tags=json.loads(r["tags"] or "[]"),
            importance=r["importance"],
            createdAt=r["created_at"],
            updatedAt=r["updated_at"],
            meta=json.loads(r["meta"] or "{}"),
        )

    def list(self, user_key: str, query: Optional[str] = None, limit: int = 200) -> List[MemoryDTO]:
        if query:
            rows = self.db.query(
                "SELECT * FROM memories WHERE user_key = ? AND content LIKE ? "
                "ORDER BY importance DESC, updated_at DESC LIMIT ?",
                (user_key, f"%{query}%", limit),
            )
        else:
            rows = self.db.query(
                "SELECT * FROM memories WHERE user_key = ? "
                "ORDER BY importance DESC, updated_at DESC LIMIT ?",
                (user_key, limit),
            )
        return [self._row(r) for r in rows]

    def create(self, user_key: str, data: MemoryUpsert) -> MemoryDTO:
        mid = uuid4().hex
        now = _now()
        self.db.execute(
            "INSERT INTO memories (id, user_key, type, scope, session_id, content, tags, importance, created_at, updated_at, meta) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                mid,
                user_key,
                data.type,
                data.scope,
                data.sessionId,
                data.content,
                json.dumps(data.tags, ensure_ascii=False),
                data.importance,
                now,
                now,
                "{}",
            ),
        )
        row = self.db.query_one("SELECT * FROM memories WHERE id = ?", (mid,))
        return self._row(row)

    def update(self, user_key: str, mem_id: str, data: MemoryUpsert) -> Optional[MemoryDTO]:
        row = self.db.query_one(
            "SELECT * FROM memories WHERE id = ? AND user_key = ?", (mem_id, user_key)
        )
        if not row:
            return None
        self.db.execute(
            "UPDATE memories SET type = ?, scope = ?, session_id = ?, content = ?, tags = ?, importance = ?, updated_at = ? WHERE id = ?",
            (
                data.type,
                data.scope,
                data.sessionId,
                data.content,
                json.dumps(data.tags, ensure_ascii=False),
                data.importance,
                _now(),
                mem_id,
            ),
        )
        return self._row(self.db.query_one("SELECT * FROM memories WHERE id = ?", (mem_id,)))

    def delete(self, user_key: str, mem_id: str) -> bool:
        row = self.db.query_one(
            "SELECT id FROM memories WHERE id = ? AND user_key = ?", (mem_id, user_key)
        )
        if not row:
            return False
        self.db.execute("DELETE FROM memories WHERE id = ?", (mem_id,))
        return True


_memory_service: MemoryService | None = None


def get_memory_service() -> MemoryService:
    global _memory_service
    if _memory_service is None:
        _memory_service = MemoryService()
    return _memory_service
