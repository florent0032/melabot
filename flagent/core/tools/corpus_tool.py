"""语料库（个人语录 / 外语用例）工具。

定位：和「知识库」分开的一个轻量**全文检索**库，专为
"查某个日语 / 西语词在我自己的语料里怎么用" 这类**已知关键词的子串检索**而设计。

技术：SQLite FTS5（trigram tokenizer）+ LIKE 兜底，**不使用向量嵌入**——
对中日文这类无空格、要精确子串命中的语料，这是最合适、最轻量的方案。

存储：每个语料库是 CORPUS_ROOT 下的一个目录，内含 ``corpus.db``（FTS5 docs 表）+ ``meta.json``。
CORPUS_ROOT 默认 ``<项目根>/.data/corpus``，可用环境变量 ``FLAGENT_CORPUS_ROOT`` 覆盖。

本模块同时被：
- server 端的 corpus_service（网页「语料库」Tab：导入 / 检索 / 删除）；
- AI agent 工具（CorpusSearchTool / CorpusListTool，对话里可调用）
共用，保证行为完全一致。
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

from loguru import logger

from .base import Tool
from .kb_tool import SUPPORTED_EXTS, safe_read_text, split_chunks


# ---------------------------------------------------------------------------
# 路径解析（与 server.config.CORPUS_ROOT 计算方式一致，避免漂移）
# ---------------------------------------------------------------------------
def corpus_root() -> Path:
    env = os.getenv("FLAGENT_CORPUS_ROOT")
    if env:
        return Path(env)
    # 回落：<项目根>/.data/corpus，与 server.config 同源
    from flagent.core.configs.paths import CORE_MODULES_PATH

    base_dir = CORE_MODULES_PATH.parent.parent
    return base_dir / ".data" / "corpus"


def _corpus_dir(name: str) -> Path:
    return corpus_root() / name


def _db_path(name: str) -> Path:
    return _corpus_dir(name) / "corpus.db"


def _meta_path(name: str) -> Path:
    return _corpus_dir(name) / "meta.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# 入库
# ---------------------------------------------------------------------------
def _create_docs_table(conn: sqlite3.Connection) -> str:
    """优先 trigram tokenizer（中日文子串友好），不支持则降级默认。"""
    conn.execute("DROP TABLE IF EXISTS docs")
    try:
        conn.execute(
            "CREATE VIRTUAL TABLE docs USING fts5("
            "filename UNINDEXED, chunk_id UNINDEXED, content, tokenize='trigram')"
        )
        return "trigram"
    except sqlite3.OperationalError as e:
        logger.warning("当前 SQLite 不支持 trigram，降级默认 tokenizer：{}", e)
        conn.execute("DROP TABLE IF EXISTS docs")
        conn.execute(
            "CREATE VIRTUAL TABLE docs USING fts5(filename UNINDEXED, chunk_id UNINDEXED, content)"
        )
        return "default"


def _ingest_dir(conn: sqlite3.Connection, folder: str) -> Dict[str, Any]:
    file_count = chunk_count = skipped_ext = skipped_empty = failed = 0
    for root, _, files in os.walk(folder):
        for filename in files:
            full = os.path.join(root, filename)
            ext = Path(filename).suffix.lower()
            if ext not in SUPPORTED_EXTS:
                skipped_ext += 1
                continue
            text = safe_read_text(full)
            if text is None:
                failed += 1
                continue
            text = text.strip()
            if not text:
                skipped_empty += 1
                continue
            inserted = 0
            for i, chunk in enumerate(split_chunks(text)):
                if chunk.strip():
                    conn.execute(
                        "INSERT INTO docs(filename, chunk_id, content) VALUES (?, ?, ?)",
                        (full, str(i), chunk),
                    )
                    inserted += 1
            if inserted:
                file_count += 1
                chunk_count += inserted
    return {
        "files": file_count,
        "chunks": chunk_count,
        "skipped_ext": skipped_ext,
        "skipped_empty": skipped_empty,
        "failed": failed,
    }


def create_corpus(name: str, src_path: str, desc: str = "") -> Dict[str, Any]:
    """从本地目录创建并构建语料库。失败抛 ValueError。"""
    if not name or not name.strip():
        raise ValueError("语料库名称不能为空")
    name = name.strip()
    if os.sep in name or (os.altsep and os.altsep in name) or name in {".", ".."}:
        raise ValueError("语料库名称非法")
    if not src_path or not os.path.isdir(src_path):
        raise ValueError(f"源目录不存在或不是目录：{src_path}")
    cdir = _corpus_dir(name)
    if cdir.exists():
        raise ValueError("同名语料库已存在")

    cdir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_db_path(name)))
    try:
        tokenizer = _create_docs_table(conn)
        stats = _ingest_dir(conn, src_path)
        conn.commit()
    finally:
        conn.close()

    meta = {
        "name": name,
        "path": src_path,
        "desc": desc,
        "tokenizer": tokenizer,
        "supported_exts": sorted(SUPPORTED_EXTS),
        "stats": stats,
        "created_at": _now(),
        "updated_at": _now(),
    }
    _meta_path(name).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    logger.info("语料库 {} 构建完成：{}", name, stats)
    return meta


def reindex_corpus(name: str) -> Dict[str, Any]:
    """按 meta 里记录的源目录重新构建索引。"""
    meta = corpus_info(name)
    if not meta:
        raise ValueError("语料库不存在")
    src_path = meta.get("path")
    if not src_path or not os.path.isdir(src_path):
        raise ValueError(f"源目录已不可用：{src_path}")

    conn = sqlite3.connect(str(_db_path(name)))
    try:
        tokenizer = _create_docs_table(conn)
        stats = _ingest_dir(conn, src_path)
        conn.commit()
    finally:
        conn.close()

    meta.update({"tokenizer": tokenizer, "stats": stats, "updated_at": _now()})
    _meta_path(name).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return meta


def list_corpora() -> List[Dict[str, Any]]:
    root = corpus_root()
    if not root.is_dir():
        return []
    out: List[Dict[str, Any]] = []
    for name in sorted(os.listdir(str(root))):
        mp = _meta_path(name)
        if not mp.exists():
            continue
        try:
            out.append(json.loads(mp.read_text(encoding="utf-8")))
        except Exception:
            continue
    return out


def corpus_info(name: str) -> Dict[str, Any] | None:
    mp = _meta_path(name)
    if not mp.exists():
        return None
    try:
        return json.loads(mp.read_text(encoding="utf-8"))
    except Exception:
        return None


def delete_corpus(name: str) -> bool:
    cdir = _corpus_dir(name)
    if cdir.exists():
        shutil.rmtree(cdir)
        return True
    return False


# ---------------------------------------------------------------------------
# 检索
# ---------------------------------------------------------------------------
def _escape_fts(kw: str) -> str:
    return '"' + kw.replace('"', '""') + '"'


def _search_one(conn: sqlite3.Connection, kw: str, limit: int) -> List[Tuple[str, str, str, str]]:
    rows: List[Tuple[str, str, str, str]] = []
    try:
        fts = conn.execute(
            "SELECT filename, chunk_id, content FROM docs WHERE docs MATCH ? LIMIT ?",
            (_escape_fts(kw), limit),
        ).fetchall()
        rows.extend([(f, c, ct, "fts") for f, c, ct in fts])
    except sqlite3.OperationalError as e:
        logger.warning("FTS 查询失败 kw={}：{}", kw, e)
    try:
        like = conn.execute(
            "SELECT filename, chunk_id, content FROM docs WHERE content LIKE ? LIMIT ?",
            (f"%{kw}%", limit),
        ).fetchall()
        rows.extend([(f, c, ct, "like") for f, c, ct in like])
    except sqlite3.OperationalError as e:
        logger.warning("LIKE 查询失败 kw={}：{}", kw, e)
    return rows


def _highlight(text: str, kw_list: List[str]) -> str:
    for kw in sorted(kw_list, key=len, reverse=True):
        if kw:
            text = text.replace(kw, f"【{kw}】")
    return text


def _snippet(content: str, kw_list: List[str], max_len: int = 280) -> str:
    positions = [content.find(kw) for kw in kw_list if kw and kw in content]
    if not positions:
        return _highlight(content[:max_len], kw_list)
    pos = min(positions)
    start = max(pos - max_len // 3, 0)
    chunk = content[start : start + max_len]
    if start > 0:
        chunk = "..." + chunk
    if start + max_len < len(content):
        chunk = chunk + "..."
    return _highlight(chunk, kw_list)


def search_corpus(
    name: str, kw_list: List[str], page: int = 1, page_size: int = 10
) -> Dict[str, Any]:
    kw_list = [x.strip() for x in kw_list if isinstance(x, str) and x.strip()]
    page = max(int(page), 1)
    page_size = max(int(page_size), 1)
    if not kw_list:
        return {"data": [], "total": 0, "error": "关键词不能为空"}
    if not _db_path(name).exists():
        return {"data": [], "total": 0, "error": f"语料库不存在：{name}"}

    conn = sqlite3.connect(str(_db_path(name)))
    results: List[Dict[str, Any]] = []
    seen = set()
    try:
        for kw in kw_list:
            for filename, chunk_id, content, source in _search_one(conn, kw, page_size * 10):
                key = (filename, chunk_id)
                if key in seen:
                    continue
                seen.add(key)
                score = sum(content.count(k) * 10 for k in kw_list) + (5 if source == "fts" else 0)
                results.append(
                    {
                        "file": filename,
                        "chunk": chunk_id,
                        "snippet": _snippet(content, kw_list),
                        "score": score,
                        "source": source,
                    }
                )
    finally:
        conn.close()

    results.sort(key=lambda x: x["score"], reverse=True)
    start = (page - 1) * page_size
    return {
        "data": results[start : start + page_size],
        "total": len(results),
        "page": page,
        "page_size": page_size,
    }


# ---------------------------------------------------------------------------
# AI agent 工具
# ---------------------------------------------------------------------------
class CorpusListTool(Tool):
    @property
    def name(self) -> str:
        return "corpus_list"

    @property
    def description(self) -> str:
        return "列出所有可用的语料库（个人语录 / 外语用例库），返回每个库的名称、描述与规模。"

    @property
    def toolset(self) -> str:
        return "Corpus"

    @property
    def parameters(self) -> dict:
        return {"type": "object", "properties": {}, "required": []}

    async def execute(self, params: Dict[str, Any]) -> Dict[str, Any]:
        items = [
            {
                "name": m.get("name"),
                "desc": m.get("desc", ""),
                "chunks": m.get("stats", {}).get("chunks", 0),
                "files": m.get("stats", {}).get("files", 0),
            }
            for m in list_corpora()
        ]
        return {"data": items, "total": len(items)}


class CorpusSearchTool(Tool):
    @property
    def name(self) -> str:
        return "corpus_search"

    @property
    def description(self) -> str:
        return (
            "在指定语料库中检索关键词的用例（全文/子串匹配，适合查日语、西班牙语等词在语料里的实际用法）。"
            "返回命中的片段（关键词以【】高亮）。先用 corpus_list 获取可用库名。"
        )

    @property
    def toolset(self) -> str:
        return "Corpus"

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "corpus_name": {"type": "string", "description": "语料库名称"},
                "kw": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "要检索的关键词列表（可多个）",
                },
                "page": {"type": "integer", "default": 1},
                "page_size": {"type": "integer", "default": 10},
            },
            "required": ["corpus_name", "kw"],
        }

    async def execute(self, params: Dict[str, Any]) -> Dict[str, Any]:
        return search_corpus(
            params["corpus_name"],
            params.get("kw", []),
            page=params.get("page", 1),
            page_size=params.get("page_size", 10),
        )
