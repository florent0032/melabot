"""用户服务：SQLite users 表 + 偏好。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from uuid import uuid4

from ..db import get_db
from ..schemas.user import UserPreferences, UserPublic
from ..security import hash_password, verify_password


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class UserService:
    def __init__(self) -> None:
        self.db = get_db()
        self._init()

    def _init(self) -> None:
        self.db.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                display_name TEXT DEFAULT '',
                avatar TEXT,
                role TEXT DEFAULT 'user',
                preferences TEXT DEFAULT '{}',
                created_at TEXT NOT NULL
            )
            """
        )
        # 保证存在一个 default 账户（单用户/匿名模式用），无密码登录入口
        if not self.db.query_one("SELECT id FROM users WHERE username = ?", ("default",)):
            self.db.execute(
                "INSERT INTO users (id, username, password_hash, display_name, role, preferences, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("default", "default", hash_password(uuid4().hex), "本地用户", "admin", "{}", _now()),
            )

    def _row_to_public(self, row) -> UserPublic:
        prefs = json.loads(row["preferences"] or "{}")
        return UserPublic(
            id=row["id"],
            username=row["username"],
            displayName=row["display_name"] or "",
            avatar=row["avatar"],
            role=row["role"] or "user",
            createdAt=row["created_at"] or "",
            preferences=UserPreferences(**prefs) if prefs else UserPreferences(),
        )

    def get_by_username(self, username: str):
        return self.db.query_one("SELECT * FROM users WHERE username = ?", (username,))

    def get_public(self, user_key: str) -> UserPublic | None:
        row = self.db.query_one("SELECT * FROM users WHERE id = ?", (user_key,))
        return self._row_to_public(row) if row else None

    def register(self, username: str, password: str, display_name: str = "") -> UserPublic:
        if self.get_by_username(username):
            raise ValueError("用户名已存在")
        uid = uuid4().hex
        self.db.execute(
            "INSERT INTO users (id, username, password_hash, display_name, role, preferences, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (uid, username, hash_password(password), display_name or username, "user", "{}", _now()),
        )
        return self.get_public(uid)  # type: ignore[return-value]

    def authenticate(self, username: str, password: str) -> UserPublic | None:
        row = self.get_by_username(username)
        if not row or not verify_password(password, row["password_hash"]):
            return None
        return self._row_to_public(row)

    def update_profile(
        self,
        user_key: str,
        display_name: str | None = None,
        avatar: str | None = None,
        preferences: UserPreferences | None = None,
    ) -> UserPublic | None:
        row = self.db.query_one("SELECT * FROM users WHERE id = ?", (user_key,))
        if not row:
            return None
        new_display = display_name if display_name is not None else row["display_name"]
        new_avatar = avatar if avatar is not None else row["avatar"]
        new_prefs = (
            preferences.model_dump_json()
            if preferences is not None
            else (row["preferences"] or "{}")
        )
        self.db.execute(
            "UPDATE users SET display_name = ?, avatar = ?, preferences = ? WHERE id = ?",
            (new_display, new_avatar, new_prefs, user_key),
        )
        return self.get_public(user_key)


_user_service: UserService | None = None


def get_user_service() -> UserService:
    global _user_service
    if _user_service is None:
        _user_service = UserService()
    return _user_service
