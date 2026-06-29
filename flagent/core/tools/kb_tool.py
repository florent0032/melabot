import os
import json
import shutil
import sqlite3
from pathlib import Path
from typing import Dict, Any, List, Tuple

from dotenv import load_dotenv
from loguru import logger

from .base import Tool
from .tool_registry import registry

load_dotenv()

# 优先用环境变量，否则用 .data/kb（与 server/config.py 一致）
KB_PATH = os.getenv("BASE_KB_ROOT") or str(Path(__file__).resolve().parent.parent.parent.parent / ".data" / "kb")

SUPPORTED_EXTS = {
    ".txt", ".md", ".markdown",
    ".json", ".jsonl",
    ".csv", ".tsv",
    ".html", ".htm",
    ".srt", ".vtt",
}


def safe_read_text(path: str) -> str | None:
    encodings = ["utf-8", "utf-8-sig", "gb18030", "shift_jis", "cp932"]
    for enc in encodings:
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except UnicodeDecodeError:
            continue
        except Exception as e:
            logger.warning(f"读取失败: {path}, error={e}")
            return None

    logger.warning(f"无法识别编码，跳过文件: {path}")
    return None


def split_chunks(text: str, max_chars: int = 1200) -> List[str]:
    """
    先按空行切，再把过长 chunk 切小。
    对中日文语料，chunk 不宜太大，否则 LIKE 命中后 snippet 太粗。
    """
    raw_parts = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: List[str] = []

    for part in raw_parts:
        if len(part) <= max_chars:
            chunks.append(part)
        else:
            for i in range(0, len(part), max_chars):
                sub = part[i:i + max_chars].strip()
                if sub:
                    chunks.append(sub)

    return chunks


