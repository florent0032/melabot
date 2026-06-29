"""Skill 查看工具：让 LLM 读取 SKILL.md 完整指令。

遵循渐进式披露原则：
- System prompt 只注入 name + description（由 build_skills_prompt 负责）
- LLM 决定使用某技能时，调用本工具获取完整 instructions
- LLM 按 instructions 中的指引调用相关工具完成任务
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional

from loguru import logger

from flagent.core.tools.base import Tool
from flagent.core.skills.skill import Skill

# 使用回调类型：接收 (skill_name, timestamp) 无返回值
UsageCallback = Callable[[str, str], Awaitable[None]]


class SkillViewerTool(Tool):
    """让 LLM 读取指定技能的完整指令。"""

    def __init__(
        self,
        skills: List[Skill],
        on_used: Optional[UsageCallback] = None,
    ):
        # 双向映射：name → Skill，display_name → Skill
        self._skills: Dict[str, Skill] = {}
        # 保持 name 到原始 Skill 的映射（用于去重遍历）
        self._canonical: Dict[str, Skill] = {}
        for s in skills:
            self._canonical[s.name] = s
            self._skills[s.name] = s
            if s.display_name and s.display_name != s.name:
                self._skills[s.display_name] = s
        self._on_used = on_used

    @property
    def name(self) -> str:
        return "view_skill"

    @property
    def toolset(self) -> str:
        return "skills"

    @property
    def description(self) -> str:
        return (
            "读取指定技能的完整指令。"
            "调用后返回该技能的 SKILL.md 全文内容，包括详细的工作流程和注意事项。"
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "skill_name": {
                    "type": "string",
                    "description": "技能名称，如 'deep-research' 或 '深度研究'",
                }
            },
            "required": ["skill_name"],
        }

    async def execute(self, **kwargs: Any) -> Any:
        skill_name = kwargs.get("skill_name", "")
        if not skill_name:
            return {"error": "请提供 skill_name 参数"}

        skill = self._skills.get(skill_name)
        if not skill:
            available = sorted(self._canonical.keys())
            return {
                "error": f"未找到技能: {skill_name}",
                "available": available,
            }

        # 记录使用统计（异步，不阻塞返回）
        if self._on_used:
            try:
                now = datetime.now(timezone.utc).isoformat()
                await self._on_used(skill.name, now)
            except Exception as e:
                logger.warning("记录 skill 使用统计失败: {}", e)

        logger.debug("SkillViewerTool: 加载技能 '{}'", skill.name)
        return {
            "skill": skill.name,
            "display_name": skill.display,
            "description": skill.description,
            "instructions": skill.instructions,
            "tools": skill.tools,
        }
