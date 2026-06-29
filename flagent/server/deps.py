"""依赖注入：当前用户解析 + 各服务单例。"""

from __future__ import annotations

from typing import Optional

from fastapi import Depends, Header, HTTPException, status

from .config import get_settings
from .schemas.user import UserPublic
from .security import decode_token
from .services.user_service import get_user_service


async def current_user(
    authorization: Optional[str] = Header(default=None),
) -> UserPublic:
    """从 Bearer token 解析用户；匿名模式下回落到 default 账户。"""
    settings = get_settings()
    token: Optional[str] = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()

    if token:
        payload = decode_token(token)
        if payload and payload.get("sub"):
            user = get_user_service().get_public(payload["sub"])
            if user:
                return user
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="登录态无效或已过期"
        )

    if settings.allow_anonymous:
        user = get_user_service().get_public("default")
        if user:
            return user

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED, detail="需要登录"
    )


def current_user_key(user: UserPublic = Depends(current_user)) -> str:
    return user.id
