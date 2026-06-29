from dataclasses import dataclass
from typing import Union, Any

@dataclass
class TextInput:
    text: str


@dataclass
class ImageInput:
    url: str


@dataclass
class AudioInput:
    path: str
    
@dataclass
class ToolCallInput:
    id: str
    name: str
    input: Any
    
@dataclass
class ToolResultInput:
    name: str
    tool_call_id: str
    content: Any
    is_error: bool = False
    
InputContent = Union[
    TextInput,
    ImageInput,
    AudioInput,
    ToolCallInput,
    ToolResultInput
]