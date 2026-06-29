"""通用响应与能力开关 schema。

所有列表统一 ``{items,total,page,pageSize}``；写操作统一 ``{ok,data}``。
"""

from __future__ import annotations

from typing import Any, Generic, List, Optional, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class ListResponse(BaseModel, Generic[T]):
    items: List[T] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    pageSize: int = 50


class OkResponse(BaseModel, Generic[T]):
    ok: bool = True
    data: Optional[T] = None
    message: Optional[str] = None


class Capabilities(BaseModel):
    """前向兼容能力矩阵：前端据此显示「实现中」徽标而非报错。"""

    chat: bool = True
    streaming: bool = True
    sessions: bool = True
    tools: bool = True
    mcp: bool = True
    knowledgeBase: bool = True
    usage: bool = True
    providers: bool = True
    auth: bool = True
    # 尚未实现（占位 = False），后端补齐后改 True，前端无需改动
    multiAgent: bool = False
    handoff: bool = False
    lifecycle: bool = False
    multimodalInput: bool = False
    multimodalOutput: bool = False
    eventBus: bool = False
    plugins: bool = False
    platforms: bool = False
    skills: bool = False
    memory: bool = False
    harness: bool = False


class MetaInfo(BaseModel):
    name: str = "MelaBot"
    version: str = "0.1.0"
    description: str = "MelaBot —— Mela Mela! Agent 控制台"
    capabilities: Capabilities = Field(default_factory=Capabilities)
    extra: dict[str, Any] = Field(default_factory=dict)
