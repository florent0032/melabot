"""Skill 触发匹配器。

当用户发消息时，检查是否应自动激活某个 skill。
当前只实现规则匹配（关键词），不涉及 LLM 调用。

用法:
    matcher = TriggerMatcher(skills)
    matched = matcher.match_rules("帮我深度调研 LangGraph")
    # -> [Skill(name="deep-research", ...)]
"""

from __future__ import annotations

import re
from typing import List

from .skill import Skill


def _extract_keywords(text: str) -> list[str]:
    """从 skill 的 when_to_use / trigger 字段提取关键词。

    分割符：逗号、顿号、分号、斜杠、"或"、"和"。
    去除空白和过短的词（<2 字符）。
    """
    if not text:
        return []
    # 按常见分隔符拆分
    parts = re.split(r"[,，、；;／/|]", text)
    keywords = []
    for part in parts:
        # 进一步按"或"、"和"拆分
        sub_parts = re.split(r"[或和]", part)
        for sp in sub_parts:
            word = sp.strip()
            if len(word) >= 2:
                keywords.append(word)
    return keywords


class TriggerMatcher:
    """基于关键词的 skill 触发匹配器。

    只处理 trigger_mode="auto" 的 skills。
    """

    def __init__(self, skills: List[Skill]):
        # 只保留 auto 模式的 skills
        self._auto_skills = [s for s in skills if s.trigger_mode == "auto"]

    def match_rules(self, user_message: str) -> List[Skill]:
        """规则匹配：检查用户消息中是否包含 skill 的关键词。

        匹配逻辑：
        1. 从 skill 的 when_to_use 和 trigger 字段提取关键词
        2. 检查用户消息是否包含任一关键词
        3. 按命中关键词数排序（命中越多越相关）

        Returns:
            匹配的 skills 列表（按相关度排序）。无匹配时返回空列表。
        """
        if not self._auto_skills or not user_message:
            return []

        results: list[tuple[Skill, int]] = []

        for skill in self._auto_skills:
            # 提取关键词
            keywords = _extract_keywords(skill.when_to_use) + _extract_keywords(skill.trigger)
            if not keywords:
                continue

            # 计算命中数
            hits = sum(1 for kw in keywords if kw in user_message)
            if hits > 0:
                results.append((skill, hits))

        # 按命中数降序排序
        results.sort(key=lambda x: x[1], reverse=True)
        return [skill for skill, _ in results]
