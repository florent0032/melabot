"""工具 / MCP / 技能 / 记忆 / 知识库 / 插件 / 平台接入 schema。

未完全实现的模块按前向兼容超集设计，后端可返回真实数据或可扩展 stub。
"""

from __future__ import annotations

from typing import Any, List, Optional

from pydantic import BaseModel, Field


# ---------------- Tools ----------------
class ToolDTO(BaseModel):
    name: str
    toolset: str = "default"
    description: str = ""
    parameters: dict[str, Any] = Field(default_factory=dict)
    source: str = "builtin"  # builtin | mcp | plugin | skill
    enabled: bool = True
    icon: Optional[str] = None


# ---------------- MCP ----------------
class MCPServerDTO(BaseModel):
    name: str
    transport: str = "stdio"  # stdio | streamablehttp | sse
    command: Optional[str] = None
    args: List[str] = Field(default_factory=list)
    url: Optional[str] = None
    env: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    disabled: bool = False
    status: str = "unknown"  # unknown | active | failed | disabled
    toolCount: int = 0
    tools: List[str] = Field(default_factory=list)
    error: Optional[str] = None


class MCPServerUpsert(BaseModel):
    name: str
    transport: str = "stdio"
    command: Optional[str] = None
    args: List[str] = Field(default_factory=list)
    url: Optional[str] = None
    env: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    disabled: bool = False


# ---------------- Skills ----------------
class SkillDTO(BaseModel):
    id: str
    name: str
    description: str = ""
    enabled: bool = True
    source: str = "local"  # local | builtin | marketplace
    trigger: str = ""       # 何时触发的描述
    when_to_use: str = ""   # 适用场景描述，用于条件激活
    instructions: str = ""  # skill 正文（前向兼容 harness）
    tools: List[str] = Field(default_factory=list)
    icon: Optional[str] = None
    version: str = "0.1.0"
    status: str = "ready"   # ready | planned（实现中）
    meta: dict[str, Any] = Field(default_factory=dict)


class SkillUpsert(BaseModel):
    name: str
    description: str = ""
    enabled: bool = True
    trigger: str = ""
    when_to_use: str = ""   # 适用场景描述
    instructions: str = ""
    tools: List[str] = Field(default_factory=list)
    icon: Optional[str] = None


# ---------------- Memory ----------------
class MemoryDTO(BaseModel):
    id: str
    userKey: str = "default"
    type: str = "fact"   # fact | preference | profile | episodic
    scope: str = "global"  # global | session
    sessionId: Optional[str] = None
    content: str = ""
    tags: List[str] = Field(default_factory=list)
    importance: int = 3   # 1-5
    createdAt: str = ""
    updatedAt: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)


class MemoryUpsert(BaseModel):
    type: str = "fact"
    scope: str = "global"
    sessionId: Optional[str] = None
    content: str
    tags: List[str] = Field(default_factory=list)
    importance: int = 3


# ---------------- Knowledge Base ----------------
class KBDTO(BaseModel):
    id: str
    name: str
    description: str = ""
    docCount: int = 0
    createdAt: str = ""
    backend: str = "sqlite_fts"
    meta: dict[str, Any] = Field(default_factory=dict)


class KBUpsert(BaseModel):
    name: str
    description: str = ""


class KBDocUpsert(BaseModel):
    title: str = ""
    content: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class KBSearchResult(BaseModel):
    docId: Optional[str] = None
    title: str = ""
    snippet: str = ""
    score: float = 0.0
    metadata: dict[str, Any] = Field(default_factory=dict)


# ---------------- Plugins ----------------
class PluginDTO(BaseModel):
    id: str
    name: str
    description: str = ""
    version: str = "0.1.0"
    author: str = ""
    enabled: bool = False
    status: str = "planned"  # planned（实现中）| installed | active | error
    capabilities: List[str] = Field(default_factory=list)
    icon: Optional[str] = None
    meta: dict[str, Any] = Field(default_factory=dict)


# ---------------- Platform integrations ----------------
class PlatformDTO(BaseModel):
    id: str
    name: str
    kind: str  # qq | wechat | telegram | slack | discord | webhook | feishu
    description: str = ""
    connected: bool = False
    status: str = "planned"  # planned（实现中）| configured | online | offline | error
    icon: Optional[str] = None
    config: dict[str, Any] = Field(default_factory=dict)
    meta: dict[str, Any] = Field(default_factory=dict)


class PlatformUpsert(BaseModel):
    name: Optional[str] = None
    kind: Optional[str] = None
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: Optional[bool] = None
