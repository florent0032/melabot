"""SKILL.md 文件加载器。

扫描 skills/ 目录，解析 YAML frontmatter + Markdown 正文，
返回 Skill 实例列表。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional

from loguru import logger
from .skill import Skill

# YAML frontmatter 正则：匹配 --- 开头和结尾之间的内容
_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", re.DOTALL)

# frontmatter 字段到 Skill 属性的映射
_FIELD_MAP = {
    "name": "name",
    "description": "description",
    "trigger": "trigger",
    "when_to_use": "when_to_use",
    "tools": "tools",
    "icon": "icon",
    "version": "version",
    "status": "status",
    "source": "source",
}


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    """解析 YAML frontmatter，返回 (metadata_dict, body)。

    不依赖 PyYAML，用简单的行解析处理常见的 key: value 和 key: [list] 格式。
    """
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return {}, text

    raw_fm = match.group(1)
    body = text[match.end():]
    meta: dict = {}

    for line in raw_fm.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            continue

        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()

        if not value:
            meta[key] = ""
            continue

        # 解析 YAML 列表：[a, b, c]
        if value.startswith("[") and value.endswith("]"):
            items = [v.strip().strip("\"'") for v in value[1:-1].split(",") if v.strip()]
            meta[key] = items
        # 解析布尔值
        elif value.lower() in ("true", "yes"):
            meta[key] = True
        elif value.lower() in ("false", "no"):
            meta[key] = False
        # 解析数字
        elif value.isdigit():
            meta[key] = int(value)
        # 去掉引号
        else:
            meta[key] = value.strip("\"'")

    return meta, body.strip()


def _parse_skill_file(file_path: Path, source: str = "local") -> Optional[Skill]:
    """解析单个 SKILL.md 文件为 Skill 实例。"""
    try:
        text = file_path.read_text(encoding="utf-8")
    except Exception as e:
        logger.warning("读取 SKILL.md 失败: {} - {}", file_path, e)
        return None

    meta, body = _parse_frontmatter(text)

    # 目录名作为唯一 ID，frontmatter name 作为显示名
    dir_name = file_path.parent.name
    display_name = meta.get("name", "")
    description = meta.get("description", "")

    # 如果 description 为空，尝试从正文第一行提取
    if not description and body:
        first_line = body.split("\n", 1)[0].strip()
        # 去掉 Markdown 标题前缀
        description = re.sub(r"^#+\s*", "", first_line)[:200]

    return Skill(
        name=dir_name,
        display_name=display_name,
        description=description,
        path=str(file_path),
        instructions=body,
        enabled=True,  # 默认启用，由外层根据 skills.json 覆盖
        source=meta.get("source", source),
        trigger=meta.get("trigger", ""),
        when_to_use=meta.get("when_to_use", ""),
        tools=meta.get("tools", []),
        icon=meta.get("icon"),
        version=meta.get("version", "0.1.0"),
        status=meta.get("status", "ready"),
        meta={k: v for k, v in meta.items() if k not in _FIELD_MAP},
    )


class SkillLoader:
    """从文件系统加载 SKILL.md 文件。

    支持的目录结构：
        skills/
          skill-name/
            SKILL.md
    """

    def __init__(self, skills_root: str | Path):
        self._root = Path(skills_root)

    @property
    def root(self) -> Path:
        return self._root

    def scan(self, source: str = "local") -> List[Skill]:
        """扫描 skills/ 目录，返回所有有效的 Skill 列表。"""
        if not self._root.is_dir():
            return []

        skills: list[Skill] = []
        for skill_dir in sorted(self._root.iterdir()):
            if not skill_dir.is_dir():
                continue

            # 支持 SKILL.md（标准）和 skill.md（兼容）
            md_file = skill_dir / "SKILL.md"
            if not md_file.exists():
                md_file = skill_dir / "skill.md"
            if not md_file.exists():
                continue

            skill = _parse_skill_file(md_file, source=source)
            if skill:
                skills.append(skill)
                logger.debug("加载 skill: {} ({})", skill.name, skill.path)

        return skills

    def get(self, name: str, source: str = "local") -> Optional[Skill]:
        """按名称获取单个 Skill。"""
        skill_dir = self._root / name
        if not skill_dir.is_dir():
            return None

        md_file = skill_dir / "SKILL.md"
        if not md_file.exists():
            md_file = skill_dir / "skill.md"
        if not md_file.exists():
            return None

        return _parse_skill_file(md_file, source=source)

    def exists(self, name: str) -> bool:
        """检查指定名称的 Skill 是否存在。"""
        skill_dir = self._root / name
        return skill_dir.is_dir() and (
            (skill_dir / "SKILL.md").exists() or (skill_dir / "skill.md").exists()
        )
