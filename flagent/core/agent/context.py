from flagent.core.configs.schemas import LLMMessage
from flagent.core.llm import LLMAdapter

class AgentContext:
    """AgentContext holds the conversation history and metadata for an agent session."""

    def __init__(self, 
                 adapter: LLMAdapter,
                 
        ):
        self.provider = adapter