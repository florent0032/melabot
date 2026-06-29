from abc import ABC, abstractmethod
from typing import Any, Awaitable, Callable, List, Dict
from dataclasses import dataclass


class Tool(ABC):
    @property
    @abstractmethod
    def name(self) -> str:
        """工具名称，必须唯一"""
        ...
        
    @property
    @abstractmethod
    def toolset(self) -> str:
        """工具所属的工具集名称，用于对工具进行分类和组织"""
        ...
    
    @property
    @abstractmethod
    def description(self) -> str:
        """工具描述，简要说明工具的功能和用途"""
        
    @property
    @abstractmethod
    def parameters(self) -> dict[str, Any]:
        """工具参数的 JSON Schema 定义，描述工具需要哪些输入参数及其类型"""
        ...
        
    @abstractmethod
    async def execute(self, **kwargs: Any) -> Any:
        """执行工具的逻辑，接受参数并返回结果"""
        ...
        
    def to_schema(self) -> dict:
        """将工具转换为 LLM 可理解的 JSON Schema 定义"""
        return {
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            }
        }
        
class LocalFunctionTool(Tool):
    def __init__(self, 
                 func: Callable[..., Awaitable[Any]], 
                 name: str, 
                 description: str, 
                 schema: Dict[str, Any], 
                 toolset: str = "local"
        ):
        self.func = func
        self._name = name
        self._description = description
        self._schema = schema
        self._toolset = toolset

    @property
    def name(self):
        return self._name

    @property
    def toolset(self):
        return self._toolset

    @property
    def description(self):
        return self._description

    @property
    def parameters(self):
        return self._schema

    async def execute(self, **kwargs):
        return await self.func(**kwargs)