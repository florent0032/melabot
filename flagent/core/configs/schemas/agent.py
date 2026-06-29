from typing import List, Optional, Union, Literal
from pydantic import BaseModel, Field
from .message import LLMMessage
from .response import TokenUsage
from .tool import ToolCallRecord, ToolResultBlock

class AgentInfo(BaseModel):
    name: str
    description: Optional[str] = None
    model: str
    tools: List[str] = Field(default_factory=list)
    
class AgentState(BaseModel):
    state: Literal["idle", "running", "completed","error"] = "idle"
    messages: List[LLMMessage] = Field(default_factory=list)
    tokenUsage: TokenUsage
    error: str
    
class AgentRunResult(BaseModel):
    success: bool
    messages: List[LLMMessage] = Field(default_factory=list)
    tokenUsage: TokenUsage
    output: str | None = None
    toolCalls: List[ToolCallRecord] = Field(default_factory=list)
    session_id: str | None = None
    
class AgentConfig(BaseModel):
    name: str
    model: str
    provider: Optional[Literal["openai", "gemini", "zhipu", "qwen", "grok"]] = None
    baseUrl: Optional[str] = None
    apiKey: Optional[str] = None
    systemPrompt: Optional[str] = None
    tools: Optional[List[str]] = None 
    disallowedTools: Optional[List[str]] = None
    timeOutMs: Optional[int] = None
    temperature: Optional[float] = None
    maxTokens: Optional[int] = None
    maxTurns: Optional[int] = 20
    maxTokenBudget: Optional[int] = None
    
class AgentContextIter(BaseModel):
    session_id: str
    messages: List[LLMMessage] = []
    tool_calls: List[ToolCallRecord] = []
    tool_results: List[ToolResultBlock] = []
    stop_reason: str | None = None
    error: str | None = None