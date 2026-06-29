# FlAgent 工具灵活调用 —— 全 Phase 技术文档

> 本文档记录 FlAgent 工具调用优化的 4 个阶段，包含设计思路、代码实现、验证方法。

---

## Phase 1：工具分组过滤

### 目标

利用已有的 `toolset` 元数据字段，让调用方可以按组选择工具，而非全量注册。

### 问题

```
改造前：
  所有工具注册时全量加载，无法按组过滤
  toolset 字段存在但从未用于过滤
```

### 改动文件

| 文件 | 改动 |
|------|------|
| `flagent/server/schemas/chat.py` | ChatRequest 新增 `toolsets`、`excludeToolsets` 字段 |
| `flagent/server/streaming/agent_factory.py` | `_attach_builtin_tools` 和 `_attach_mcp_tools` 增加 toolset 过滤 |

### 核心代码

**ChatRequest 扩展：**

```python
# flagent/server/schemas/chat.py
class ChatRequest(BaseModel):
    ...
    toolsets: Optional[List[str]] = None       # toolset 白名单；None=全部
    excludeToolsets: Optional[List[str]] = None  # toolset 黑名单；不排除
```

**agent_factory 过滤逻辑：**

```python
# flagent/server/streaming/agent_factory.py
async def _attach_builtin_tools(
    agent, allow, toolsets=None, exclude_toolsets=None,
):
    for cls in _BUILTIN_TOOL_CLASSES:
        tool = cls()
        # 已有的名称白名单过滤
        if allow is not None and tool.name not in allow:
            continue
        # 已有的全局禁用过滤
        if tool.name in disabled:
            continue
        # 新增：toolset 白名单过滤
        if toolsets and tool.toolset not in toolsets:
            continue
        # 新增：toolset 黑名单过滤
        if exclude_toolsets and tool.toolset in exclude_toolsets:
            continue
        await agent.register_tool(tool)
```

MCP 工具同理，toolset 格式为 `"mcp:<server_name>"`。

### Toolset 分组统计

```
File System          → 5 个工具 (read_file, write_file, edit_file, glob_file, grep_file)
SYSTEM               → 1 个工具 (execute_shell)
Memory               → 1 个工具 (memory)
Knowledge Base       → 2 个工具 (kb_manager, kb_search)
Corpus               → 2 个工具 (corpus_list, corpus_search)
For testing          → 1 个工具 (get_weather)
mcp:<server>         → N 个工具 (动态)
```

### 使用方式

```json
// 只用文件工具
{"message": "读取 config.yaml", "toolsets": ["File System"]}

// 排除测试工具
{"message": "帮我写代码", "excludeToolsets": ["For testing"]}

// 只用文件 + 系统工具
{"message": "搜索并执行", "toolsets": ["File System", "SYSTEM"]}
```

### 验证

```bash
./venv/bin/python -c "
from flagent.server.schemas.chat import ChatRequest
r = ChatRequest(message='test', toolsets=['File System'], excludeToolsets=['For testing'])
print(f'toolsets={r.toolsets}, exclude={r.excludeToolsets}')
# → toolsets=['File System'], exclude=['For testing']
"
```

---

## Phase 2：轻量级 Schema 变体

### 目标

提供多种 Schema 粒度，按场景选择最合适的格式，减少 token 开销。

### 问题

```
改造前：
  只有 get_openai_style_schema() 一种完整格式
  每个工具的描述 + 参数全部发送，无法按需裁剪
```

### 改动文件

| 文件 | 改动 |
|------|------|
| `flagent/core/tools/tool_registry.py` | 新增 `get_light_schema()`、`get_param_schema()`、`get_schema()` |
| `flagent/core/configs/schemas/options.py` | LLMChatOptions 新增 `schema_mode` |
| `flagent/core/agent/agent.py` | AgentConfig 新增 `schemaMode` |
| `flagent/core/agent/run_loop.py` | 根据 `schema_mode` 选择对应 schema |
| `flagent/core/agent/runner.py` | 传递 `schemaMode` 到 LLMChatOptions |
| `flagent/server/streaming/agent_factory.py` | 传递 `schemaMode` 到 AgentConfig |

