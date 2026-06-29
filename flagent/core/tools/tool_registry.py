import json
import inspect
from typing import Dict, Callable, Any, List, Optional
import threading
from loguru import logger
import asyncio
import ast
from pathlib import Path
import importlib

from .base import Tool
from flagent.core.configs.schemas import LLMToolDef

def _is_registry_register_call(node: ast.AST) -> bool:
    """Return True when *node* is a ``registry.register(...)`` call expression."""
    if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
        return False
    func = node.value.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "register"
        and isinstance(func.value, ast.Name)
        and func.value.id == "registry"
    )


def _module_registers_tools(module_path: Path) -> bool:
    """Return True when the module contains a top-level ``registry.register(...)`` call.

    Only inspects module-body statements so that helper modules which happen
    to call ``registry.register()`` inside a function are not picked up.
    """
    try:
        source = module_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(module_path))
    except (OSError, SyntaxError):
        return False

    return any(_is_registry_register_call(stmt) for stmt in tree.body)


def discover_builtin_tools(tools_dir: Optional[Path] = None) -> List[str]:
    """Import built-in self-registering tool modules and return their module names."""
    
    base_package = __name__.rsplit(".", 1)[0]
    tools_path = Path(tools_dir) if tools_dir is not None else Path(__file__).resolve().parent
    module_names = [
        f"{base_package}.{path.stem}"
        for path in sorted(tools_path.glob("*.py"))
        if path.name not in {"__init__.py", "tool_registry.py", "mcp.py"}
        and _module_registers_tools(path)
    ]

    imported: List[str] = []
    for mod_name in module_names:
        try:
            importlib.import_module(mod_name)
            imported.append(mod_name)
        except Exception as e:
            logger.warning(f"Could not import tool module {mod_name}: {e}")
    return imported

class ToolRegistry:
    def __init__(self):
        """存储工具函数及其元数据"""
        self._tools: Dict[str, LLMToolDef] = {}
        self._lock = threading.RLock()

    def register(self, 
                 tool: Tool
        ) -> None:
        """装饰器：将函数注册为 Agent 工具"""
        name, description, toolset, input_schema, handler = tool.name, tool.description, tool.toolset, tool.parameters, tool.execute
        env_required = getattr(tool, "env_required", [])
        is_async = inspect.iscoroutinefunction(handler)
        icon = getattr(tool, "icon", "")
        max_result_size_chars = getattr(tool, "max_result_size_chars", None)
        
        with self._lock:
            tool_existed = self._tools.get(name)   
            if tool_existed and tool_existed.toolset:
                logger.error("Tool registration REJECTED, {} from toolset[{}] has been already REGISTERED!!!".format(name, tool_existed.toolset))
                
                return
   
            self._tools[name] = LLMToolDef(
                name=name,
                toolset=toolset,
                input_schema=input_schema,
                handler=handler,
                env_required=env_required,
                is_async=is_async,
                description=description,
                icon=icon,
                max_result_size_chars=max_result_size_chars
            )
        
    def register_def(self, tool_def: LLMToolDef) -> None:
        """直接登记一个已构造好的 LLMToolDef（用于跨 registry 合并，如 MCP 共享库）。

        幂等：已存在同名则跳过。
        """
        with self._lock:
            if tool_def.name in self._tools:
                return
            self._tools[tool_def.name] = tool_def

    def unregister(self, tool_name: str) -> None:
        """从注册表中移除工具"""
        entry = self._tools.pop(tool_name, None)
        
        if entry is None:
            return
        
        toolset_still_exists = any(
           tool.toolset == entry.toolset for tool in self._tools.values()
        )
        
    def get(self, name:str) -> LLMToolDef | None:
        """根据名称获取工具"""
        return self._tools.get(name)
    
    def has(self, name: str) -> bool:
        """检查工具是否已注册"""
        return name in self._tools
    
    def get_openai_style_schema(self) -> List[Dict]:
        result = []

        for tool in self._tools.values():
            definition = {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description or "",
                    "parameters": tool.input_schema or {
                        "type": "object",
                        "properties": {},
                        "required": []
                    }
                }
            }

            result.append(definition)

        return result

    def get_light_schema(self) -> List[Dict]:
        """轻量 Schema：仅名称 + 描述，参数为空对象（节省 token）。"""
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description or "",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
            for tool in self._tools.values()
        ]

    def get_param_schema(self) -> List[Dict]:
        """参数 Schema：仅名称 + 参数，描述为空（关注调用格式时使用）。"""
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": "",
                    "parameters": tool.input_schema or {
                        "type": "object",
                        "properties": {},
                        "required": [],
                    },
                },
            }
            for tool in self._tools.values()
        ]

    def get_schema(self, mode: str = "full") -> List[Dict]:
        """统一入口：根据 mode 返回对应粒度的 Schema。

        mode:
            "full"  — 完整 Schema（名称 + 描述 + 参数）[默认]
            "light" — 轻量 Schema（名称 + 描述，参数为空）
            "param" — 参数 Schema（名称 + 参数，描述为空）
        """
        if mode == "light":
            return self.get_light_schema()
        if mode == "param":
            return self.get_param_schema()
        return self.get_openai_style_schema()
        
    async def execute(self, tool_name: str, params: Dict[str, Any], **kwargs) -> Any:
        """执行指定的工具"""
        entry = self.get(tool_name)
        
        if not entry:
            logger.error("we CAN'T find this tool in the registry...")
            
            return json.dumps({"error":f"Unknown tool: {tool_name}"})
        
        try:
            result = await entry.handler(params) 
        except Exception as e:
            logger.error("ERROR OCCURRED")
        
        return result   
        
    @property
    def tool_names(self):
        return list(self._tools.keys())

    def __len__(self):
        """返回注册工具的数量"""
        return len(self._tools)
    
registry = ToolRegistry()
    
