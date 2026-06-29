"""知识库服务：基于 SQLite FTS5（trigram 兜底），支持建库 / 加文本 / 检索 / 删除。

复用 core.kb_tool 的 split_chunks 切块逻辑；库目录统一在 config.KB_ROOT。
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from datetime import datetime, timezone
from typing import List
from uuid import uuid4

from flagent.core.tools.kb_tool import split_chunks

from ..config import KB_ROOT, ensure_dirs
from ..schemas.advanced import KBDTO, KBSearchResult


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _kb_dir(name: str) -> str:
    return os.path.join(str(KB_ROOT), name)


def _db_path(name: str) -> str:
    return os.path.join(_kb_dir(name), "kb.db")


def _meta_path(name: str) -> str:
    return os.path.join(_kb_dir(name), "meta.json")


class KBService:
    def __init__(self) -> None:
        ensure_dirs()

    def list(self) -> List[KBDTO]:
        ensure_dirs()
        out: List[KBDTO] = []
        if not os.path.isdir(str(KB_ROOT)):
            return out
        for name in sorted(os.listdir(str(KB_ROOT))):
            mp = _meta_path(name)
            if not os.path.exists(mp):
                continue
            try:
                meta = json.loads(open(mp, encoding="utf-8").read())
            except Exception:
                meta = {}
            out.append(
                KBDTO(
                    id=name,
                    name=meta.get("name", name),
                    description=meta.get("desc", ""),
                    docCount=int(meta.get("stats", {}).get("chunks", 0)),
                    createdAt=meta.get("created_at", ""),
                    meta=meta,
                )
            )
        return out

    def _connect_with_table(self, name: str) -> tuple[sqlite3.Connection, str]:
        conn = sqlite3.connect(_db_path(name))
        try:
            conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5("
                "filename UNINDEXED, chunk_id UNINDEXED, content, tokenize='trigram')"
            )
            return conn, "trigram"
        except sqlite3.OperationalError:
            conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5("
                "filename UNINDEXED, chunk_id UNINDEXED, content)"
            )
            return conn, "default"

    def create(self, name: str, description: str = "") -> KBDTO:
        if os.path.exists(_kb_dir(name)):
            raise ValueError("同名知识库已存在")
        os.makedirs(_kb_dir(name), exist_ok=True)
        conn, tokenizer = self._connect_with_table(name)
        conn.commit()
        conn.close()
        meta = {
            "name": name,
            "desc": description,
            "tokenizer": tokenizer,
            "created_at": _now(),
            "stats": {"chunks": 0, "docs": 0},
        }
        with open(_meta_path(name), "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
        return KBDTO(id=name, name=name, description=description, createdAt=meta["created_at"], meta=meta)

    def add_doc(self, name: str, content: str, title: str = "") -> int:
        if not os.path.exists(_kb_dir(name)):
            raise ValueError("知识库不存在")
        conn, _ = self._connect_with_table(name)
        chunks = split_chunks(content)
        doc_id = title or uuid4().hex[:8]
        for i, ch in enumerate(chunks):
            if ch.strip():
                conn.execute(
                    "INSERT INTO docs(filename, chunk_id, content) VALUES (?, ?, ?)",
                    (doc_id, str(i), ch),
                )
        conn.commit()
        conn.close()
        self._bump_stats(name, len(chunks))
        return len(chunks)

    def _bump_stats(self, name: str, added_chunks: int) -> None:
        mp = _meta_path(name)
        try:
            meta = json.loads(open(mp, encoding="utf-8").read())
        except Exception:
            meta = {"name": name, "stats": {"chunks": 0, "docs": 0}}
        stats = meta.setdefault("stats", {"chunks": 0, "docs": 0})
        stats["chunks"] = stats.get("chunks", 0) + added_chunks
        stats["docs"] = stats.get("docs", 0) + 1
        with open(mp, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)

    def delete(self, name: str) -> bool:
        if os.path.exists(_kb_dir(name)):
            shutil.rmtree(_kb_dir(name))
            return True
        return False

    def search(self, name: str, query: str, limit: int = 10) -> List[KBSearchResult]:
        if not os.path.exists(_db_path(name)):
            return []
        conn = sqlite3.connect(_db_path(name))
        rows = []
        try:
            rows = conn.execute(
                'SELECT filename, chunk_id, content FROM docs WHERE docs MATCH ? LIMIT ?',
                (f'"{query}"', limit),
            ).fetchall()
        except sqlite3.OperationalError:
            pass
        if not rows:
            try:
                rows = conn.execute(
                    "SELECT filename, chunk_id, content FROM docs WHERE content LIKE ? LIMIT ?",
                    (f"%{query}%", limit),
                ).fetchall()
            except sqlite3.OperationalError:
                rows = []
        conn.close()
        results: List[KBSearchResult] = []
        for fn, cid, content in rows:
            snippet = content[:280]
            results.append(
                KBSearchResult(
                    docId=str(fn),
                    title=str(fn),
                    snippet=snippet,
                    score=float(content.count(query)),
                    metadata={"chunk": cid},
                )
            )
        results.sort(key=lambda r: r.score, reverse=True)
        return results


_kb_service: KBService | None = None


def get_kb_service() -> KBService:
    global _kb_service
    if _kb_service is None:
        _kb_service = KBService()
    return _kb_service