class KBManager(Tool):

    @property
    def name(self) -> str:
        return "kb_manager"

    @property
    def description(self) -> str:
        return "语言语料库知识库管理工具：创建、删除、查询知识库，语料库最终将建在系统特定的目录下，供后续检索工具使用。"

    @property
    def toolset(self) -> str:
        return "Knowledge Base"

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["create", "delete", "list", "info"],
                    "description": "执行的具体操作类型：创建、删除、列出或获取信息"
                },
                "kb_name": {
                    "type": "string",
                    "description": "知识库的唯一名称"
                },
                "path": {
                    "type": "string",
                    "description": "本地文件路径或远程资源地址"
                },
                "desc": {
                    "type": "string",
                    "description": "关于该知识库的详细描述（用于 create 操作）"
                }
            },
            "required": ["action"]
        }

    async def execute(self, params: Dict[str, Any]) -> Dict[str, Any]:
        action = params.get("action")
        kb_name = params.get("kb_name")
        path = params.get("path")
        desc = params.get("desc", "")

        base_dir = KB_PATH

        if action == "create":
            return self._create_kb(base_dir, kb_name, path, desc)

        if action == "delete":
            return self._delete_kb(base_dir, kb_name)

        if action == "list":
            return self._list_kb(base_dir)

        if action == "info":
            return self._info_kb(base_dir, kb_name)

        return {"error": "invalid action"}

    def _create_kb(self, base_dir: str, kb_name: str, path: str, desc: str):
        if not kb_name or not path:
            return {"error": "kb_name 和 path 必须提供"}

        if not os.path.exists(path):
            return {"error": f"源路径不存在: {path}"}

        kb_dir = os.path.join(base_dir, kb_name)
        os.makedirs(kb_dir, exist_ok=True)

        db_path = os.path.join(kb_dir, "kb.db")

        conn = sqlite3.connect(db_path)

        tokenizer = self._create_docs_table(conn)

        stats = self._ingest(conn, path)

        meta_path = os.path.join(kb_dir, "meta.json")
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump({
                "name": kb_name,
                "path": path,
                "desc": desc,
                "db_path": db_path,
                "tokenizer": tokenizer,
                "supported_exts": sorted(SUPPORTED_EXTS),
                "stats": stats,
            }, f, ensure_ascii=False, indent=2)

        conn.commit()
        conn.close()

        return {
            "msg": f"知识库 {kb_name} 创建完成",
            "db_path": db_path,
            "tokenizer": tokenizer,
            "stats": stats,
        }

    def _create_docs_table(self, conn: sqlite3.Connection) -> str:
        """
        优先使用 trigram tokenizer。
        trigram 对中文、日文、无空格文本的子串搜索更友好。
        如果当前 SQLite 不支持 trigram，则自动降级到默认 tokenizer。
        """
        conn.execute("DROP TABLE IF EXISTS docs")

        try:
            conn.execute("""
            CREATE VIRTUAL TABLE docs USING fts5(
                filename UNINDEXED,
                chunk_id UNINDEXED,
                content,
                tokenize='trigram'
            )
            """)
            logger.info("FTS5 使用 trigram tokenizer")
            return "trigram"
        except sqlite3.OperationalError as e:
            logger.warning(f"当前 SQLite 不支持 trigram tokenizer，降级为默认 tokenizer: {e}")
            conn.execute("DROP TABLE IF EXISTS docs")
            conn.execute("""
            CREATE VIRTUAL TABLE docs USING fts5(
                filename UNINDEXED,
                chunk_id UNINDEXED,
                content
            )
            """)
            return "default"

    def _delete_kb(self, base_dir: str, kb_name: str):
        kb_dir = os.path.join(base_dir, kb_name)

        if not os.path.exists(kb_dir):
            return {"error": "知识库不存在"}

        shutil.rmtree(kb_dir)
        return {"msg": f"{kb_name} 已删除"}

    def _list_kb(self, base_dir: str):
        if not os.path.exists(base_dir):
            return {"data": []}

        return {"data": os.listdir(base_dir)}

    def _info_kb(self, base_dir: str, kb_name: str):
        meta_path = os.path.join(base_dir, kb_name, "meta.json")

        if not os.path.exists(meta_path):
            return {"error": "不存在"}

        with open(meta_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def _ingest(self, conn: sqlite3.Connection, folder: str) -> Dict[str, Any]:
        file_count = 0
        chunk_count = 0
        skipped_ext = 0
        skipped_empty = 0
        failed = 0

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

                chunks = split_chunks(text)

                inserted_for_file = 0
                for i, chunk in enumerate(chunks):
                    if not chunk.strip():
                        continue

                    conn.execute(
                        "INSERT INTO docs(filename, chunk_id, content) VALUES (?, ?, ?)",
                        (full, str(i), chunk)
                    )
                    inserted_for_file += 1

                if inserted_for_file:
                    file_count += 1
                    chunk_count += inserted_for_file

        logger.info(
            f"入库完成 files={file_count}, chunks={chunk_count}, "
            f"skipped_ext={skipped_ext}, skipped_empty={skipped_empty}, failed={failed}"
        )

        return {
            "files": file_count,
            "chunks": chunk_count,
            "skipped_ext": skipped_ext,
            "skipped_empty": skipped_empty,
            "failed": failed,
        }


class UniversalSearchTool(Tool):

    @property
    def name(self) -> str:
        return "kb_search"

    @property
    def description(self) -> str:
        return "在知识库中搜索内容"

    @property
    def toolset(self) -> str:
        return "Knowledge Base"

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "kb_name": {"type": "string"},
                "kw": {
                    "type": "array",
                    "items": {"type": "string"}
                },
                "page": {"type": "integer", "default": 1},
                "page_size": {"type": "integer", "default": 10}
            },
            "required": ["kb_name", "kw"]
        }

    async def execute(self, params: Dict[str, Any]) -> Dict[str, Any]:
        kb_name = params["kb_name"]
        kw_list = [x.strip() for x in params["kw"] if isinstance(x, str) and x.strip()]
        page = max(int(params.get("page", 1)), 1)
        page_size = max(int(params.get("page_size", 10)), 1)

        if not kw_list:
            return {"data": [], "total": 0, "error": "kw 不能为空"}

        db_path = os.path.join(KB_PATH, kb_name, "kb.db")
        if not os.path.exists(db_path):
            return {"data": [], "total": 0, "error": f"知识库不存在: {db_path}"}

        conn = sqlite3.connect(db_path)

        results = []
        seen = set()

        for kw in kw_list:
            rows = self._search_one_keyword(conn, kw, limit=page_size * 10)

            for filename, chunk_id, content, source in rows:
                key = (filename, chunk_id)
                if key in seen:
                    continue
                seen.add(key)

                score = self._score(content, kw_list, source)
                snippet = self._build_chunk(content, kw_list)

                results.append({
                    "file": filename,
                    "chunk": chunk_id,
                    "snippet": snippet,
                    "score": score,
                    "source": source,
                })

        conn.close()

        results.sort(key=lambda x: x["score"], reverse=True)

        start = (page - 1) * page_size
        end = start + page_size

        return {
            "data": results[start:end],
            "total": len(results),
            "page": page,
            "page_size": page_size,
        }

    def _search_one_keyword(
        self,
        conn: sqlite3.Connection,
        kw: str,
        limit: int
    ) -> List[Tuple[str, str, str, str]]:
        """
        双通道搜索：
        1. FTS5 MATCH
        2. LIKE 兜底

        对中日文语料，LIKE 兜底很重要。
        """
        rows: List[Tuple[str, str, str, str]] = []

        # 先走 FTS
        try:
            fts_rows = conn.execute("""
                SELECT filename, chunk_id, content
                FROM docs
                WHERE docs MATCH ?
                LIMIT ?
            """, (self._escape_fts_query(kw), limit)).fetchall()

            rows.extend([(f, c, content, "fts") for f, c, content in fts_rows])

        except sqlite3.OperationalError as e:
            logger.warning(f"FTS 查询失败，kw={kw}, error={e}")

        # 再走 LIKE，补上 FTS 漏掉的中日文连续文本
        try:
            like_rows = conn.execute("""
                SELECT filename, chunk_id, content
                FROM docs
                WHERE content LIKE ?
                LIMIT ?
            """, (f"%{kw}%", limit)).fetchall()

            rows.extend([(f, c, content, "like") for f, c, content in like_rows])

        except sqlite3.OperationalError as e:
            logger.warning(f"LIKE 查询失败，kw={kw}, error={e}")

        return rows

    def _escape_fts_query(self, kw: str) -> str:
        """
        避免用户输入里的 FTS 特殊字符导致 MATCH 语法报错。
        用双引号包起来，做短语查询。
        """
        kw = kw.replace('"', '""')
        return f'"{kw}"'

    def _score(self, content: str, kw_list: List[str], source: str) -> int:
        base = 0

        for kw in kw_list:
            base += content.count(kw) * 10

        # FTS 命中稍微加权，但 LIKE 命中也保留
        if source == "fts":
            base += 5

        return base

    def _build_chunk(
        self,
        text: str,
        kw_list: List[str],
        min_len: int = 80,
        max_len: int = 300
    ) -> str:
        lines = text.split("\n")

        hit_idx = -1
        for i, line in enumerate(lines):
            if any(kw in line for kw in kw_list):
                hit_idx = i
                break

        if hit_idx == -1:
            return self._highlight(text[:160], kw_list)

        if len(lines[hit_idx]) >= max_len:
            return self._highlight(lines[hit_idx][:max_len], kw_list)

        left = hit_idx
        right = hit_idx
        total_len = len(lines[hit_idx])

        while total_len < min_len:
            expand_left = left > 0
            expand_right = right < len(lines) - 1

            if not expand_left and not expand_right:
                break

            if expand_left:
                left -= 1
                total_len += len(lines[left])

            if total_len >= min_len:
                break

            if expand_right:
                right += 1
                total_len += len(lines[right])

        chunk = "\n".join(lines[left:right + 1])

        if len(chunk) > max_len:
            chunk = self._trim_around_keyword(chunk, kw_list, max_len)

        return self._highlight(chunk, kw_list)

    def _trim_around_keyword(self, text: str, kw_list: List[str], max_len: int) -> str:
        positions = [text.find(kw) for kw in kw_list if kw in text]
        if not positions:
            return text[:max_len]

        pos = min(positions)
        start = max(pos - max_len // 3, 0)
        end = start + max_len

        chunk = text[start:end]

        if start > 0:
            chunk = "..." + chunk

        if end < len(text):
            chunk = chunk + "..."

        return chunk

    def _highlight(self, text: str, kw_list: List[str]) -> str:
        for kw in sorted(kw_list, key=len, reverse=True):
            text = text.replace(kw, f"【{kw}】")
        return text