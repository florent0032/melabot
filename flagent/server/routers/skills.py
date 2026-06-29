"""技能管理（前向兼容）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from fastapi.responses import Response

from ..deps import current_user_key
from ..schemas.advanced import SkillDTO, SkillUpsert
from ..schemas.common import ListResponse, OkResponse
from ..services.skill_service import get_skill_service

router = APIRouter(prefix="/api/skills", tags=["skills"])


@router.get("", response_model=ListResponse[SkillDTO])
async def list_skills(_: str = Depends(current_user_key)) -> ListResponse[SkillDTO]:
    items = get_skill_service().list()
    return ListResponse[SkillDTO](items=items, total=len(items))


@router.post("", response_model=SkillDTO)
async def create_skill(req: SkillUpsert, _: str = Depends(current_user_key)) -> SkillDTO:
    return get_skill_service().create(req)


@router.put("/{skill_id}", response_model=SkillDTO)
async def update_skill(
    skill_id: str, req: SkillUpsert, _: str = Depends(current_user_key)
) -> SkillDTO:
    s = get_skill_service().update(skill_id, req)
    if not s:
        raise HTTPException(status_code=404, detail="技能不存在")
    return s


@router.post("/{skill_id}/toggle", response_model=SkillDTO)
async def toggle_skill(
    skill_id: str, enabled: bool, _: str = Depends(current_user_key)
) -> SkillDTO:
    s = get_skill_service().set_enabled(skill_id, enabled)
    if not s:
        raise HTTPException(status_code=404, detail="技能不存在")
    return s


@router.delete("/{skill_id}", response_model=OkResponse)
async def delete_skill(skill_id: str, _: str = Depends(current_user_key)) -> OkResponse:
    ok = get_skill_service().delete(skill_id)
    return OkResponse(ok=ok, message="已删除" if ok else "不存在")


@router.get("/autocomplete")
async def autocomplete_skills(prefix: str = "") -> list[dict]:
    """返回匹配前缀的技能列表，用于前端 slash command 自动补全。

    每个条目包含 id, name, description, icon，供前端展示选择面板。
    """
    skills = get_skill_service().list()
    result = []
    for s in skills:
        if not s.enabled:
            continue
        # 匹配 id 或 name 的前缀
        if prefix and not (s.id.startswith(prefix) or s.name.startswith(prefix)):
            continue
        result.append({
            "id": s.id,
            "name": s.name,
            "description": s.description,
            "icon": s.icon,
        })
    return result


# ---- 使用统计 ----

@router.get("/{skill_id}/usage")
async def get_skill_usage(skill_id: str) -> dict:
    """获取技能使用统计。"""
    return get_skill_service().get_usage(skill_id)


# ---- 文件管理 ----

@router.get("/{skill_id}/files")
async def list_skill_files(skill_id: str) -> list[dict]:
    """列出 skill 目录中的文件。"""
    try:
        return get_skill_service().list_skill_files(skill_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/{skill_id}/file")
async def get_skill_file(skill_id: str, path: str) -> dict:
    """读取 skill 目录中的指定文件。"""
    try:
        content = get_skill_service().get_skill_file(skill_id, path)
        return {"path": path, "content": content}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/{skill_id}/file")
async def update_skill_file(skill_id: str, path: str, content: str) -> OkResponse:
    """更新 skill 目录中的指定文件。"""
    try:
        get_skill_service().update_skill_file(skill_id, path, content)
        return OkResponse(ok=True, message="已更新")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ---- 导入导出 ----

@router.get("/{skill_id}/download")
async def download_skill(skill_id: str) -> Response:
    """下载 skill 为 ZIP 文件。"""
    try:
        zip_data = get_skill_service().export_skill(skill_id)
        return Response(
            content=zip_data,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{skill_id}.zip"'},
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/upload", response_model=list[SkillDTO])
async def upload_skill(
    file: UploadFile = File(...),
    overwrite: bool = False,
) -> list[SkillDTO]:
    """从 ZIP 文件导入 skill（支持多技能包）。

    单技能 ZIP 返回包含一个元素的列表；
    多技能 ZIP（如 skills-main.zip）自动拆分导入，返回所有成功导入的技能。
    """
    if not file.filename or not file.filename.endswith(".zip"):
        raise HTTPException(status_code=400, detail="请上传 .zip 文件")
    try:
        data = await file.read()
        return get_skill_service().import_skills(data, overwrite=overwrite)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
