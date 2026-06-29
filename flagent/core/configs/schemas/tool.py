from typing import Dict, Any
from pydantic import BaseModel, Field, ConfigDict
from typing import Literal, List, Dict, Callable

class ToolUseBlock(BaseModel):
    type: Literal["tool_use"] = "tool_use"
    id: str = ""
    name: str = ""
    input: Dict[str, Any] = Field(default_factory=dict)


class ToolResultBlock(BaseModel):
    type: Literal["tool_result"] = "tool_result"
    name: str
    tool_call_id: str = ""
    content: Any = None
    is_error: bool = False
    


class LLMToolDef(BaseModel):
    name: str
    description: str
    input_schema: Dict[str, Any] = Field(default_factory=dict)
    
    handler: Callable

    toolset: str | None = None
    is_async: bool = False
    env_required: list = []
    max_result_size_chars: int | float | None = None
    icon: str | None = None

    
class ToolCallRecord(BaseModel):
    tool_name: str
    input: Any
    output: Any = None
    is_error: bool = False
    duration: float = 0.0
    
class MCPServerConfig(BaseModel):
    """单个 MCP 服务器的配置"""
    command: str = Field(..., description="运行服务器的可执行命令 (例如 'node', 'python')")
    args: List[str] = Field(default_factory=list, description="传递给命令的参数")
    env: Dict[str, str] = Field(
        default_factory=dict, 
        description="环境变量，用于传递 API Keys 等敏感信息"
    )
    
    # 允许额外的字段以兼容不同平台的特殊需求
    model_config = ConfigDict(extra='allow')