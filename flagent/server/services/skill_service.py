"""技能服务：SKILL.md 文件系统 + skills.json 状态持久化。

数据源优先级：
  1. skills/ 目录下的 SKILL.md 文件（主数据源）
  2. .config/skills.json 中的 enabled 状态覆盖和用户自建 skill 元数据

CRUD 操作会同步更新文件系统和 JSON。
"""

from __future__ import annotations

import io
import json
import re
import shutil
import zipfile
from pathlib import Path
from typing import Dict, List, Optional
from uuid import uuid4

from flagent.core.skills import Skill, SkillLoader
from ..config import SKILLS_DIR, SKILLS_FILE, ensure_dirs
from ..schemas.advanced import SkillDTO, SkillUpsert
from loguru import logger


def _load_overrides() -> Dict[str, dict]:
    """从 skills.json 加载状态覆盖（enabled 等）。"""
    if not SKILLS_FILE.exists():
        return {}
    try:
        raw = json.loads(SKILLS_FILE.read_text(encoding="utf-8"))
        result = {}
        for s in raw.get("skills", []):
            sid = s.get("id", "")
            if sid:
                result[sid] = s
        return result
    except Exception:
        return {}


def _save_overrides(overrides: Dict[str, dict]) -> None:
    """保存状态覆盖到 skills.json。"""
    ensure_dirs()
    data = {"skills": list(overrides.values())}
    SKILLS_FILE.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _skill_to_dto(skill: Skill, override: dict | None = None) -> SkillDTO:
    """将 core Skill 转为 server SkillDTO，合并 override 状态。"""
    if override:
        enabled = override.get("enabled", skill.enabled)
        return SkillDTO(
            id=skill.name,  # 目录名作为唯一 ID
            name=override.get("name", skill.display),  # 显示名称
            description=override.get("description", skill.description),
            enabled=enabled,
            source=override.get("source", skill.source),
            trigger=override.get("trigger", skill.trigger),
            when_to_use=override.get("when_to_use", skill.when_to_use),
            instructions=skill.instructions,
            tools=override.get("tools", skill.tools),
            icon=override.get("icon", skill.icon),
            version=override.get("version", skill.version),
            status=skill.status,
            meta=skill.meta,
        )
    return SkillDTO(
        id=skill.name,  # 目录名作为唯一 ID
        name=skill.display,  # 显示名称
        description=skill.description,
        enabled=skill.enabled,
        source=skill.source,
        trigger=skill.trigger,
        when_to_use=skill.when_to_use,
        instructions=skill.instructions,
        tools=skill.tools,
        icon=skill.icon,
        version=skill.version,
        status=skill.status,
        meta=skill.meta,
    )


def _write_skill_md(skill_dir: Path, data: SkillUpsert, skill_id: str) -> None:
    """将 SkillUpsert 写入 SKILL.md 文件。"""
    skill_dir.mkdir(parents=True, exist_ok=True)
    md_file = skill_dir / "SKILL.md"

    # 构建 frontmatter
    lines = ["---"]
    lines.append(f"name: {data.name}")
    if data.description:
        lines.append(f"description: {data.description}")
    if data.trigger:
        lines.append(f"trigger: {data.trigger}")
    if data.when_to_use:
        lines.append(f"when_to_use: {data.when_to_use}")
    if data.tools:
        tools_str = ", ".join(data.tools)
        lines.append(f"tools: [{tools_str}]")
    if data.icon:
        lines.append(f"icon: {data.icon}")
    lines.append("---")
    lines.append("")

    # 正文：使用 instructions 字段，如果没有则用默认模板
    if data.instructions:
        lines.append(data.instructions)
    else:
        lines.append(f"# {data.name}\n\n（在此编写技能指令...）")

    md_file.write_text("\n".join(lines), encoding="utf-8")


