"""聊天请求与流式事件 schema。"""

from __future__ import annotations

from typing import Any, List, Literal, Optional

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    message: str
    sessionId: Optional[str] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    systemPrompt: Optional[str] = None
    tools: Optional[List[str]] = None          # 限定可用工具名；None=全部已注册
    mcpServers: Optional[List[str]] = None     # 启用的 MCP server 名
    toolsets: Optional[List[str]] = None       # toolset 白名单；None=全部
    excludeToolsets: Optional[List[str]] = None  # toolset 黑名单；不排除
    schemaMode: Optional[str] = None           # "full" | "light" | "param"
    toolSearch: Optional[Any] = None           # 工具搜索配置；None=auto, True/False, 或 dict
    contextLength: Optional[int] = None        # 上下文窗口大小（token），用于阈值计算
    temperature: Optional[float] = None
    maxTokens: Optional[int] = None
    maxTurns: Optional[int] = 20
    # 预留：多 agent / agentProfile 选择
    agentProfileId: Optional[str] = None
    stream: bool = True


StreamEventType = Literal[
    "status",          # data: {phase, detail}
    "text_delta",      # data: {text}
    "thinking_delta",  # data: {text}
    "tool_call",       # data: {id, name, input}
    "tool_result",     # data: {id, name, content, isError}
    "handoff",         # 预留：data: {fromAgent, toAgent, reason}
    "agent_switch",    # 预留：data: {agentId}
    "reconnecting",    # data: {attempt, error}
    "usage",           # data: {inputTokens, outputTokens, totalTokens}
    "message",         # data: MessageDTO（完整落库的一条）
    "done",            # data: {sessionId, finishReason}
    "error",           # data: {message}
]

# status.phase 取值：thinking | generating | tool_calling | reconnecting | persisting | compacting


class StreamEvent(BaseModel):
    """SSE 事件超集信封。未实现的 type 暂不触发，但前端可提前适配。"""

    type: StreamEventType = "status"
    seq: int = 0
    ts: float = 0.0
    sessionId: Optional[str] = None
    agentId: Optional[str] = None
    data: Any = None

    def sse(self) -> str:
        return f"event: {self.type}\ndata: {self.model_dump_json()}\n\n"