### 核心代码

**ToolRegistry 三种 Schema：**

```python
# flagent/core/tools/tool_registry.py
class ToolRegistry:
    def get_openai_style_schema(self) -> List[Dict]:
        """完整 Schema：名称 + 描述 + 参数"""
        ...

    def get_light_schema(self) -> List[Dict]:
        """轻量 Schema：名称 + 描述，参数为空对象"""
        return [{
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description or "",
                "parameters": {"type": "object", "properties": {}},
            }
        } for tool in self._tools.values()]

    def get_param_schema(self) -> List[Dict]:
        """参数 Schema：名称 + 参数，描述为空"""
        return [{
            "type": "function",
            "function": {
                "name": tool.name,
                "description": "",
                "parameters": tool.input_schema or {"type": "object", "properties": {}},
            }
        } for tool in self._tools.values()]

    def get_schema(self, mode: str = "full") -> List[Dict]:
        """统一入口"""
        if mode == "light": return self.get_light_schema()
        if mode == "param": return self.get_param_schema()
        return self.get_openai_style_schema()
```

**run_loop 使用：**

```python
# flagent/core/agent/run_loop.py
schema_mode = getattr(options, "schema_mode", "full")
tool_schemas = agent.tool_registry.get_schema(schema_mode)
```

### 三种 Schema 对比

以 `get_weather` 工具为例：

```
full:  {"name":"get_weather","description":"获取指定城市的天气信息...","parameters":{"type":"object","properties":{"city":{"type":"string","description":"要查询的城市"}}}}
light: {"name":"get_weather","description":"获取指定城市的天气信息...","parameters":{"type":"object","properties":{}}}
param: {"name":"get_weather","description":"","parameters":{"type":"object","properties":{"city":{"type":"string","description":"要查询的城市"}}}}
```

### Token 节省效果

| 模式 | 字符数 | 估算 token | 节省 |
|------|--------|-----------|------|
| `full` | 4796 | ~1199 | 基准 |
| `light` | 2055 | ~513 | **57%** |
| `param` | 4141 | ~1035 | 14% |

### 使用方式

```json
// 完整 Schema（默认）
{"message": "你好", "schemaMode": "full"}

// 轻量 Schema（节省 token）
{"message": "你好", "schemaMode": "light"}

// 参数 Schema（关注调用格式）
{"message": "你好", "schemaMode": "param"}
```

### 验证

```bash
./venv/bin/python -c "
from flagent.core.tools.tool_registry import ToolRegistry
from flagent.core.tools.shell import ShellTool
from flagent.core.tools.file_tools import ReadFileTool

tr = ToolRegistry()
tr.register(ShellTool())
tr.register(ReadFileTool())

full = tr.get_schema('full')
light = tr.get_schema('light')
param = tr.get_schema('param')

import json
full_chars = sum(len(json.dumps(s)) for s in full)
light_chars = sum(len(json.dumps(s)) for s in light)

print(f'full:  {len(full)} 工具, {full_chars} chars')
print(f'light: {len(light)} 工具, {light_chars} chars')
print(f'节省: {(1-light_chars/full_chars)*100:.0f}%')
# → full:  2 工具, xxx chars
# → light: 2 工具, xxx chars
# → 节省: xx%
"
```

---

## Phase 3：渐进式工具披露（BM25 搜索）

### 目标

当工具数量超过阈值时，自动启用工具搜索，将大部分工具延迟加载，模型通过搜索按需发现。

### 问题

```
改造前：
  50 个工具全量发送给模型 → 上下文浪费、选择准确率低
  模型被迫从大量工具中"大海捞针"
```

### 改动文件

