"""注册 / 登录 / 当前用户 / 更新资料。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ..deps import current_user
from ..schemas.user import (
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UpdateProfileRequest,
    UserPublic,
)
from ..security import create_access_token
from ..services.user_service import get_user_service

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", response_model=TokenResponse)
async def register(req: RegisterRequest) -> TokenResponse:
    svc = get_user_service()
    try:
        user = svc.register(req.username, req.password, req.displayName)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    token = create_access_token(user.id, {"username": user.username})
    return TokenResponse(accessToken=token, user=user)


@router.post("/login", response_model=TokenResponse)
async def login(req: LoginRequest) -> TokenResponse:
    svc = get_user_service()
    user = svc.authenticate(req.username, req.password)
    if not user:
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    token = create_access_token(user.id, {"username": user.username})
    return TokenResponse(accessToken=token, user=user)


@router.get("/me", response_model=UserPublic)
async def me(user: UserPublic = Depends(current_user)) -> UserPublic:
    return user


@router.patch("/me", response_model=UserPublic)
async def update_me(
    req: UpdateProfileRequest, user: UserPublic = Depends(current_user)
) -> UserPublic:
    updated = get_user_service().update_profile(
        user.id,
        display_name=req.displayName,
        avatar=req.avatar,
        preferences=req.preferences,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="用户不存在")
    return updated