class SkillService:
    """技能管理服务。

    - list / get：从文件系统加载，合并 JSON 中的 enabled 状态
    - create：创建 SKILL.md 文件 + JSON 条目
    - update：更新 SKILL.md 文件 + JSON 条目
    - set_enabled：仅更新 JSON 中的 enabled 状态
    - delete：删除 SKILL.md 文件 + JSON 条目
    """

    def __init__(self) -> None:
        self._loader = SkillLoader(SKILLS_DIR)

    def list(self) -> List[SkillDTO]:
        """列出所有 skill（文件系统 + JSON 状态合并）。"""
        overrides = _load_overrides()
        skills = self._loader.scan()

        # 文件系统中存在的 skill
        seen = set()
        result = []
        for skill in skills:
            override = overrides.get(skill.name)
            result.append(_skill_to_dto(skill, override))
            seen.add(skill.name)

        # JSON 中存在但文件系统中没有的（用户自建、尚未生成文件、或已删除）
        for sid, override in overrides.items():
            if sid not in seen:
                # 这是一个仅在 JSON 中的 skill（可能是旧格式或用户自建）
                result.append(SkillDTO(
                    id=sid,
                    name=override.get("name", sid),
                    description=override.get("description", ""),
                    enabled=override.get("enabled", True),
                    source=override.get("source", "local"),
                    trigger=override.get("trigger", ""),
                    instructions=override.get("instructions", ""),
                    tools=override.get("tools", []),
                    icon=override.get("icon"),
                    version=override.get("version", "0.1.0"),
                    status=override.get("status", "ready"),
                    meta=override.get("meta", {}),
                ))

        return sorted(result, key=lambda s: s.name)

    def get(self, skill_id: str) -> Optional[SkillDTO]:
        """获取单个 skill。"""
        overrides = _load_overrides()

        # 先从文件系统加载
        skill = self._loader.get(skill_id)
        if skill:
            return _skill_to_dto(skill, overrides.get(skill_id))

        # fallback 到 JSON
        override = overrides.get(skill_id)
        if override:
            return SkillDTO(
                id=skill_id,
                name=override.get("name", skill_id),
                description=override.get("description", ""),
                enabled=override.get("enabled", True),
                source=override.get("source", "local"),
                trigger=override.get("trigger", ""),
                instructions=override.get("instructions", ""),
                tools=override.get("tools", []),
                icon=override.get("icon"),
                version=override.get("version", "0.1.0"),
                status=override.get("status", "ready"),
                meta=override.get("meta", {}),
            )

        return None

    @staticmethod
    def _slugify(name: str) -> str:
        """将名称转为 URL 友好的 ID。"""
        # 如果已经是英文 slug 格式，直接使用
        if re.match(r"^[a-z0-9][a-z0-9-]*$", name):
            return name
        # 否则用 uuid 截断
        return uuid4().hex[:8]

    def create(self, data: SkillUpsert) -> SkillDTO:
        """创建新 skill（写入 SKILL.md + JSON）。"""
        skill_id = self._slugify(data.name)
        skill_dir = SKILLS_DIR / skill_id

        if self._loader.exists(skill_id):
            raise ValueError(f"技能已存在: {skill_id}")

        # 写入 SKILL.md
        _write_skill_md(skill_dir, data, skill_id)

        # 更新 JSON
        overrides = _load_overrides()
        overrides[skill_id] = {
            "id": skill_id,
            "name": data.name,
            "description": data.description,
            "enabled": data.enabled,
            "source": "local",
            "trigger": data.trigger,
            "tools": data.tools,
            "icon": data.icon,
            "version": "0.1.0",
            "status": "ready",
        }
        _save_overrides(overrides)

        # 重新加载并返回
        skill = self._loader.get(skill_id)
        if skill:
            return _skill_to_dto(skill, overrides.get(skill_id))

        # fallback
        return SkillDTO(
            id=skill_id,
            name=data.name,
            description=data.description,
            enabled=data.enabled,
            source="local",
            status="ready",
        )

    def update(self, skill_id: str, data: SkillUpsert) -> Optional[SkillDTO]:
        """更新 skill（SKILL.md + JSON）。"""
        skill_dir = SKILLS_DIR / skill_id

        # 更新 SKILL.md（如果目录存在）
        if skill_dir.is_dir():
            _write_skill_md(skill_dir, data, skill_id)

        # 更新 JSON
        overrides = _load_overrides()
        existing = overrides.get(skill_id, {})
        existing.update({
            "id": skill_id,
            "name": data.name,
            "description": data.description,
            "trigger": data.trigger,
            "when_to_use": data.when_to_use,
            "tools": data.tools,
            "icon": data.icon,
        })
        if data.instructions is not None:
            existing["instructions"] = data.instructions
        overrides[skill_id] = existing
        _save_overrides(overrides)

        return self.get(skill_id)

    def set_enabled(self, skill_id: str, enabled: bool) -> Optional[SkillDTO]:
        """启用/禁用 skill（仅更新 JSON 状态）。"""
        overrides = _load_overrides()

        if skill_id not in overrides:
            # 如果 JSON 中没有记录，先检查文件系统
            skill = self._loader.get(skill_id)
            if not skill:
                return None
            overrides[skill_id] = {"id": skill_id, "name": skill.display}

        overrides[skill_id]["enabled"] = enabled
        _save_overrides(overrides)

        return self.get(skill_id)

    def delete(self, skill_id: str) -> bool:
        """删除 skill（SKILL.md 文件 + JSON 条目）。"""
        deleted = False

        # 删除文件系统中的 skill 目录
        skill_dir = SKILLS_DIR / skill_id
        if skill_dir.is_dir():
            shutil.rmtree(skill_dir)
            deleted = True

        # 删除 JSON 中的条目
        overrides = _load_overrides()
        if skill_id in overrides:
            del overrides[skill_id]
            _save_overrides(overrides)
            deleted = True

        return deleted

    def record_usage(self, skill_id: str, used_at: str) -> None:
        """记录一次技能使用（更新 JSON 中的 meta.use_count 和 meta.last_used_at）。"""
        overrides = _load_overrides()
        if skill_id not in overrides:
            overrides[skill_id] = {"id": skill_id}

        meta = overrides[skill_id].get("meta", {})
        meta["use_count"] = meta.get("use_count", 0) + 1
        meta["last_used_at"] = used_at
        overrides[skill_id]["meta"] = meta
        _save_overrides(overrides)

    def get_usage(self, skill_id: str) -> dict:
        """获取技能使用统计。"""
        overrides = _load_overrides()
        meta = overrides.get(skill_id, {}).get("meta", {})
        return {
            "use_count": meta.get("use_count", 0),
            "last_used_at": meta.get("last_used_at", ""),
        }

    def export_skill(self, skill_id: str) -> bytes:
        """将 skill 目录打包为 ZIP 文件，返回 bytes。

        包含 SKILL.md 及目录下所有文件（脚本、模板、引用等）。
        """
        skill_dir = SKILLS_DIR / skill_id
        if not skill_dir.is_dir():
            raise ValueError(f"技能目录不存在: {skill_id}")

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for file_path in skill_dir.rglob("*"):
                if file_path.is_file():
                    arcname = file_path.relative_to(skill_dir)
                    zf.write(file_path, arcname)
        return buf.getvalue()

    def import_skill(self, zip_data: bytes, overwrite: bool = False) -> SkillDTO:
        """从 ZIP 数据导入单个 skill。

        ZIP 根目录应包含 SKILL.md 文件。
        目录名取 SKILL.md frontmatter 中的 name，或 ZIP 内顶层目录名。
        """
        results = self.import_skills(zip_data, overwrite=overwrite)
        if not results:
            raise ValueError("ZIP 中未找到可导入的技能")
        return results[0]

    def import_skills(self, zip_data: bytes, overwrite: bool = False) -> List[SkillDTO]:
        """从 ZIP 数据导入 skill（支持多技能包）。

        支持两种 ZIP 结构：
        1. 单技能：<root>/SKILL.md 或 <root>/<sub>/SKILL.md
        2. 多技能：<root>/skills/<name>/SKILL.md（如 GitHub 下载的 skills-main.zip）
        """
        from flagent.core.skills.loader import _parse_frontmatter

        buf = io.BytesIO(zip_data)
        with zipfile.ZipFile(buf, "r") as zf:
            all_skill_mds = [
                n for n in zf.namelist()
                if (n.endswith("SKILL.md") or n.endswith("skill.md"))
                and not n.startswith("__MACOSX")
            ]

            if not all_skill_mds:
                raise ValueError("ZIP 中未找到 SKILL.md 文件")

            # 检测多技能结构：存在 skills/<name>/SKILL.md 模式
            multi_skill_paths = [
                p for p in all_skill_mds
                if "/skills/" in p and p.count("/") >= 2
            ]

            if len(multi_skill_paths) >= 2:
                # 多技能包：每个 skills/<name>/SKILL.md 单独导入
                return self._import_multi_skill(zf, multi_skill_paths, overwrite)
            else:
                # 单技能包：用第一个找到的 SKILL.md
                return [self._import_single_skill(zf, all_skill_mds[0], overwrite)]

    def _import_single_skill(
        self, zf: zipfile.ZipFile, skill_md_path: str, overwrite: bool
    ) -> SkillDTO:
        """从已打开的 ZIP 中导入单个 skill。"""
        from flagent.core.skills.loader import _parse_frontmatter

        md_content = zf.read(skill_md_path).decode("utf-8")
        meta, body = _parse_frontmatter(md_content)

        # 确定技能 ID：优先用 SKILL.md 所在的直接父目录名
        parts = skill_md_path.split("/")
        # 找到 SKILL.md 的直接父目录名
        skill_id = None
        for i in range(len(parts) - 1, 0, -1):
            if parts[i].lower() in ("skill.md", "skil.md"):
                continue
            skill_id = parts[i - 1] if i > 0 else parts[0]
            break
        if not skill_id:
            skill_id = self._slugify(meta.get("name", "imported-skill"))

        # 如果 SKILL.md 在顶层（没有子目录），用 frontmatter name
        if len(parts) == 1:
            skill_id = self._slugify(meta.get("name", "imported-skill"))

        # 确定 SKILL.md 所在的 ZIP 内前缀（用于提取同目录文件）
        skill_md_dir = "/".join(skill_md_path.split("/")[:-1])
        prefix = skill_md_dir + "/" if skill_md_dir else ""

        skill_dir = SKILLS_DIR / skill_id
        if skill_dir.exists() and not overwrite:
            raise ValueError(f"技能已存在: {skill_id}，设置 overwrite=True 可覆盖")

        if skill_dir.exists():
            shutil.rmtree(skill_dir)
        skill_dir.mkdir(parents=True, exist_ok=True)

        # 提取属于该 skill 的文件（同一目录下的所有文件）
        for name in zf.namelist():
            if name.endswith("/"):
                continue
            if prefix:
                if not name.startswith(prefix):
                    continue
                rel_path = name[len(prefix):]
            else:
                # 顶层文件，直接取文件名
                rel_path = name.split("/")[-1] if "/" in name else name
            if not rel_path:
                continue
            target = skill_dir / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(name))

        skill = self._loader.get(skill_id)
        if not skill:
            raise ValueError(f"导入后无法加载技能: {skill_id}")

        return _skill_to_dto(skill)

    def _import_multi_skill(
        self, zf: zipfile.ZipFile, skill_md_paths: List[str], overwrite: bool
    ) -> List[SkillDTO]:
        """从多技能 ZIP 中分别导入每个 skill。"""
        results: List[SkillDTO] = []
        errors: List[str] = []

        for md_path in skill_md_paths:
            try:
                # 提取该 skill 的直接父目录名作为 ID
                parts = md_path.split("/")
                # 找到 SKILL.md 所在目录的名称
                skill_id = None
                for i in range(len(parts)):
                    if parts[i].lower() in ("skill.md", "skil.md") and i > 0:
                        skill_id = parts[i - 1]
                        break
                if not skill_id:
                    continue

                # 确定该 skill 在 ZIP 中的目录前缀
                skill_md_dir = "/".join(md_path.split("/")[:-1])
                prefix = skill_md_dir + "/" if skill_md_dir else ""

                skill_dir = SKILLS_DIR / skill_id
                if skill_dir.exists() and not overwrite:
                    errors.append(f"{skill_id}: 已存在，跳过")
                    continue

                if skill_dir.exists():
                    shutil.rmtree(skill_dir)
                skill_dir.mkdir(parents=True, exist_ok=True)

                # 提取属于该 skill 的文件
                file_count = 0
                for name in zf.namelist():
                    if name.endswith("/"):
                        continue
                    if not name.startswith(prefix):
                        continue
                    rel_path = name[len(prefix):]
                    if not rel_path:
                        continue
                    target = skill_dir / rel_path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(zf.read(name))
                    file_count += 1

                skill = self._loader.get(skill_id)
                if skill:
                    results.append(_skill_to_dto(skill))
                    logger.info("导入技能: {} ({} 个文件)", skill_id, file_count)
                else:
                    errors.append(f"{skill_id}: 导入后无法加载")

            except Exception as e:
                errors.append(f"{md_path}: {e}")
                logger.warning("导入技能失败: {} - {}", md_path, e)

        if errors:
            logger.warning("部分技能导入失败: {}", errors)

        return results

    def list_skill_files(self, skill_id: str) -> list[dict]:
        """列出 skill 目录中的所有文件。"""
        skill_dir = SKILLS_DIR / skill_id
        if not skill_dir.is_dir():
            raise ValueError(f"技能目录不存在: {skill_id}")

        files = []
        for f in sorted(skill_dir.rglob("*")):
            if f.is_file():
                rel = f.relative_to(skill_dir)
                files.append({
                    "path": str(rel),
                    "size": f.stat().st_size,
                })
        return files

    def get_skill_file(self, skill_id: str, file_path: str) -> str:
        """读取 skill 目录中的指定文件内容。"""
        skill_dir = SKILLS_DIR / skill_id
        target = skill_dir / file_path
        if not target.is_file():
            raise ValueError(f"文件不存在: {file_path}")
        # 安全检查：防止路径穿越
        if not target.resolve().is_relative_to(skill_dir.resolve()):
            raise ValueError("非法路径")
        return target.read_text(encoding="utf-8")

    def update_skill_file(self, skill_id: str, file_path: str, content: str) -> None:
        """更新 skill 目录中的指定文件内容。"""
        skill_dir = SKILLS_DIR / skill_id
        target = skill_dir / file_path
        # 安全检查
        if not target.resolve().is_relative_to(skill_dir.resolve()):
            raise ValueError("非法路径")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


_skill_service: SkillService | None = None


def get_skill_service() -> SkillService:
    global _skill_service
    if _skill_service is None:
        _skill_service = SkillService()
    return _skill_service
