from typing import List, Optional, Dict, Union, Any
from dataclasses import dataclass
from datetime import datetime

from .context import AgentContext
from flagent.core.configs.schemas import (
    AssistantMessage,
    SystemMessage,
    UserMessage,
    ToolMessage,
    ToolUseBlock,
    ToolResultBlock,
    TextBlock,
    ImageBlock,
    ContentBlock,
    ImageInput,
    AudioInput,
    TextInput,
    InputContent,
    ToolCallInput,
    ToolResultInput
)


def content_to_block(input: Any):
    if isinstance(input, TextInput) or isinstance(input, TextBlock):
        return TextBlock(text=input.text)
    elif isinstance(input, ToolCallInput) or isinstance(input, ToolUseBlock):
        return ToolUseBlock(id = input.id, name = input.name, input = input.input)
    elif isinstance(input, ToolResultInput) or isinstance(input, ToolResultBlock):
        return ToolResultBlock(
            name=input.name,
            tool_call_id = input.tool_call_id, 
            content = input.content, 
            is_error=input.is_error
            )


async def construct_system_message(input: Any | List[Any]) -> SystemMessage:
    current_time = datetime.time
    
    if not isinstance(input, list):
        content = [content_to_block(input)]
    else:
        content = [content_to_block(single_input) for single_input in input]
    
    return SystemMessage(content=content)

async def construct_user_message(input: Any | List[Any]) -> UserMessage:
    current_time = datetime.time
    
    if not isinstance(input, list):
        content = [content_to_block(input)]
    else:
        content = [content_to_block(single_input) for single_input in input]
    
    return UserMessage(content=content)

async def construct_assistant_message(input: Any | List[Any], call_list: List[ToolUseBlock] = []) -> AssistantMessage:
    current_time = datetime.time
    
    if not isinstance(input, list):
        content = [content_to_block(input)]
        tool_calls = [content_to_block(call) for call in call_list]
    else:
        content = [content_to_block(single_input) for single_input in input]
        tool_calls = [content_to_block(call) for call in call_list]
    
    return AssistantMessage(content=content, tool_calls=tool_calls)

async def construct_tool_message(input: Any | List[Any]) -> ToolMessage:
    current_time = datetime.time
    
    if not isinstance(input, list):
        content = [content_to_block(input)]
    else:
        content = [content_to_block(single_input) for single_input in input]
    
    return ToolMessage(content=content)