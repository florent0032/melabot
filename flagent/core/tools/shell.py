"""Shell 命令执行工具。

改进点（参考 Hermes Agent / AgentScope）：
- ANSI 转义序列清理
- 跨平台：Linux 用 bash/sh，Windows 用 cmd.exe
- 输出截断采用 40/60 前后保留策略
- 常见退出码人性化提示
- 更合理的环境变量保留
- 更精确的危险命令检测（不再误杀普通 rm -rf）
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from .base import Tool


# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

_MAX_OUTPUT = 10_000
_IS_WINDOWS = sys.platform == "win32"

# ANSI 转义序列清理正则
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]|\x1b\].*?\x07|\x1b\[?\??\d+[hl]")

# 常见退出码含义
_EXIT_CODE_NOTES = {
    1: {  # 通用
        "grep": "未找到匹配项",
        "diff": "文件有差异",
        "test": "条件不成立",
    },
    126: "权限不足或文件不可执行",
    127: "命令未找到",
    130: "被 Ctrl+C 终止 (SIGINT)",
    137: "被 SIGKILL 终止（可能内存不足）",
    139: "段错误 (SIGSEGV)",
    143: "被 SIGTERM 终止",
}


# ---------------------------------------------------------------------------
# Pydantic 参数模型
# ---------------------------------------------------------------------------

class ShellParams(BaseModel):
    command: str
    working_dir: Optional[str] = None
    timeout: Optional[int] = Field(default=60, ge=1, le=600)


# ---------------------------------------------------------------------------
# ShellTool
# ---------------------------------------------------------------------------

class ShellTool(Tool):
    def __init__(
        self,
        timeout: int = 60,
        working_dir: str | None = None,
        restrict_to_workspace: bool = False,
        deny_patterns: List[str] | None = None,
    ):
        self.timeout = timeout
        self.working_dir = working_dir or os.getcwd()
        self.restrict_to_workspace = restrict_to_workspace
        # 危险指令过滤：更精确，避免误杀
        self.deny_patterns = deny_patterns or [
            r":\(\)\s*\{.*\};\s*:",           # fork bomb
            r"\bdd\s+if=.*of=/dev/[a-z]",     # dd 写入设备
            r"\b(shutdown|reboot|poweroff|halt|init\s+0)\b",  # 系统关机
            r"\bmkfs\b",                       # 格式化文件系统
            r"\bmodprobe\b|\brmmod\b",         # 内核模块操作
        ]
        # 额外保护：拒绝操作根目录和 home 目录
        self._DANGEROUS_RM_RE = re.compile(
            r"\brm\b.*\s+(/|~|/\*|/\.\.)\s*$"
        )

    @property
    def name(self) -> str:
        return "execute_shell"

    @property
    def description(self) -> str:
        return (
            "在 shell 中执行命令并返回输出。支持跨平台（Linux/macOS/Windows）。"
            "输出结果超过 10,000 字符时会被截断。"
            "禁止执行破坏性系统命令（关机、格式化、fork bomb 等）。"
        )

    @property
    def toolset(self) -> str:
        return "SYSTEM"

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": (
                        "要执行的 shell 命令。"
                        "始终使用绝对路径（Linux/macOS 以 / 开头，Windows 以盘符如 C:\\ 开头），"
                        "避免使用相对路径。包含空格的路径用双引号包裹。"
                        "禁止使用交互式命令（如 create-next-app 不带参数、npm init 不带 -y、"
                        "git rebase -i 等），因为它们会等待用户输入导致永远卡住。"
                        "请使用非交互式 flag（如 npx create-next-app . --js --eslint --tailwind --app --no-src-dir）。"
                        "多个命令用 && 连接时，确保每个命令都不会阻塞等待输入。"
                    ),
                },
                "working_dir": {
                    "type": "string",
                    "description": (
                        "可选：命令的工作目录（使用绝对路径）。"
                        "比在命令中用 cd 更安全，推荐优先使用此参数。"
                    ),
                },
                "timeout": {
                    "type": "integer",
                    "description": "可选：超时时间（秒），默认 60s，最大 600s",
                    "minimum": 1,
                    "maximum": 600,
                },
            },
            "required": ["command"],
        }

    async def execute(self, params: dict[str, Any]) -> dict:
        params = ShellParams.model_validate(params)

        command = params.command
        effective_timeout = min(params.timeout or self.timeout, 600)

        # 规范化 working_dir：支持 ~ 和相对路径，统一转为绝对路径
        raw_dir = params.working_dir or self.working_dir
        try:
            cwd = str(Path(raw_dir).expanduser().resolve())
        except (OSError, ValueError) as e:
            return {"error": f"working_dir 路径无效: {raw_dir} ({e})", "command": command}

        if not Path(cwd).is_dir():
            return {"error": f"working_dir 目录不存在: {cwd}", "command": command}

        # 1. 安全检查
        guard_error = self._guard_command(command, cwd)
        if guard_error:
            return {"error": guard_error, "command": command}

        # 2. 构建环境
        env = self._build_env()

        # 3. 跨平台执行：用 subprocess_shell 更通用
        try:
            if _IS_WINDOWS:
                shell_executable = env.get("COMSPEC", "cmd.exe")
                args = [shell_executable, "/c", command]
            else:
                shell_executable = shutil.which("bash") or "/bin/sh"
                args = [shell_executable, "-c", command]

            process = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd,
                env=env,
            )

            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(),
                    timeout=effective_timeout,
                )
            except asyncio.TimeoutError:
                process.kill()
                return {
                    "error": f"命令超时（{effective_timeout}s）",
                    "command": command,
                }

            # 4. 处理输出
            stdout_text = stdout.decode("utf-8", errors="replace")
            stderr_text = stderr.decode("utf-8", errors="replace")

            # 清理 ANSI 转义序列
            stdout_text = _ANSI_RE.sub("", stdout_text)
            stderr_text = _ANSI_RE.sub("", stderr_text)

            result_text = stdout_text
            if stderr_text.strip():
                result_text += f"\nSTDERR:\n{stderr_text}"

            # 5. 输出截断：40% 前 + 60% 后（重要信息通常在末尾）
            if len(result_text) > _MAX_OUTPUT:
                head_size = int(_MAX_OUTPUT * 0.4)
                tail_size = _MAX_OUTPUT - head_size
                result_text = (
                    result_text[:head_size]
                    + f"\n... (truncated {len(result_text) - _MAX_OUTPUT} chars) ...\n"
                    + result_text[-tail_size:]
                )

            # 6. 退出码提示
            exit_code = process.returncode
            note = self._exit_code_note(exit_code, command)

            result: dict[str, Any] = {
                "command": command,
                "exit_code": exit_code,
                "output": result_text or "(no output)",
                "working_dir": cwd,
            }
            if note:
                result["note"] = note

            # 7. cd 命令提示：每次 subprocess 独立，cd 不会持久化到下次调用
            if re.match(r"\bcd\b", command.strip()):
                result["note"] = (
                    result.get("note", "") +
                    " 注意：cd 命令不会影响后续命令的工作目录，"
                    "请使用 working_dir 参数或在命令中使用绝对路径。"
                ).strip()

            return result

        except Exception as e:
            return {"error": str(e), "command": command}

    def _guard_command(self, command: str, cwd: str) -> str | None:
        """安全卫士：检查危险模式"""
        cmd_lower = command.lower()

        # 危险指令正则匹配
        for pattern in self.deny_patterns:
            if re.search(pattern, cmd_lower):
                return "Security Error: 检测到危险命令模式。"

        # 保护根目录和 home
        if self._DANGEROUS_RM_RE.search(cmd_lower):
            return "Security Error: 拒绝删除根目录或 home 目录。"

        # 工作空间限制
        if self.restrict_to_workspace:
            if ".." in command:
                return "Security Error: 不允许路径遍历（..）。"
            try:
                requested_path = __import__("pathlib").Path(cwd).resolve()
                root_path = __import__("pathlib").Path(self.working_dir).resolve()
                if root_path not in requested_path.parents and requested_path != root_path:
                    return "Security Error: 工作目录在允许的 workspace 之外。"
            except Exception:
                return "Security Error: 无效的目录路径。"

        return None

    def _build_env(self) -> Dict[str, str]:
        """构建环境变量：保留必要的系统变量，防止敏感信息泄露。"""
        if _IS_WINDOWS:
            sr = os.environ.get("SYSTEMROOT", r"C:\Windows")
            return {
                "SYSTEMROOT": sr,
                "PATH": os.environ.get("PATH", f"{sr}\\system32;{sr}"),
                "COMSPEC": os.environ.get("COMSPEC", f"{sr}\\system32\\cmd.exe"),
                "TEMP": os.environ.get("TEMP", ""),
                "TMP": os.environ.get("TMP", ""),
            }
        # Unix/Linux：保留更多有用的变量
        env = {
            "HOME": os.environ.get("HOME", "/tmp"),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/local/bin"),
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "TERM": "dumb",
        }
        # 可选保留的变量
        for key in ("USER", "SHELL", "XDG_RUNTIME_DIR", "XDG_DATA_DIRS"):
            val = os.environ.get(key)
            if val:
                env[key] = val
        return env

    @staticmethod
    def _exit_code_note(exit_code: int, command: str) -> str | None:
        """为常见非零退出码提供人性化提示。"""
        if exit_code == 0:
            return None

        cmd_first = command.strip().split()[0] if command.strip() else ""
        notes = _EXIT_CODE_NOTES.get(exit_code)
        if isinstance(notes, dict):
            # 检查是否匹配特定命令
            for cmd_key, note in notes.items():
                if cmd_key in cmd_first:
                    return note
            return None
        elif isinstance(notes, str):
            return notes
        return None
