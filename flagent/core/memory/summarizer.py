from __future__ import annotations

from typing import TYPE_CHECKING, List

if TYPE_CHECKING:
    from flagent.core.agent.agent import Agent
    from flagent.core.configs.schemas import LLMMessage


# 结构化摘要 prompt：借 AgentScope 的 summary schema
# （task_overview / current_state / discoveries / next_steps / context_to_preserve），
# 让摘要稳定、可续接，而不是发散的自由总结。
SESSION_SUMMARY_PROMPT = """你是一个「对话历史摘要器」。下面是一段较早的多轮对话历史，
请把它压缩成一份结构化摘要，供后续对话继续使用。

严格要求：
1. 只输出摘要本身，不要解释、不要寒暄、不要 markdown 代码块包裹。
2. 保留关键事实、已做的决定、产生的中间结果、未完成的任务。
3. 不要编造历史中不存在的信息。

请按以下结构输出（用简洁中文）：

【任务概述】当前用户在做什么、目标是什么。
【当前状态】已完成的步骤、已得到的结果/文件/数据。
【关键发现】重要事实、约束、踩过的坑及结论。
【待办/下一步】尚未完成的事、阻塞点。
【需保留的上下文】用户偏好、专有名词、之前的承诺等不能丢的信息。

待摘要的历史对话如下：
---
{history_text}
---
"""


def render_messages_for_summary(messages: List["LLMMessage"]) -> str:
    """把 pydantic message 列表渲染成可读文本，供摘要 prompt 使用。"""
    from flagent.core.configs.schemas import TextBlock
    from flagent.core.configs.schemas.tool import ToolUseBlock, ToolResultBlock

    lines: list[str] = []
    for m in messages:
        role = getattr(m, "role", "?").upper()
        parts: list[str] = []
        content = getattr(m, "content", None)
        if isinstance(content, list):
            for block in content:
                if isinstance(block, TextBlock):
                    parts.append(block.text)
                elif isinstance(block, ToolResultBlock):
                    body = block.content
                    parts.append(f"[工具结果 {block.name}]: {body}")
        for tc in getattr(m, "tool_calls", []) or []:
            if isinstance(tc, ToolUseBlock):
                parts.append(f"[调用工具 {tc.name} 参数={tc.input}]")
        if parts:
            lines.append(f"[{role}] " + " ".join(str(p) for p in parts))
    return "\n".join(lines)


def make_llm_summarizer(agent: "Agent"):
    """
    构造一个 summarizer 回调（注入给 SQLiteSessionStore.compact 的 summarize 模式）。
    回调输入旧消息列表，调用 agent 的 provider 生成结构化摘要文本。
    session_db 因此仍然不依赖任何 LLM provider。
    """
    from flagent.core.configs.schemas import SystemMessage, TextBlock
    from flagent.core.utils.message import build_openai_message_list

    async def _summarize(old_messages: List["LLMMessage"]) -> str:
        history_text = render_messages_for_summary(old_messages)
        prompt = SESSION_SUMMARY_PROMPT.format(history_text=history_text)

        # provider.chat 接收 OpenAI 风格 dict，这里转一下。
        openai_messages = build_openai_message_list(
            [SystemMessage(content=[TextBlock(text=prompt)])]
        )

        resp = await agent.provider.chat(
            openai_messages,
            agent.model,
            tools=None,
        )

        content = resp.content
        if isinstance(content, list):
            return content[0] if content else ""
        return content or ""

    return _summarize
