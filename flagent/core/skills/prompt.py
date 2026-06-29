"""Skill 注入 system prompt 的构建函数。

遵循渐进式披露原则：只注入 name + description + path，
完整 instructions 不注入（由 LLM 通过 read_file 工具按需加载）。
"""

from __future__ import annotations

from typing import List

from .skill import Skill


def build_skills_prompt(skills: List[Skill]) -> str:
    """将 Skill 列表格式化为 system prompt 块。

    只包含元数据（名称、描述、文件路径），不含完整指令。
    返回空字符串如果无 skill。
    """
    if not skills:
        return ""

    lines = [
        "## 可用技能",
        "",
        "你拥有以下专业技能——可复用的指令包，存储在 SKILL.md 文件中。",
        "",
    ]

    for skill in skills:
        icon = f" {skill.icon}" if skill.icon else ""
        lines.append(f"- **{skill.display}**{icon}: {skill.description}")
        if skill.when_to_use:
            lines.append(f"  适用场景: {skill.when_to_use}")
        lines.append(f"  文件: `{skill.path}`")

    lines.extend([
        "",
        "### 技能规则",
        "1. **按需加载** — 使用技能前，必须先用 read_file 工具读取对应的 SKILL.md 文件。",
        "2. **渐进加载** — 只加载 SKILL.md 中明确引用的额外文件。",
        "3. **工具协调** — 技能本身不是工具；按 SKILL.md 中的指令调用相关工具完成任务。",
        "4. **最小集** — 当多个技能匹配时，选择最相关的 1-2 个。",
    ])

    return "\n".join(lines)


def build_active_skills_prompt(skills: List[Skill]) -> str:
    """构建激活 skills 的完整指令块（注入系统 prompt）。

    与 build_skills_prompt 的区别：
    - build_skills_prompt: 只注入元数据（name + description + path）
    - build_active_skills_prompt: 注入完整 instructions + tools 声明

    用于 TriggerMatcher 匹配后的指令注入。
    返回空字符串如果无 skill。
    """
    if not skills:
        return ""

    lines = ["<active-skills>"]

    for skill in skills:
        lines.append(f"## Active Skill: {skill.display}")
        lines.append(skill.instructions)
        if skill.tools:
            lines.append(f"\nRequired tools: {', '.join(skill.tools)}")
        lines.append("")

    lines.append("</active-skills>")

    return "\n".join(lines)
