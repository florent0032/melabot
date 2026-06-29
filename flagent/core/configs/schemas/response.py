from typing import List, Dict
from pydantic import BaseModel
from .message import ContentBlock
from .tool import ToolUseBlock

class TokenUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int =0

class LLMResponse(BaseModel):
    id: str
    content: List[str]
    tool_use: List[ToolUseBlock] = []
    model: str
    stop_reason: str
    usage: TokenUsage
