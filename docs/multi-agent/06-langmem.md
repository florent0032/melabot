# LangMem 多 Agent 架构分析

## 项目概述

LangMem 是一个帮助 AI Agent 从交互中学习和适应的库（v0.0.30）。它提供从对话中提取重要信息、通过提示词优化改进 Agent 行为、维护长期记忆的工具。基于 LangChain/LangGraph 生态系统。

## 整体架构

```
langmem/src/langmem/
├── __init__.py          ← 公共 API 导出
├── knowledge/           ← 长期语义记忆
│   ├── __init__.py      ← 文档和工厂函数
│   ├── extraction.py    ← MemoryManager 核心类
│   └── tools.py         ← 记忆管理/搜索工具
├── short_term/          ← 短期记忆
│   └── summarization.py ← 消息摘要
├── prompts/             ← 提示词优化
│   ├── types.py         ← Prompt 类型
│   ├── optimization.py  ← 优化器
│   └── stateful.py      ← 有状态提示词管理
├── reflection.py        ← 后台反思执行器
├── graph_rag.py         ← 图 RAG（实验性）
└── utils.py             ← 命名空间模板等工具
```

## 三层记忆系统

### 一、长期语义记忆 (Knowledge)

#### 功能性转换（无状态）

```python
# knowledge/extraction.py
class MemoryManager(Runnable[MemoryState, list[ExtractedMemory]]):
    """从对话中提取结构化记忆的 Runnable"""
    # 使用 trustcall 库的 create_extractor
    # 支持插入/更新/删除操作
    # 通过 LLM + 工具调用处理对话

# 工厂函数
create_memory_manager(model, schemas)
    # 返回 (messages, existing) -> list[tuple[str, Memory]]

create_thread_extractor(model, schema)
    # 从对话生成结构化摘要
```

#### 有状态操作（持久化到 BaseStore）

```python
# knowledge/extraction.py (line 832)
class MemoryStoreManager:
    """完整的有状态记忆管理器"""
    # 搜索相关记忆
    # 通过 MemoryManager 提取新信息
    # 持久化变更到 BaseStore
    # 支持多阶段富化
    # 支持默认记忆值
    # 支持可配置的查询模型

# 工厂函数
create_memory_store_manager(
    model, store, schemas, instructions,
    defaults, query_model, namespace_template,
    enrichment_phases
)
```

#### 记忆工具

```python
# knowledge/tools.py
def create_manage_memory_tool(store):
    """创建记忆管理工具"""
    # 参数：
    #   content: 记忆内容
    #   action: create/update/delete
    #   id: 记忆 ID（update/delete 时必需）
    # 使用 NamespaceTemplate 进行运行时命名空间解析
    # 支持同步和异步

def create_search_memory_tool(store):
    """创建记忆搜索工具"""
    # 参数：
    #   query: 搜索查询
    #   limit: 返回数量
    #   offset: 偏移量
    #   filter: 过滤条件
    # 在 store 上执行语义搜索
```

#### 命名空间系统

```python
# utils.py
class NamespaceTemplate:
    """运行时命名空间解析"""
    # 支持模板变量如 {langgraph_user_id}
    # 从 LangGraph config 解析为具体命名空间元组
    # 示例：
    #   模板: ("memories", "{langgraph_user_id}")
    #   运行时 config: {"configurable": {"langgraph_user_id": "user_123"}}
    #   解析结果: ("memories", "user_123")
```

#### 存储后端

```python
# LangMem 使用 LangGraph 的 BaseStore 接口
# 支持的存储：
InMemoryStore          # 开发环境
AsyncPostgresStore     # 生产环境
# 任何实现 BaseStore 协议的存储：
#   put(namespace, key, value)
#   get(namespace, key)
#   search(namespace, filter)
#   delete(namespace, key)
```

### 二、短期记忆 / 摘要

```python
# short_term/summarization.py (lines 337, 499)
def summarize_messages(messages, max_tokens_before_summary):
    """当消息超过 token 限制时进行摘要"""
    # 从最旧到最新处理消息
    # 当累计 token 达到阈值时触发摘要
    # 返回 SummarizationResult

class RunningSummary:
    """增量摘要跟踪"""
    summary: str                      # 摘要文本
    summarized_message_ids: set       # 已摘要的消息 ID
    last_summarized_message_id: str   # 最后摘要的消息 ID

# LangGraph 节点包装
class SummarizationNode:
    """直接用于图工作流的摘要节点"""
    input_messages_key: str
    output_messages_key: str
```

#### 默认提示词

