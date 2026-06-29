"""
轻量测试框架（环境无 pytest 时用）。

约定：
- 每个测试模块暴露一个 `TESTS: list[callable]`，元素是无参 async 函数。
- 测试函数内用 assert 断言；抛 Skip 表示「条件不满足，优雅跳过」（如缺 key/缺 npx）。
- 用法见 tests/run_all.py，或单文件 `python -m tests.memory.test_memory`。
"""
from __future__ import annotations

import asyncio
import traceback
from typing import Awaitable, Callable


class Skip(Exception):
    """主动跳过当前用例（非失败）。"""


def skip(reason: str) -> "Skip":
    return Skip(reason)


async def _run_one(fn: Callable[[], Awaitable]) -> tuple[str, str]:
    name = getattr(fn, "__name__", repr(fn))
    try:
        await fn()
        return "PASS", ""
    except Skip as e:
        return "SKIP", str(e)
    except AssertionError as e:
        return "FAIL", f"断言失败: {e}"
    except Exception as e:  # noqa: BLE001
        return "ERROR", f"{type(e).__name__}: {e}\n{traceback.format_exc()}"


async def run_tests(tests: list[Callable[[], Awaitable]], title: str = "") -> tuple[int, int, int]:
    """运行一组用例，打印每条结果，返回 (passed, failed, skipped)。"""
    if title:
        print(f"\n{'=' * 8} {title} {'=' * 8}")

    passed = failed = skipped = 0
    for fn in tests:
        status, info = await _run_one(fn)
        name = getattr(fn, "__name__", repr(fn))
        icon = {"PASS": "✅", "SKIP": "⏭️ ", "FAIL": "❌", "ERROR": "💥"}[status]
        line = f"  {icon} {status:5} {name}"
        if info and status in ("SKIP",):
            line += f"  ({info})"
        print(line)
        if info and status in ("FAIL", "ERROR"):
            for ln in info.splitlines():
                print(f"        {ln}")
        if status == "PASS":
            passed += 1
        elif status == "SKIP":
            skipped += 1
        else:
            failed += 1

    print(f"  ---- {title or 'done'}: {passed} passed, {failed} failed, {skipped} skipped ----")
    return passed, failed, skipped


def main(tests: list[Callable[[], Awaitable]], title: str = "") -> None:
    """供单个测试模块作为脚本直接运行。"""
    p, f, s = asyncio.run(run_tests(tests, title))
    raise SystemExit(1 if f else 0)