| 文件 | 改动 |
|------|------|
| **新建** `flagent/core/tools/tool_search.py` | BM25 搜索引擎 + 桥接工具 Schema + dispatch |
| `flagent/core/agent/run_loop.py` | 集成搜索引擎，拦截桥接工具调用 |
| `flagent/core/agent/runner.py` | 创建 ToolSearchEngine 实例 |
| `flagent/core/agent/agent.py` | AgentConfig 新增 `toolSearch`、`contextLength` |
| `flagent/server/schemas/chat.py` | ChatRequest 新增 `toolSearch`、`contextLength` |
| `flagent/server/streaming/agent_factory.py` | 传递新字段到 AgentConfig |

### 核心概念

**分类：核心工具 vs 可延迟工具**

```
所有工具
├── 核心工具（永远可见，不能藏）
│   ├── execute_shell
│   ├── read_file, write_file, edit_file, glob_file, grep_file
│   ├── memory
│   ├── kb_manager, kb_search
│   ├── corpus_list, corpus_search
│   └── get_weather
│
└── 可延迟工具（可以藏起来，需要时通过搜索找到）
    ├── mcp__github__create_issue
    ├── mcp__jira__create_ticket
    └── ...
```

判断逻辑：在 `CORE_TOOLS` 名单里的永远可见，不在名单里的就是可延迟工具。

**桥接工具：替代大量真实工具的 3 个"中间人"**

```
tool_search  — 搜索关键词，返回匹配的工具列表
tool_describe — 获取某个工具的完整参数 Schema
tool_call     — 调用某个工具
```

**阈值门控：只在工具太多时才激活**

```
阈值 = 上下文窗口 × 10%

contextLength=128000, threshold_pct=10 → 阈值=12800 tokens
可延迟工具 < 12800 tokens → 不激活，全量发送
可延迟工具 >= 12800 tokens → 激活，替换为桥接工具
```

### 核心代码

**搜索引擎（tool_search.py）：**

```python
class ToolSearchEngine:
    def classify(self, tool_schemas):
        """分为 (核心/可见, 可延迟) 两组"""
        visible, deferrable = [], []
        for td in tool_schemas:
            name = td.get("function", {}).get("name", "")
            if name in CORE_TOOLS:
                visible.append(td)
            else:
                deferrable.append(td)
        return visible, deferrable

    def should_activate(self, deferrable_tokens):
        """超过阈值才激活"""
        threshold = int(self.context_length * (self.threshold_pct / 100))
        return deferrable_tokens >= threshold

    def search(self, query, limit=5):
        """BM25 搜索 + 中文 bigram + 子串回退"""
        ...

    def assemble(self, tool_schemas):
        """组装入口：分类 → 估算 → 门控 → 替换"""
        visible, deferrable = self.classify(tool_schemas)
        if not deferrable:
            return tool_schemas, False
        tokens = self.estimate_tokens(deferrable)
        if not self.should_activate(tokens):
            return tool_schemas, False
        self.build_catalog(deferrable)
        bridge = self.bridge_tool_schemas(len(deferrable))
        return visible + bridge, True
```

**中文 bigram 分词：**

```python
def _tokenize(text):
    """英文按词拆分，中文额外生成 bigram"""
    # "北京大学附近麦当劳" → ["北","京","大","学","附","近","麦","当","劳",
    #                         "北京","京大","大学","学附","附近","近麦","麦当","当劳"]
    ...
```

**run_loop 集成：**

```python
# run_single_step 中：
raw_schemas = agent.tool_registry.get_schema(schema_mode)
tool_schemas, search_activated = tool_search_engine.assemble(raw_schemas)
# tool_schemas 发给 LLM

# 工具调用时拦截桥接工具：
block = await _handle_tool_call(tub, tool_executor, engine, search_activated)
```

**_handle_tool_call 拦截逻辑：**