```python
DEFAULT_INITIAL_SUMMARY_PROMPT    # 首次摘要
DEFAULT_EXISTING_SUMMARY_PROMPT   # 更新摘要
DEFAULT_FINAL_SUMMARY_PROMPT      # 最终摘要
```

### 三、提示词优化

```python
# prompts/optimization.py
def create_prompt_optimizer(model, kind, config):
    """创建提示词优化器"""
    # 三种策略：
    # "gradient":     反思循环（分析→提议→应用）
    # "metaprompt":   元学习（单步直接更新）
    # "prompt_memory": 简单单步元提示词

def create_multi_prompt_optimizer(...):
    """优化多个相关提示词，保持一致性"""
    # 用于多 Agent 提示词链
```

#### 提示词类型

```python
# prompts/types.py (line 7)
class Prompt(TypedDict):
    name: str                   # 提示词名称
    prompt: str                 # 提示词内容
    update_instructions: str    # 更新指令
    when_to_update: str         # 更新时机

class AnnotatedTrajectory:
    """带反馈的对话轨迹"""
    messages: list
    feedback: str | None

class OptimizerInput:
    trajectories: list[AnnotatedTrajectory]
    prompt: Prompt
```

#### 有状态提示词管理

```python
# prompts/stateful.py (lines 1-54)
class ReflectionState:
    feedback: str
    instructions: str
    messages: list

# 反思图：分析对话轨迹并更新存储在 BaseStore 中的提示词
general_reflection_graph = StateGraph(ReflectionState).compile()
```

## 后台反思执行器

```python
# reflection.py (line 100)
def ReflectionExecutor(reflector, store):
    """后台记忆处理工厂"""
    # LocalReflectionExecutor: 本地线程 + 优先队列
    # RemoteReflectionExecutor: 远程 LangGraph 服务器
```

### LocalReflectionExecutor

```python
# reflection.py (line 254)
class LocalReflectionExecutor:
    def submit(payload, config, after_seconds, thread_id):
        """调度记忆处理，支持可选延迟"""
        # 防抖：同一 thread_id 的新任务会取消旧任务

    def search() / asearch():
        """查询存储的记忆"""
```

### RemoteReflectionExecutor

```python
# reflection.py (line 143)
class RemoteReflectionExecutor:
    """通过 langgraph_sdk 委托给远程 LangGraph 服务器"""
```

### MemoryItem

```python
# reflection.py (line 31)
class MemoryItem(TypedDict):
    namespace: tuple
    key: str
    value: Any
    created_at: str
    updated_at: str
    score: float  # 搜索相关性分数
```

## 图 RAG（实验性）

```python
# graph_rag.py（注释掉的代码）
# 实验性功能：
# 实体提取 → 节点嵌入 → 去重 → 边/关系提取 → 会话-实体链接
# 用于知识图谱式记忆检索
```

## 设计模式

### 工厂函数模式
所有主要组件通过 `create_*` 工厂函数创建，而非直接实例化类。

### LangGraph Runnable 协议
记忆管理器实现 LangChain 的 `Runnable` 接口（`invoke()` / `ainvoke()`）。

### 命名空间模板
运行时可配置的命名空间，`{variable}` 占位符从 LangGraph config 解析。

### Store 抽象
所有持久化通过 LangGraph 的 `BaseStore` 接口，存储后端可替换。

### 热路径 vs 后台
- 热路径：Agent 驱动的记忆工具（create_manage_memory_tool, create_search_memory_tool）
- 后台：`ReflectionExecutor` 异步处理

## 对 FlAgent 的参考价值

1. **三层记忆架构**：长期语义记忆（结构化提取 + 持久化）、短期记忆（消息摘要）、提示词优化（自我改进）。FlAgent 当前只有基于关键词的 FTS5 搜索，应逐步引入此三层架构。
2. **NamespaceTemplate**：`{user_id}` 模板变量解析，让同一套记忆逻辑支持多用户/多会话隔离。
3. **create_manage_memory_tool / create_search_memory_tool**：记忆管理/搜索作为工具暴露给 Agent，让 Agent 自主管理自己的记忆。
4. **ReflectionExecutor 后台反思**：在 Agent 空闲时异步处理记忆，防抖机制避免频繁触发，适合 FlAgent 的后台任务场景。
5. **提示词自我优化**：`create_prompt_optimizer` 让 Agent 从交互中学习并改进自己的提示词，是自我改进 Agent 的关键组件。
6. **RunningSummary 增量摘要**：跟踪已摘要的消息 ID，支持增量更新而非每次全量摘要，降低长对话的摘要成本。
