"""轻量 SQLite 帮手：与 SessionManager 共用同一个 db 文件，但管理自己的表。

线程本地连接 + WAL，避免与 core 的会话表互锁。
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any

from .config import DB_FILE


class SQLiteDB:
    _lock = threading.RLock()

    def __init__(self, db_path: str | Path = DB_FILE) -> None:
        self.db_path = str(db_path)
        self._local = threading.local()

    def conn(self) -> sqlite3.Connection:
        if not hasattr(self._local, "conn"):
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
            c = sqlite3.connect(self.db_path, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = c
        return self._local.conn

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self.conn().execute(sql, params)
            self.conn().commit()
            return cur

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn().execute(sql, params).fetchall()

    def query_one(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        with self._lock:
            return self.conn().execute(sql, params).fetchone()


_db: SQLiteDB | None = None


def get_db() -> SQLiteDB:
    global _db
    if _db is None:
        _db = SQLiteDB()
    return _db