```python
async def _handle_tool_call(tub, tool_executor, engine, search_activated):
    if not search_activated or tub.name not in BRIDGE_TOOL_NAMES:
        return await tool_executor.execute_single_tool(tub)  # 正常调用

    if tub.name == "tool_search":
        return ToolResultBlock(content=engine.dispatch_tool_search(tub.input))
    if tub.name == "tool_describe":
        return ToolResultBlock(content=engine.dispatch_tool_describe(tub.input))
    if tub.name == "tool_call":
        name, args, err = engine.dispatch_tool_call(tub.input)
        if err: return ToolResultBlock(content=err, is_error=True)
        return await tool_executor.execute_single_tool(ToolUseBlock(name=name, input=args))
```

### 工作流程

```
用户: "北京大学附近麦当劳"
  ↓
run_single_step:
  raw_schemas = [31 个工具]
  assembled, activated = engine.assemble(raw_schemas)
  → activated=True, assembled=[11 核心 + 3 桥接]
  ↓
模型看到: [execute_shell, read_file, ..., tool_search, tool_describe, tool_call]
  ↓
模型调用: tool_search(query="北京大学附近麦当劳")
  → engine.dispatch_tool_search → BM25 搜索 → 返回匹配结果
  ↓
模型调用: tool_describe(name="mcp__amap__maps_search_nearby")
  → engine.dispatch_tool_describe → 返回完整参数 Schema
  ↓
模型调用: tool_call(name="mcp__amap__maps_search_nearby", arguments={...})
  → engine.dispatch_tool_call → 解析出真实工具名和参数
  → 转发给 ToolExecutor 执行 → 返回结果
```

### 使用方式

```json
// 自动模式（默认，超过阈值才激活）
{"message": "你好"}

// 指定上下文窗口大小
{"message": "你好", "contextLength": 64000}

// 强制启用
{"message": "你好", "toolSearch": {"enabled": "on"}}

// 强制禁用
{"message": "你好", "toolSearch": {"enabled": "off"}}

// 自定义阈值
{"message": "你好", "toolSearch": {"enabled": "auto", "threshold_pct": 20}}
```

### 验证

**代码验证：**

```bash
./venv/bin/python -c "
from flagent.core.tools.tool_search import ToolSearchEngine
# 模拟 31 个工具，小窗口强制激活
schemas = [...]  # 31 个工具的 schema
engine = ToolSearchEngine(context_length=1000, threshold_pct=10)
assembled, activated = engine.assemble(schemas)
print(f'激活: {activated}, {len(schemas)} → {len(assembled)}')
"
```

**日志验证（搜 `[Phase3]`）：**

```
INFO  [Phase3] 工具搜索已激活: 31 个原始工具 → 14 个（11 核心 + 3 桥接）
INFO  [Phase3] tool_search: query="北京大学附近麦当劳" → 匹配 1/13 个工具
INFO  [Phase3] tool_describe: name="mcp__amap__maps_search_nearby"
INFO  [Phase3] tool_call: 桥接 → 转发给真实工具 "mcp__amap__maps_search_nearby", args={...}
```

四行都有 = Phase 3 全链路成功。

**API 验证：**

```bash
# 强制启用搜索
curl -N http://localhost:8000/api/chat \
  -H "Content-Type: application/json" \
  -d '{"message": "北京大学附近的麦当劳", "toolSearch": {"enabled": "on"}}'
```

---

## Phase 4：查询意图预分类 + 智能路由（待实施）

### 目标

在注册工具之前，先根据用户消息判断需要哪些工具组，只注册相关的。

### 问题

```
改造前（含 Phase 1-3）：
  用户: "北京大学附近麦当劳"
  → 注册全部 30 个工具
  → Phase 3 可能激活搜索，也可能不激活
  → 模型从大量工具中挑选

改造后（含 Phase 4）：
  用户: "北京大学附近麦当劳"
  → 意图分类器: "附近" → 地图查询 → 推荐 ["mcd-mcp", "amap"]
  → 只注册 5 个相关工具 + 核心工具
  → 模型精准调用，无需搜索
```

### 两层实现

**第一层：规则匹配（快，<1ms）**

