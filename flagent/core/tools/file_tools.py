"""文件系统工具：读取、写入、编辑、搜索文件。

参考 Hermes Agent / AgentScope 的设计，提供安全、跨平台的文件操作。
"""

from __future__ import annotations

import json
import os
import re
import stat
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from .base import Tool

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

_BINARY_EXTS = {
    ".exe", ".bin", ".so", ".dylib", ".dll", ".o", ".a", ".pyc", ".pyo",
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".ico", ".webp", ".svg",
    ".mp3", ".mp4", ".avi", ".mkv", ".mov", ".wav", ".flac",
    ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".sqlite", ".db", ".woff", ".woff2", ".ttf", ".otf", ".eot",
}

_DEVICE_PATHS = {
    "/dev/zero", "/dev/random", "/dev/urandom", "/dev/stdin",
    "/dev/stdout", "/dev/stderr", "/dev/tty",
}

_SENSITIVE_DIR_PREFIXES = [
    "/etc/", "/boot/", "/usr/lib/systemd/", "/proc/", "/sys/",
    "/private/etc/", "/private/var/", "/var/run/",
]

_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".tox", ".mypy_cache"}

_MAX_READ_CHARS = 100_000
_MAX_LINE_LEN = 2000
_MAX_GLOB_RESULTS = 200
_MAX_GREP_RESULTS = 250
_MAX_GREP_LINE_LEN = 500


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

def _resolve_path(path: str) -> Path:
    """解析路径：支持 ~ 和相对路径。"""
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    return p.resolve()


def _is_binary_file(path: Path) -> bool:
    """根据扩展名判断是否为二进制文件。"""
    return path.suffix.lower() in _BINARY_EXTS


def _is_device_path(path: Path) -> bool:
    """检查是否为设备文件路径。"""
    s = str(path)
    if s in _DEVICE_PATHS:
        return True
    # /proc/*/environ, /proc/*/cmdline, /proc/*/maps
    if re.match(r"^/proc/\d+/(environ|cmdline|maps)$", s):
        return True
    return False


def _is_sensitive_path(path: Path) -> bool:
    """检查是否为敏感系统目录。"""
    s = str(path) + "/"
    return any(s.startswith(prefix) for prefix in _SENSITIVE_DIR_PREFIXES)


def _read_file_content(path: Path) -> str:
    """多编码回退读取文件内容。"""
    for enc in ("utf-8", "utf-8-sig", "gb18030", "shift_jis", "latin-1"):
        try:
            return path.read_text(encoding=enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    raise ValueError(f"无法以任何支持的编码读取文件：{path}")


def _is_text_file(path: Path) -> bool:
    """判断文件是否可能是文本文件（用于 grep 跳过二进制）。"""
    if _is_binary_file(path):
        return False
    # 读前 8192 字节检查 null byte
    try:
        chunk = path.read_bytes()[:8192]
        return b"\x00" not in chunk
    except Exception:
        return False


# ---------------------------------------------------------------------------
# ReadFileTool
# ---------------------------------------------------------------------------

class _ReadFileParams(BaseModel):
    path: str
    offset: int = Field(default=1, ge=1)
    limit: int = Field(default=2000, ge=1, le=2000)


class ReadFileTool(Tool):
    @property
    def name(self) -> str:
        return "read_file"

    @property
    def toolset(self) -> str:
        return "File System"

    @property
    def description(self) -> str:
        return (
            "读取文件内容并返回带行号的文本。"
            "支持 offset/limit 分页（1-indexed），默认最多 2000 行。"
            "自动跳过二进制文件和设备路径。"
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "文件路径（绝对或相对，支持 ~）",
                },
                "offset": {
                    "type": "integer",
                    "description": "起始行号（1-indexed），默认 1",
                    "minimum": 1,
                    "default": 1,
                },
                "limit": {
                    "type": "integer",
                    "description": "最多读取行数，默认 2000，最大 2000",
                    "minimum": 1,
                    "maximum": 2000,
                    "default": 2000,
                },
            },
            "required": ["path"],
        }

    async def execute(self, params: dict[str, Any]) -> dict:
        p = _ReadFileParams.model_validate(params)
        path = _resolve_path(p.path)

        # 安全检查
        if _is_device_path(path):
            return {"error": f"拒绝读取设备路径：{path}"}
        if not path.exists():
            return {"error": f"文件不存在：{path}"}
        if not path.is_file():
            return {"error": f"不是文件：{path}"}
        if _is_binary_file(path):
            return {"error": f"跳过二进制文件：{path}"}

        try:
            content = _read_file_content(path)
        except ValueError as e:
            return {"error": str(e)}

        lines = content.splitlines()
        total_lines = len(lines)

        # 分页
        start = max(0, p.offset - 1)  # 转为 0-indexed
        end = min(start + p.limit, total_lines)
        selected = lines[start:end]

        # 格式化：带行号
        formatted_lines = []
        for i, line in enumerate(selected, start=start + 1):
            if len(line) > _MAX_LINE_LEN:
                line = line[:_MAX_LINE_LEN] + " [truncated]"
            formatted_lines.append(f"{i:6d}\t{line}")

        result = "\n".join(formatted_lines)

        # 总字符数截断
        if len(result) > _MAX_READ_CHARS:
            half = _MAX_READ_CHARS // 2
            result = (
                result[:half]
                + f"\n... (truncated, total {len(result)} chars) ...\n"
                + result[-half:]
            )

        return {
            "path": str(path),
            "total_lines": total_lines,
            "offset": p.offset,
            "limit": p.limit,
            "content": result or "(empty file)",
        }


