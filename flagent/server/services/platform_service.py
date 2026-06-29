"""平台接入服务：.config/platforms.json（接入平台尚未实现，前向兼容）。"""

from __future__ import annotations

import json
from typing import List, Optional

from ..config import PLATFORMS_FILE, ensure_dirs
from ..schemas.advanced import PlatformDTO, PlatformUpsert

_CATALOG = [
    PlatformDTO(id="qq", name="QQ", kind="qq", description="QQ 机器人接入", icon="🐧", status="planned"),
    PlatformDTO(id="wechat", name="微信", kind="wechat", description="微信公众号 / 个人号", icon="💬", status="planned"),
    PlatformDTO(id="telegram", name="Telegram", kind="telegram", description="Telegram Bot", icon="✈️", status="planned"),
    PlatformDTO(id="slack", name="Slack", kind="slack", description="Slack App", icon="💼", status="planned"),
    PlatformDTO(id="discord", name="Discord", kind="discord", description="Discord Bot", icon="🎮", status="planned"),
    PlatformDTO(id="feishu", name="飞书", kind="feishu", description="飞书机器人", icon="🛫", status="planned"),
    PlatformDTO(id="webhook", name="Webhook", kind="webhook", description="通用 Webhook 接入", icon="🪝", status="planned"),
]


def _load_state() -> dict:
    ensure_dirs()
    if PLATFORMS_FILE.exists():
        try:
            return json.loads(PLATFORMS_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save_state(state: dict) -> None:
    ensure_dirs()
    PLATFORMS_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


class PlatformService:
    def list(self) -> List[PlatformDTO]:
        state = _load_state()
        out = []
        for p in _CATALOG:
            saved = state.get(p.id, {})
            out.append(
                p.model_copy(
                    update={
                        "connected": bool(saved.get("connected", False)),
                        "status": saved.get("status", p.status),
                        "config": saved.get("config", {}),
                    }
                )
            )
        return out

    def get(self, platform_id: str) -> Optional[PlatformDTO]:
        return next((p for p in self.list() if p.id == platform_id), None)

    def update(self, platform_id: str, data: PlatformUpsert) -> Optional[PlatformDTO]:
        if platform_id not in {p.id for p in _CATALOG}:
            return None
        state = _load_state()
        entry = state.setdefault(platform_id, {})
        if data.config:
            entry["config"] = data.config
        if data.enabled is not None:
            entry["connected"] = data.enabled
            entry["status"] = "configured" if data.enabled else "offline"
        _save_state(state)
        return self.get(platform_id)


_platform_service: PlatformService | None = None


def get_platform_service() -> PlatformService:
    global _platform_service
    if _platform_service is None:
        _platform_service = PlatformService()
    return _platform_service
