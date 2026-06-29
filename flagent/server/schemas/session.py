"""会话与消息 schema（消息块按多模态超集设计）。"""

from __future__ import annotations

from typing import Any, List, Literal, Optional, Union

from pydantic import BaseModel, Field


# ---- 多模态消息块超集（当前只产出 text / tool_use / tool_result）----
class TextBlockDTO(BaseModel):
    type: Literal["text"] = "text"
    text: str = ""


class ThinkingBlockDTO(BaseModel):
    type: Literal["thinking"] = "thinking"
    text: str = ""


class ImageBlockDTO(BaseModel):
    type: Literal["image"] = "image"
    url: Optional[str] = None
    data: Optional[str] = None
    mediaType: Optional[str] = None


class AudioBlockDTO(BaseModel):
    type: Literal["audio"] = "audio"
    url: Optional[str] = None
    mediaType: Optional[str] = None


class ToolUseBlockDTO(BaseModel):
    type: Literal["tool_use"] = "tool_use"
    id: str = ""
    name: str = ""
    input: dict[str, Any] = Field(default_factory=dict)


class ToolResultBlockDTO(BaseModel):
    type: Literal["tool_result"] = "tool_result"
    name: str = ""
    toolCallId: str = ""
    content: Any = None
    isError: bool = False


MessageBlockDTO = Union[
    TextBlockDTO,
    ThinkingBlockDTO,
    ImageBlockDTO,
    AudioBlockDTO,
    ToolUseBlockDTO,
    ToolResultBlockDTO,
]


class MessageDTO(BaseModel):
    role: str  # user | assistant | system | tool
    blocks: List[MessageBlockDTO] = Field(default_factory=list)
    # 预留：多 agent 时标记由哪个 agent 产出
    agentId: Optional[str] = None
    createdAt: Optional[str] = None


class SessionDTO(BaseModel):
    sessionId: str
    title: str = ""
    model: str = ""
    provider: str = ""
    personaId: str = ""
    inputTokens: int = 0
    outputTokens: int = 0
    totalTokens: int = 0
    createdAt: str = ""
    updatedAt: str = ""
    archived: bool = False
    messageCount: int = 0
    meta: dict[str, Any] = Field(default_factory=dict)


class CreateSessionRequest(BaseModel):
    title: str = ""
    provider: Optional[str] = None
    model: Optional[str] = None
    systemPrompt: Optional[str] = None


class RenameSessionRequest(BaseModel):
    title: str
