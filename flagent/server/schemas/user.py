"""用户与鉴权 schema。"""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field


class UserPreferences(BaseModel):
    """用户偏好（前向兼容：随时加字段不破坏老客户端）。"""

    defaultProvider: Optional[str] = None
    defaultModel: Optional[str] = None
    theme: str = "system"  # light | dark | system
    language: str = "zh"
    systemPrompt: Optional[str] = None
    extra: dict[str, Any] = Field(default_factory=dict)


class UserPublic(BaseModel):
    id: str
    username: str
    displayName: str = ""
    avatar: Optional[str] = None
    role: str = "user"  # user | admin
    createdAt: str = ""
    preferences: UserPreferences = Field(default_factory=UserPreferences)


class RegisterRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=4, max_length=128)
    displayName: str = ""


class LoginRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    accessToken: str
    tokenType: str = "bearer"
    user: UserPublic


class UpdateProfileRequest(BaseModel):
    displayName: Optional[str] = None
    avatar: Optional[str] = None
    preferences: Optional[UserPreferences] = None
