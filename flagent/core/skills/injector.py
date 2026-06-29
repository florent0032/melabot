"""Skill 指令注入器。

将触发的 skill 完整指令注入到系统 prompt 中。
注入后 LLM 会按照 skill 的工作流程执行。

用法:
    injector = SkillInjector()
    new_prompt = injector.inject_as_system(matched_skills, original_prompt)
"""

from __future__ import annotations

from typing import List

from .skill import Skill


class SkillInjector:
    """将触发的 skill 指令注入到对话上下文中。"""

    def inject_as_system(
        self,
        skills: List[Skill],
        system_prompt: str,
    ) -> str:
        """将 skill 指令作为系统 prompt 扩展注入。

        在 system_prompt 末尾追加 <active-skills> 块，
        包含完整 instructions + tools 声明。

        Args:
            skills: 要注入的 skills 列表（由 TriggerMatcher 匹配得到）
            system_prompt: 原始系统 prompt

        Returns:
            注入后的新系统 prompt（不修改原始字符串）
        """
        if not skills:
            return system_prompt

        active_block = "\n\n<active-skills>\n"
        for skill in skills:
            active_block += f"## Active Skill: {skill.display}\n"
            active_block += f"{skill.instructions}\n"
            if skill.tools:
                active_block += f"\nRequired tools: {', '.join(skill.tools)}\n"
            active_block += "\n"
        active_block += "</active-skills>"

        return system_prompt + active_block
