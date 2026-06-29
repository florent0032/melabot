from typing import Type

from flagent.core.configs.schemas import (
    LLMMessage,
    UserMessage,
    AssistantMessage,
    SystemMessage,
    ToolMessage,
)

MESSAGE_REGISTRY: dict[str, Type[LLMMessage]] = {
    "user": UserMessage,
    "assistant": AssistantMessage,
    "system": SystemMessage,
    "tool": ToolMessage,
}