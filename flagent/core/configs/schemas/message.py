from typing import List, Union, Literal
from pydantic import BaseModel, Field
from .tool import ToolUseBlock, ToolResultBlock

class TextBlock(BaseModel):
    type: Literal["text"] = "text"
    text: str = ""


class ImageSource(BaseModel):
    type: Literal["base64", "url"] = "base64"
    media_type: str | None = None
    data: str


class ImageBlock(BaseModel):
    type: Literal["image"] = "image"
    source: ImageSource 


ContentBlock = Union[
    TextBlock,
    ToolUseBlock,
    ToolResultBlock,
    ImageBlock,
]


class BaseMessage(BaseModel):
    role: str

LLMMessage = BaseMessage

class UserMessage(BaseMessage):
    role: Literal["user"] = "user"
    content: List[Union[TextBlock, ImageBlock]]


class SystemMessage(BaseMessage):
    role: Literal["system"] = "system"
    content: List[TextBlock]


class AssistantMessage(BaseMessage):
    role: Literal["assistant"] = "assistant"
    content: List[
        Union[
            TextBlock,
            ImageBlock,
        ]
    ]
    tool_calls: List[ToolUseBlock]


class ToolMessage(BaseMessage):
    role: Literal["tool"] = "tool"
    content: List[ToolResultBlock]