# ---------------------------------------------------------------------------
# WriteFileTool
# ---------------------------------------------------------------------------

class _WriteFileParams(BaseModel):
    path: str
    content: str


class WriteFileTool(Tool):
    @property
    def name(self) -> str:
        return "write_file"

    @property
    def toolset(self) -> str:
        return "File System"

    @property
    def description(self) -> str:
        return (
            "将内容写入文件。"
            "会自动创建父目录。"
            "拒绝写入敏感系统路径（/etc, /boot, /proc 等）。"
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "文件路径（绝对或相对，支持 ~）",
                },
                "content": {
                    "type": "string",
                    "description": "要写入的内容",
                },
            },
            "required": ["path", "content"],
        }

    async def execute(self, params: dict[str, Any]) -> dict:
        try:
            p = _WriteFileParams.model_validate(params)
        except Exception as e:
            return {
                "error": (
                    f"参数验证失败：{e}\n"
                    f"请确保传入 'path'（字符串）和 'content'（字符串）两个必需参数。"
                    f"你传入的参数：{json.dumps(params, ensure_ascii=False)[:300]}"
                ),
            }
        path = _resolve_path(p.path)

        # 安全检查
        if _is_sensitive_path(path):
            return {"error": f"拒绝写入敏感路径：{path}"}

        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(p.content, encoding="utf-8")
        except Exception as e:
            return {"error": f"写入失败：{e}"}

        return {
            "path": str(path),
            "bytes_written": len(p.content.encode("utf-8")),
            "created_dirs": not path.parent.exists(),  # 已存在则 False（实际已创建）
        }


# ---------------------------------------------------------------------------
# EditFileTool
# ---------------------------------------------------------------------------

class _EditFileParams(BaseModel):
    path: str
    old_string: str
    new_string: str
    replace_all: bool = False


class EditFileTool(Tool):
    @property
    def name(self) -> str:
        return "edit_file"

    @property
    def toolset(self) -> str:
        return "File System"

    @property
    def description(self) -> str:
        return (
            "精确编辑文件：将 old_string 替换为 new_string。"
            "默认要求 old_string 在文件中唯一出现；"
            "设置 replace_all=true 可替换所有匹配项。"
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "文件路径",
                },
                "old_string": {
                    "type": "string",
                    "description": "要替换的原始文本（必须精确匹配）",
                },
                "new_string": {
                    "type": "string",
                    "description": "替换后的文本",
                },
                "replace_all": {
                    "type": "boolean",
                    "description": "是否替换所有匹配项，默认 false（要求唯一匹配）",
                    "default": False,
                },
            },
            "required": ["path", "old_string", "new_string"],
        }

    async def execute(self, params: dict[str, Any]) -> dict:
        p = _EditFileParams.model_validate(params)
        path = _resolve_path(p.path)

        if not path.exists():
            return {"error": f"文件不存在：{path}"}
        if not path.is_file():
            return {"error": f"不是文件：{path}"}
        if _is_binary_file(path):
            return {"error": f"跳过二进制文件：{path}"}

        try:
            content = _read_file_content(path)
        except ValueError as e:
            return {"error": str(e)}

        count = content.count(p.old_string)
        if count == 0:
            return {"error": f"未在文件中找到匹配的文本。请确保 old_string 精确匹配。"}
        if count > 1 and not p.replace_all:
            return {
                "error": f"old_string 在文件中出现 {count} 次。"
                "请提供更精确的上下文使匹配唯一，或设置 replace_all=true。"
            }

        if p.replace_all:
            new_content = content.replace(p.old_string, p.new_string)
            replacements = count
        else:
            new_content = content.replace(p.old_string, p.new_string, 1)
            replacements = 1

        try:
            path.write_text(new_content, encoding="utf-8")
        except Exception as e:
            return {"error": f"写入失败：{e}"}

        return {
            "path": str(path),
            "replacements_made": replacements,
        }


# ---------------------------------------------------------------------------
# GlobFileTool
# ---------------------------------------------------------------------------

class _GlobFileParams(BaseModel):
    pattern: str
    path: str = "."


