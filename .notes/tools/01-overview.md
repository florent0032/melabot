# FlAgent 工具系统总览

## 设计哲学

FlAgent 的工具系统遵循三个核心原则：

1. **统一接口**：所有工具（内置、MCP、本地函数）都实现同一个 `Tool` 抽象基类
2. **渐进式披露**：工具过多时自动降级为"搜索-描述-调用"三步桥接模式
3. **安全优先**：Shell、文件系统等高危工具有多层防护

## 架构层次

```
┌─────────────────────────────────────────────────────┐
│                   Agent Runner                       │
│  run_single_step() → ToolExecutor → Tool.execute()   │
├─────────────────────────────────────────────────────┤
│              ToolSearchEngine (Phase 3)               │
│  当工具 token 超阈值 → 替换为 3 个桥接工具           │
│  tool_search / tool_describe / tool_call              │
├─────────────────────────────────────────────────────┤
│                   ToolRegistry                        │
│  注册 · 发现 · Schema 导出（full/light/param）        │
├──────────┬──────────┬──────────┬────────────────────┤
│ Builtin  │   MCP    │  Local   │   Skill Viewer     │
│  Tools   │  Tools   │ Function │     Tool           │
│          │          │  Tools   │                    │
│ shell    │ server:  │ 任意异步  │  读取 SKILL.md     │
│ file_ops │  tool    │ callable │  完整指令          │
│ kb       │          │          │                    │
│ corpus   │          │          │                    │
│ memory   │          │          │                    │
│ weather  │          │          │                    │
└──────────┴──────────┴──────────┴────────────────────┘
```

## 核心组件

| 组件 | 文件 | 职责 |
|---|---|---|
| `Tool` | `base.py` | 抽象基类：name/toolset/description/parameters/execute |
| `ToolRegistry` | `tool_registry.py` | 注册中心，管理所有工具定义 |
| `ToolExecutor` | `tool_executor.py` | 执行器，处理 LLM 返回的 tool_call |
| `ToolSearchEngine` | `tool_search.py` | 渐进式工具披露引擎（BM25 + LLM 兜底） |
| `MCPTool` | `mcp/mcp.py` | MCP 协议工具适配器 |
| `LocalFunctionTool` | `base.py` | 将任意 async callable 包装为 Tool |

## 工具调用完整链路

```
1. LLM 返回 tool_call (name + arguments)
         ↓
2. run_single_step() 提取 ToolUseBlock
         ↓
3. _handle_tool_call() 判断是否为桥接工具
         ↓
   ┌─ 是桥接工具 → ToolSearchEngine.dispatch_*()
   └─ 普通工具 → ToolExecutor.execute_single_tool()
         ↓
4. ToolRegistry.get(name) → LLMToolDef.handler(input_params)
         ↓
5. Tool.execute(**kwargs) → 返回 dict 结果
         ↓
6. 包装为 ToolResultBlock → 追加到消息列表
         ↓
7. 下一轮 LLM 调用（包含工具结果）
```

## 工具分类（Toolset）

工具按 `toolset` 属性分组，用于过滤和组织：

| Toolset | 工具 | 说明 |
|---|---|---|
| `SYSTEM` | execute_shell | 系统级操作 |
| `File System` | read_file, write_file, edit_file, glob_file, grep_file | 文件操作 |
| `Knowledge Base` | kb_manager, kb_search | 知识库管理与检索 |
| `Corpus` | corpus_list, corpus_search | 语料库检索 |
| `Memory` | memory | 长期记忆管理 |
| `skills` | view_skill | 技能查看 |
| `For testing` | get_weather | 测试用 |
| `mcp:<server>` | server:tool | MCP 外部工具 |
| `local` | 自定义 | LocalFunctionTool 默认 |

## 关键文件索引

```
flagent/core/tools/
├── __init__.py          # 统一导出
├── base.py              # Tool 抽象基类 + LocalFunctionTool
├── tool_registry.py     # ToolRegistry + 自动发现
├── tool_executor.py     # ToolExecutor 执行器
├── tool_search.py       # 渐进式工具披露引擎
├── shell.py             # ShellTool
├── file_tools.py        # 文件系统工具 (5个)
├── kb_tool.py           # 知识库工具 (2个)
├── corpus_tool.py       # 语料库工具 (2个)
├── memory_tool.py       # MemoryTool (依赖注入)
├── skill_viewer.py      # SkillViewerTool
├── get_weather.py       # WeatherTool (测试)
└── mcp/
    ├── session.py       # MCP 客户端 (Stdio/HTTP)
    ├── mcp.py           # MCPTool + convert_mcp_tools
    ├── manager.py       # MCPManager 生命周期
    ├── mcp_meta.py      # MCP 配置加载
    └── util.py          # MCP 安全验证
```
