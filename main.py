from flagent.core.llm import LLMFactory
from flagent.core.configs.schemas import LLMMessage, LLMChatOptions, TextBlock
from flagent.core.agent import Agent, AgentRunner

# openai_adapter_cls = LLMFactory.create("openai")
zhipu_adapter_cls = LLMFactory.create("zhipu")
# gemini_adapter_cls = LLMFactory.create("gemini")

async def test_order_mdl(provider = "zhipu", model = "glm-4.5-air"):
    agent = Agent()

if __name__ == "__main__":
    ...

