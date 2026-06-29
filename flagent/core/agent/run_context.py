from typing import Generic, TypeVar, Any
from dataclasses import dataclass, field
from flagent.core.configs.schemas import LLMMessage, TokenUsage
from uuid import uuid4


# T = TypeVar("T")

TContext = TypeVar("TContext")


@dataclass
class RunContextWrapper(Generic[TContext]):
    context: TContext
    context_threshold: int = 50000
    single_message_summarize_at: float = 0.75
    max_items_len: int = 80
    session_id: str = field(default_factory=lambda: str(uuid4()))
    
    tool_timeout: int = 120
    
    usage: TokenUsage = field(default_factory=TokenUsage)
    
    