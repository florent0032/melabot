"""Skill 模块：SKILL.md 文件加载与数据模型。"""

from .skill import Skill
from .loader import SkillLoader
from .prompt import build_skills_prompt, build_active_skills_prompt
from .trigger import TriggerMatcher
from .injector import SkillInjector

__all__ = [
    "Skill",
    "SkillLoader",
    "build_skills_prompt",
    "build_active_skills_prompt",
    "TriggerMatcher",
    "SkillInjector",
]
