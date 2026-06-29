"""Skill 数据模型。

Skill 是一组 Markdown 指令/流程/知识，不是可执行函数。
通过 SKILL.md 文件（YAML frontmatter + Markdown 正文）定义。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Skill:
    """核心 Skill 数据模型，对应一个 SKILL.md 文件。"""

    name: str                    # 唯一标识（目录名，用于 API 和查找）
    description: str             # 一行描述
    path: str                    # SKILL.md 文件绝对路径
    display_name: str = ""       # 显示名称（frontmatter 中的 name，如"深度研究"）
    instructions: str = ""       # Markdown 正文（不含 frontmatter）
    enabled: bool = True
    source: str = "local"        # local | builtin | plugin
    trigger: str = ""            # 何时触发的描述
    when_to_use: str = ""        # 适用场景描述，用于条件激活
    tools: list[str] = field(default_factory=list)  # 关联工具名
    icon: str | None = None
    version: str = "0.1.0"
    status: str = "ready"        # ready | planned
    meta: dict = field(default_factory=dict)  # frontmatter 扩展字段

    # --- Skill Harness 字段 ---
    trigger_mode: str = "manual"  # manual | auto | slash
    #   manual: 仅通过 view_skill 或 /slash 触发（默认，向后兼容）
    #   auto:   TriggerMatcher 自动匹配触发
    #   slash:  仅 /slash 命令触发
    lifecycle: str = "active"     # active | stale | archived
    #   active:   正常使用中（默认）。新创建的 skill 自动为此状态。
    #   stale:    陈旧。超过 30 天未使用的 skill 自动转为此状态。
    #             仍可正常使用，但在 skill 列表中会标记为"不活跃"。
    #   archived: 已归档。超过 90 天未使用的 skill 自动转为此状态。
    #             不会出现在 skill 列表中，不会被自动触发。
    #             可通过手动恢复（reactivate）回到 active 状态。
    #   状态转换: active --(30天未用)--> stale --(90天未用)--> archived
    #            archived --(手动恢复 / 重新使用)--> active
    created_at: str | None = None  # 创建时间（ISO 格式，如 "2026-06-09T18:00:00Z"）

    @property
    def id(self) -> str:
        """兼容 SkillDTO 的 id 字段，取 name 作为唯一标识。"""
        return self.name

    @property
    def display(self) -> str:
        """返回显示名称（优先 display_name，fallback 到 name）。"""
        return self.display_name or self.name

    def to_dict(self) -> dict:
        """序列化为 dict（兼容 SkillDTO 格式）。"""
        return {
            "id": self.name,
            "name": self.display,
            "description": self.description,
            "enabled": self.enabled,
            "source": self.source,
            "trigger": self.trigger,
            "when_to_use": self.when_to_use,
            "instructions": self.instructions,
            "tools": self.tools,
            "icon": self.icon,
            "version": self.version,
            "status": self.status,
            "meta": self.meta,
            "trigger_mode": self.trigger_mode,
            "lifecycle": self.lifecycle,
            "created_at": self.created_at,
        }
