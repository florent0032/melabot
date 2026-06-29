"""OpenAI 兼容流式调用 —— 已上移到核心。

历史上这里直连 AsyncOpenAI 做 token 流；现在核心 `flagent.core.llm.common`
提供了等价的 `stream_openai_style`，server 的流式路径统一走核心 Agent/AgentRunner。

保留这个薄垫片仅为兼容可能存在的旧引用。
TODO: 确认无其它引用后删除本文件。
"""

from __future__ import annotations

from flagent.core.llm.common import stream_openai_style as stream_openai_chat

__all__ = ["stream_openai_chat"]
