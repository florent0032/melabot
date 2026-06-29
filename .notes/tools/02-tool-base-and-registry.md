# Tool 基类与 ToolRegistry

## Tool 抽象基类

所有工具的根类，定义在 `flagent/core/tools/base.py`：

```python
class Tool(ABC):
    @property
    @abstractmethod
    def name(self) -> str:        # 工具唯一标识
    @property
    @abstractmethod
    def toolset(self) -> str:     # 所属工具集（用于分类过滤）
    @property
    @abstractmethod
    def description(self) -> str: # 功能描述（LLM 用来理解工具用途）
    @property
    @abstractmethod
    def parameters(self) -> dict[str, Any]:  # JSON Schema 参数定义
    @abstractmethod
    async def execute(self, **kwargs) -> Any: # 执行逻辑
    def to_schema(self) -> dict:  # 转为 OpenAI function calling 格式
```

### 设计要点

1. **属性而非方法**：name/description/parameters 都是 `@property`，工具元数据在实例化时就确定
2. **异步执行**：`execute()` 是 async，支持 I/O 密集操作（文件读写、HTTP 请求、数据库查询）
3. **JSON Schema 参数**：`parameters` 返回标准 JSON Schema dict，直接被 OpenAI function calling 使用
4. **toolset 分组**：通过 `toolset` 属性实现工具集级别的白/黑名单过滤

### 示例：WeatherTool

```python
class WeatherTool(Tool):
    @property
    def name(self) -> str:
        return "get_weather"

    @property
    def toolset(self) -> str:
        return "For testing"

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "city": {"type": "string", "description": "要查询天气的城市名称"}
            },
            "required": ["city"]
        }

    async def execute(self, params: Dict[str, Any]) -> Dict[str, Any]:
        city = params.get("city")
        return {"city": city, "temperature": "25°C", "condition": "晴朗"}
```

**注意**：`execute()` 接收单个 `params` dict（而非 `**kwargs`），这是所有内置工具的统一约定。`params` 对应 LLM 传入的 `arguments` 对象。

## LocalFunctionTool

将任意 async callable 包装为 Tool 实例：

```python
class LocalFunctionTool(Tool):
    def __init__(self,
                 func: Callable[..., Awaitable[Any]],
                 name: str,
                 description: str,
                 schema: Dict[str, Any],
                 toolset: str = "local"):
        self.func = func
        # ... 其余属性直接存储

    async def execute(self, **kwargs):
        return await self.func(**kwargs)
```

用途：快速将一个函数注册为工具，无需创建完整的 Tool 子类。

## LLMToolDef

注册表内部存储的工具定义（Pydantic 模型），定义在 `flagent/core/configs/schemas/tool.py`：

```python
class LLMToolDef(BaseModel):
    name: str
    description: str
    input_schema: Dict[str, Any]      # JSON Schema
    handler: Callable                  # execute() 函数引用
    toolset: str | None = None
    is_async: bool = False
    env_required: list = []            # 需要的环境变量
    max_result_size_chars: int | None = None
    icon: str | None = None
```

`ToolRegistry.register(tool)` 将 `Tool` 实例转换为 `LLMToolDef` 存储：

```python
def register(self, tool: Tool) -> None:
    name, description, toolset = tool.name, tool.description, tool.toolset
    input_schema, handler = tool.parameters, tool.execute
    is_async = inspect.iscoroutinefunction(handler)
    icon = getattr(tool, "icon", "")

    self._tools[name] = LLMToolDef(
        name=name, toolset=toolset, input_schema=input_schema,
        handler=handler, is_async=is_async, description=description, icon=icon
    )
```

## ToolRegistry

注册中心，定义在 `flagent/core/tools/tool_registry.py`。全局单例 `registry` 在模块末尾创建。

### 核心 API

```python
class ToolRegistry:
    def register(tool: Tool)          # 注册 Tool 实例
    def register_def(tool_def)        # 直接注册 LLMToolDef（MCP 共享）
    def unregister(tool_name: str)    # 移除工具
    def get(name: str) -> LLMToolDef  # 按名查找
    def has(name: str) -> bool        # 检查是否存在
    def get_schema(mode: str) -> List[Dict]  # 导出 schema
    async def execute(tool_name, params)     # 查找并执行
```

### 三种 Schema 模式

这是 FlAgent 的一个特色设计——通过不同粒度的 schema 节省 token：

#### 1. `full` 模式（默认）
```json
{
    "type": "function",
    "function": {
        "name": "read_file",
        "description": "读取文件内容并返回带行号的文本...",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "文件路径"},
                "offset": {"type": "integer", "description": "起始行号"},
                "limit": {"type": "integer", "description": "最多读取行数"}
            },
            "required": ["path"]
        }
    }
}
```
**用途**：LLM 首次使用工具时，需要完整信息来正确构造参数。

#### 2. `light` 模式
```json
{
    "type": "function",
    "function": {
        "name": "read_file",
        "description": "读取文件内容并返回带行号的文本...",
        "parameters": {"type": "object", "properties": {}}
    }
}
```
**用途**：LLM 已经熟悉工具用法时，省去参数描述节省 token。

#### 3. `param` 模式
```json
{
    "type": "function",
    "function": {
        "name": "read_file",
        "description": "",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "offset": {"type": "integer"},
                "limit": {"type": "integer"}
            },
            "required": ["path"]
        }
    }
}
```
**用途**：只关注调用格式，不需要功能描述。

### 自动发现机制

`discover_builtin_tools()` 使用 AST 检测自动发现包含 `registry.register(...)` 调用的模块：

```python
def _module_registers_tools(module_path: Path) -> bool:
    """检测模块顶层是否有 registry.register(...) 调用"""
    source = module_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    return any(_is_registry_register_call(stmt) for stmt in tree.body)
```

**关键**：只检测模块顶层语句，不执行模块代码，避免副作用。

### 线程安全

`ToolRegistry` 使用 `threading.RLock` 保护写操作：

```python
def register(self, tool: Tool) -> None:
    with self._lock:
        tool_existed = self._tools.get(name)
        if tool_existed and tool_existed.toolset:
            logger.error("Tool registration REJECTED, {} already REGISTERED!!!")
            return
        self._tools[name] = LLMToolDef(...)
```

### 重复注册策略

- 同名同 toolset：静默跳过（幂等）
- 同名不同 toolset：拒绝并打日志
- `register_def()`：已存在则跳过（幂等）
