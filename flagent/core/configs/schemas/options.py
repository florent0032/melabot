from typing import List, Optional, Any
from pydantic import BaseModel
from .tool import LLMToolDef

class LLMChatOptions(BaseModel):
    model: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    tools: List[LLMToolDef] | None = None
    systemPrompt: str | None = None
    abortSignal: Any = None
    timeout: float | None = None
    schema_mode: str = "full"  # "full" | "light" | "param"