```python
INTENT_RULES = {
    "file_read":   ["读取", "查看", "cat", "read", "打开文件"],
    "file_write":  ["写入", "保存", "创建文件", "write", "save"],
    "file_search": ["搜索", "查找", "grep", "find", "glob"],
    "shell":       ["运行", "执行", "命令", "run", "exec"],
    "web":         ["搜索", "网页", "天气", "search", "web"],
    "knowledge":   ["知识库", "文档", "kb"],
    "memory":      ["记住", "记忆", "remember"],
    "corpus":      ["语料", "corpus", "训练数据"],
}

INTENT_TO_TOOLSET = {
    "file_read":   ["File System"],
    "file_write":  ["File System"],
    "shell":       ["SYSTEM"],
    "web":         ["For testing"],
    "knowledge":   ["Knowledge Base"],
    "memory":      ["Memory"],
    "corpus":      ["Corpus"],
}
```

**第二层：LLM 分类（准，+100ms）**

```python
async def classify_intent_with_llm(query, available_toolsets):
    prompt = f"""根据用户查询，判断需要哪些工具组。
可用工具组：{available_toolsets}
用户查询：{query}
只返回需要的工具组名称列表，JSON格式。"""
    response = await lightweight_model.chat(prompt)
    return json.loads(response)
```

### 预期效果

| 工具数 | 无 Phase 4 | 有 Phase 4 |
|--------|-----------|------------|
| 4 个 | 4 个全发 | 4 个全发（无差别） |
| 20 个 | 20 个全发 | 只发 5-8 个相关工具 |
| 50 个 | 50 个全发 + Phase 3 搜索 | 只发 5-8 个相关工具 |

### 与 Phase 3 的关系

Phase 4 和 Phase 3 可以叠加：

```
Phase 4 先过滤：30 个 → 8 个相关工具
Phase 3 再判断：8 个工具 token 不超阈值 → 不激活搜索 → 全量发送
```

只有当 Phase 4 过滤后仍然太多时，Phase 3 才会介入。

### 适用场景

| 场景 | 建议 |
|------|------|
| 工具 < 10 个 | 不需要 Phase 4 |
| 工具 10-50 个 | 规则层就够用 |
| 工具 50+ 个 | 规则 + LLM 双层 |
| 消息模糊（"帮我处理一下"） | LLM 层兜底 |

### 实施计划

预计 2-3 天，涉及文件：

- **新建** `flagent/core/tools/intent_classifier.py` — 意图分类器
- `flagent/server/streaming/agent_factory.py` — 集成分类器，过滤工具
- `flagent/server/schemas/chat.py` — ChatRequest 新增 `autoToolsets` 字段

---

## 总览

```
Phase 1 ──→ Phase 2 ──→ Phase 3 ──→ Phase 4
 分组过滤    Schema变体   渐进式披露    智能路由
 手动选择    减少token    按需搜索     自动选择
 ✅ 已完成    ✅ 已完成    ✅ 已完成    待实施
```

| Phase | 核心思想 | 触发条件 | 改动量 | 状态 |
|-------|---------|---------|--------|------|
| 1 | 按组过滤 | 用户传 `toolsets` | ~50 行 | ✅ |
| 2 | 多粒度 Schema | 用户传 `schemaMode` | ~100 行 | ✅ |
| 3 | 按需搜索 | 工具 token 超阈值 | ~400 行 | ✅ |
| 4 | 智能路由 | 用户传 `autoToolsets` | ~200 行 | 待做 |

### 配置参数速查

| 参数 | Phase | 类型 | 默认值 | 说明 |
|------|-------|------|--------|------|
| `toolsets` | P1 | `list[str]` | None | toolset 白名单 |
| `excludeToolsets` | P1 | `list[str]` | None | toolset 黑名单 |
| `schemaMode` | P2 | `str` | "full" | "full"/"light"/"param" |
| `toolSearch` | P3 | `bool/dict` | None | 搜索配置 |
| `contextLength` | P3 | `int` | 128000 | 上下文窗口大小 |
| `autoToolsets` | P4 | `bool` | false | 自动选择工具组 |
