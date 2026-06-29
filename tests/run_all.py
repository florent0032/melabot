"""
统一测试入口（无 pytest 时用）。

用法：
    python -m tests.run_all                  # 跑全部
    python -m tests.run_all memory tools     # 只跑指定模块
    python -m tests.run_all --offline        # 跳过需要网络的模块（llm/部分 runner）

模块清单见 MODULES。每个测试模块需暴露 `TESTS: list[async callable]`。
"""
from __future__ import annotations

import asyncio
import importlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests._harness import run_tests

# 模块名 -> (import 路径, 标题, 是否需要网络)
MODULES = {
    "memory": ("tests.memory.test_memory", "memory", False),
    "context": ("tests.context.test_context", "context", False),
    "tools": ("tests.tools.test_tools", "tools", False),
    "mcp": ("tests.mcp.test_mcp", "mcp", False),
    "runner": ("tests.agent.test_runner", "runner", True),
    "llm": ("tests.llm.test_model_health", "model-health", True),
}


async def main(selected: list[str], offline: bool) -> int:
    names = selected or list(MODULES.keys())
    total_p = total_f = total_s = 0
    summary = []

    for name in names:
        if name not in MODULES:
            print(f"未知模块: {name}（可选: {', '.join(MODULES)}）")
            continue
        import_path, title, needs_net = MODULES[name]
        if offline and needs_net:
            print(f"\n======== {title} ======== (offline 跳过)")
            summary.append((title, "skipped(offline)"))
            continue

        mod = importlib.import_module(import_path)
        p, f, s = await run_tests(mod.TESTS, title)
        total_p += p
        total_f += f
        total_s += s
        summary.append((title, f"{p} passed, {f} failed, {s} skipped"))

    print("\n" + "=" * 40)
    print("汇总：")
    for title, info in summary:
        print(f"  - {title:14} {info}")
    print(f"  TOTAL: {total_p} passed, {total_f} failed, {total_s} skipped")
    print("=" * 40)
    return 1 if total_f else 0


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    offline = "--offline" in sys.argv
    raise SystemExit(asyncio.run(main(args, offline)))
