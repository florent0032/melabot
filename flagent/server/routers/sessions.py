"""会话管理：增删改查 + 消息历史。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ..deps import current_user_key
from ..schemas.common import ListResponse, OkResponse
from ..schemas.session import (
    CreateSessionRequest,
    MessageDTO,
    RenameSessionRequest,
    SessionDTO,
)
from ..services.session_service import get_session_service

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


@router.get("", response_model=ListResponse[SessionDTO])
async def list_sessions(
    include_archived: bool = False, user_key: str = Depends(current_user_key)
) -> ListResponse[SessionDTO]:
    items = await get_session_service().list(user_key, include_archived=include_archived)
    return ListResponse[SessionDTO](items=items, total=len(items))


@router.post("", response_model=SessionDTO)
async def create_session(
    req: CreateSessionRequest, user_key: str = Depends(current_user_key)
) -> SessionDTO:
    return await get_session_service().create(
        user_key,
        title=req.title,
        model=req.model or "",
        provider=req.provider or "",
    )


@router.delete("", response_model=OkResponse)
async def clear_sessions(user_key: str = Depends(current_user_key)) -> OkResponse:
    """清空当前用户的全部会话（真删，含归档）。"""
    n = await get_session_service().clear_all(user_key)
    return OkResponse(ok=True, message=f"已清空 {n} 个会话")


@router.get("/{session_id}", response_model=SessionDTO)
async def get_session(session_id: str, _: str = Depends(current_user_key)) -> SessionDTO:
    s = await get_session_service().get(session_id)
    if not s:
        raise HTTPException(status_code=404, detail="会话不存在")
    return s


@router.get("/{session_id}/messages", response_model=ListResponse[MessageDTO])
async def get_messages(
    session_id: str, _: str = Depends(current_user_key)
) -> ListResponse[MessageDTO]:
    items = await get_session_service().messages(session_id)
    return ListResponse[MessageDTO](items=items, total=len(items))


@router.patch("/{session_id}", response_model=OkResponse)
async def rename_session(
    session_id: str, req: RenameSessionRequest, _: str = Depends(current_user_key)
) -> OkResponse:
    await get_session_service().rename(session_id, req.title)
    return OkResponse(ok=True)


@router.post("/{session_id}/archive", response_model=OkResponse)
async def archive_session(
    session_id: str, archived: bool = True, _: str = Depends(current_user_key)
) -> OkResponse:
    await get_session_service().archive(session_id, archived)
    return OkResponse(ok=True)


@router.delete("/{session_id}", response_model=OkResponse)
async def delete_session(session_id: str, _: str = Depends(current_user_key)) -> OkResponse:
    await get_session_service().delete(session_id)
    return OkResponse(ok=True)