class GlobFileTool(Tool):
    @property
    def name(self) -> str:
        return "glob_file"

    @property
    def toolset(self) -> str:
        return "File System"

    @property
    def description(self) -> str:
        return (
            "按 glob 模式查找文件。"
            "支持 ** 递归匹配，如 **/*.py。"
            "结果按修改时间排序（最新在前），最多返回 200 条。"
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "glob 模式，如 **/*.py, *.md, src/**/*.ts",
                },
                "path": {
                    "type": "string",
                    "description": "搜索起始目录，默认为当前目录",
                    "default": ".",
                },
            },
            "required": ["pattern"],
        }

    async def execute(self, params: dict[str, Any]) -> dict:
        p = _GlobFileParams.model_validate(params)
        base = _resolve_path(p.path)

        if not base.exists():
            return {"error": f"目录不存在：{base}"}
        if not base.is_dir():
            return {"error": f"不是目录：{base}"}

        try:
            matches = []
            for item in base.glob(p.pattern):
                if item.is_file():
                    try:
                        mtime = item.stat().st_mtime
                        size = item.stat().st_size
                    except OSError:
                        mtime = 0
                        size = 0
                    matches.append({
                        "path": str(item),
                        "size": size,
                        "mtime": mtime,
                    })

            # 按 mtime 降序
            matches.sort(key=lambda x: x["mtime"], reverse=True)
            total = len(matches)
            matches = matches[:_MAX_GLOB_RESULTS]

        except Exception as e:
            return {"error": f"glob 失败：{e}"}

        return {
            "pattern": p.pattern,
            "base": str(base),
            "matches": matches,
            "total": total,
            "truncated": total > _MAX_GLOB_RESULTS,
        }


# ---------------------------------------------------------------------------
# GrepFileTool
# ---------------------------------------------------------------------------

class _GrepFileParams(BaseModel):
    pattern: str
    path: str = "."
    glob: str | None = None
    case_insensitive: bool = False


class GrepFileTool(Tool):
    @property
    def name(self) -> str:
        return "grep_file"

    @property
    def toolset(self) -> str:
        return "File System"

    @property
    def description(self) -> str:
        return (
            "在文件内容中搜索正则表达式。"
            "默认递归搜索，可按 glob 过滤文件类型。"
            "自动跳过二进制文件和 .git/node_modules 等目录。"
            "最多返回 250 条匹配。"
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "正则表达式模式",
                },
                "path": {
                    "type": "string",
                    "description": "搜索起始目录或文件路径，默认当前目录",
                    "default": ".",
                },
                "glob": {
                    "type": "string",
                    "description": "文件名过滤模式，如 *.py, *.ts",
                },
                "case_insensitive": {
                    "type": "boolean",
                    "description": "是否忽略大小写，默认 false",
                    "default": False,
                },
            },
            "required": ["pattern"],
        }

    async def execute(self, params: dict[str, Any]) -> dict:
        p = _GrepFileParams.model_validate(params)
        target = _resolve_path(p.path)

        if not target.exists():
            return {"error": f"路径不存在：{target}"}

        # 编译正则
        try:
            flags = re.IGNORECASE if p.case_insensitive else 0
            regex = re.compile(p.pattern, flags)
        except re.error as e:
            return {"error": f"无效的正则表达式：{e}"}

        matches: list[dict] = []
        total = 0

        try:
            if target.is_file():
                files = [target]
            else:
                files = self._walk_files(target, p.glob)

            for fpath in files:
                if len(matches) >= _MAX_GREP_RESULTS:
                    break
                if not _is_text_file(fpath):
                    continue
                try:
                    content = _read_file_content(fpath)
                except ValueError:
                    continue

                for line_no, line in enumerate(content.splitlines(), 1):
                    if regex.search(line):
                        total += 1
                        if len(matches) < _MAX_GREP_RESULTS:
                            display_line = line[:_MAX_GREP_LINE_LEN]
                            if len(line) > _MAX_GREP_LINE_LEN:
                                display_line += " [truncated]"
                            matches.append({
                                "file": str(fpath),
                                "line_no": line_no,
                                "line": display_line,
                            })
        except Exception as e:
            return {"error": f"搜索失败：{e}"}

        return {
            "pattern": p.pattern,
            "matches": matches,
            "total": total,
            "truncated": total > _MAX_GREP_RESULTS,
        }

    @staticmethod
    def _walk_files(base: Path, glob_pattern: str | None) -> list[Path]:
        """遍历目录获取文件列表，跳过隐藏/无关目录。"""
        files: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(base):
            # 原地修改 dirnames 以跳过隐藏和无关目录
            dirnames[:] = [
                d for d in dirnames
                if not d.startswith(".") and d not in _SKIP_DIRS
            ]
            for fname in filenames:
                fpath = Path(dirpath) / fname
                if glob_pattern and not fpath.match(glob_pattern):
                    continue
                files.append(fpath)
        return files
