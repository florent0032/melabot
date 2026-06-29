"""会话服务：封装 core 的 SessionManager，并把 core 消息转成前端 MessageDTO。"""

from __future__ import annotations

from typing import List, Optional

from flagent.core.configs.schemas import (
    AssistantMessage,
    SystemMessage,
    TextBlock,
    ToolMessage,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)
from flagent.core.memory.session_manager import SessionManager

from ..config import DB_FILE
from ..schemas.session import (
    MessageDTO,
    SessionDTO,
    TextBlockDTO,
    ToolResultBlockDTO,
    ToolUseBlockDTO,
)


def _meta_to_dto(meta, message_count: int = 0) -> SessionDTO:
    return SessionDTO(
        sessionId=meta.session_id,
        title=meta.title,
        model=meta.model,
        provider=str(meta.meta.get("provider", "")) if meta.meta else "",
        personaId=meta.persona_id,
        inputTokens=meta.input_tokens,
        outputTokens=meta.output_tokens,
        totalTokens=meta.total_tokens,
        createdAt=meta.created_at,
        updatedAt=meta.updated_at,
        archived=meta.archived,
        messageCount=message_count,
        meta=meta.meta or {},
    )


def _message_to_dto(msg) -> Optional[MessageDTO]:
    """core 的 pydantic 消息 → 前端 MessageDTO。system 消息不展示。"""
    role = getattr(msg, "role", None)
    if role == "system":
        return None

    blocks: list = []
    content = getattr(msg, "content", []) or []
    for blk in content:
        if isinstance(blk, TextBlock):
            if blk.text:
                blocks.append(TextBlockDTO(text=blk.text))
        elif isinstance(blk, ToolResultBlock):
            blocks.append(
                ToolResultBlockDTO(
                    name=blk.name,
                    toolCallId=blk.tool_call_id,
                    content=blk.content,
                    isError=blk.is_error,
                )
            )

    if isinstance(msg, AssistantMessage):
        for tc in getattr(msg, "tool_calls", []) or []:
            if isinstance(tc, ToolUseBlock):
                blocks.append(
                    ToolUseBlockDTO(id=tc.id, name=tc.name, input=tc.input)
                )

    if not blocks:
        return None
    return MessageDTO(role=role or "assistant", blocks=blocks)


class SessionService:
    def __init__(self) -> None:
        self.manager = SessionManager(db_path=str(DB_FILE))

    async def list(self, user_key: str, include_archived: bool = False) -> List[SessionDTO]:
        metas = await self.manager.list(
            user_key=user_key, include_archived=include_archived
        )
        out: List[SessionDTO] = []
        for m in metas:
            try:
                size = await self.manager.get_store(m.session_id).size()
            except Exception:
                size = 0
            out.append(_meta_to_dto(m, message_count=size))
        return out

    async def create(
        self,
        user_key: str,
        title: str = "",
        model: str = "",
        provider: str = "",
    ) -> SessionDTO:
        meta = await self.manager.new(
            user_key=user_key, title=title or "新对话", model=model
        )
        if provider:
            meta.meta["provider"] = provider
            await self.manager._update_fields(  # noqa: SLF001
                meta.session_id, meta=__import__("json").dumps(meta.meta, ensure_ascii=False)
            )
        return _meta_to_dto(meta)

    async def get(self, session_id: str) -> Optional[SessionDTO]:
        meta = await self.manager.get_meta(session_id)
        if not meta:
            return None
        try:
            size = await self.manager.get_store(session_id).size()
        except Exception:
            size = 0
        return _meta_to_dto(meta, message_count=size)

    async def messages(self, session_id: str) -> List[MessageDTO]:
        store = self.manager.get_store(session_id)
        raw = await store.load()
        out: List[MessageDTO] = []
        for m in raw:
            dto = _message_to_dto(m)
            if dto:
                out.append(dto)
        return out

    async def rename(self, session_id: str, title: str) -> None:
        await self.manager.rename(session_id, title)

    async def archive(self, session_id: str, archived: bool = True) -> None:
        await self.manager.archive(session_id, archived)

    async def delete(self, session_id: str) -> None:
        await self.manager.delete(session_id)

    async def clear_all(self, user_key: str) -> int:
        """删除某用户的全部会话（含归档），返回删除数量。"""
        metas = await self.manager.list(user_key=user_key, include_archived=True)
        for m in metas:
            await self.manager.delete(m.session_id)
        return len(metas)


_session_service: SessionService | None = None


def get_session_service() -> SessionService:
    global _session_service
    if _session_service is None:
        _session_service = SessionService()
    return _session_service
