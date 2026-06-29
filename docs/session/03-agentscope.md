# AgentScope Session 机制分析

## 架构概述

AgentScope 使用 **Redis** 作为主存储后端，将 Agent 状态和消息分别持久化。会话管理通过 `SessionManager` 实现序列化访问和事件扇出缓冲。

## AgentState 状态模型

```python
# state/_state.py (line 140)
class AgentState(BaseModel):
    session_id: str                                    # UUID hex
    summary: str | list[TextBlock | DataBlock]         # 压缩摘要
    context: list[Msg]                                 # 未压缩的对话上下文
    reply_id: str                                      # 当前回复 ID
    cur_iter: int = 0                                  # ReAct 循环当前迭代
    permission_context: PermissionContext               # 权限上下文
    tool_context: ToolContext                           # 工具上下文（文件缓存等）
    tasks_context: TaskContext                          # 任务跟踪
```

## 消息格式

```python
# message/_base.py (line 65)
class Msg(BaseModel):
    name: str                        # 发送者名称
    content: list[ContentBlock]      # 内容块列表
    role: Literal["user", "assistant", "system"]
    id: str                          # UUID
    metadata: dict
    created_at: datetime
    finished_at: datetime | None
    usage: Usage | None

# 内容块类型：
# TextBlock, ThinkingBlock, HintBlock, DataBlock, ToolCallBlock, ToolResultBlock
```

## 存储架构

### StorageBase 抽象

```python
# app/storage/_base.py (line 21)
class StorageBase(ABC):
    # 会话方法
    upsert_session(user_id, agent_id, config) -> SessionRecord
    update_session_state(session_id, state: AgentState)
    get_session(session_id) -> SessionRecord
    list_sessions(user_id, agent_id) -> list[SessionRecord]
    delete_session(session_id)

    # 消息方法
    upsert_message(session_id, message: Msg)
    get_message(session_id, message_id) -> Msg
    list_messages(session_id, limit, before) -> list[Msg]
```

### RedisStorage 实现

```python
# app/storage/_redis_storage.py (line 58)
class RedisStorage(StorageBase):
    # Redis 键层级：
    # agentscope:user:{user_id}:session:{session_id}        -> SessionRecord JSON
    # agentscope:user:{user_id}:session:{session_id}:messages -> Redis List

    def upsert_message(self, session_id, message):
        # 合并/覆盖语义：如果列表最后一条消息 ID 相同则替换，否则追加

    def update_session_state(self, session_id, state):
        # 读取完整记录，替换 state，写回

    # 支持滑动 TTL（key_ttl 参数）
```

### SessionRecord

```python
# app/storage/_model/_session.py (line 55)
class SessionRecord(BaseModel):
    user_id: str
    agent_id: str
    source: Literal["USER", "SCHEDULE"]
    config: SessionConfig          # workspace_id, name, chat_model_config
    state: AgentState              # 完整的 Agent 状态（line 73）
```

## 会话锁序列化

```python
# app/_manager/_session_manager.py (line 49)
class SessionManager:
    # 每个 session_id 最多一个活跃运行，通过 per-session asyncio.Lock 强制

    # 事件扇出缓冲
    class _SessionRun:
        buffer: list[AgentEvent]   # 所有事件的缓冲
        subscribers: list[Queue]   # 订阅者队列

        def publish(self, event):
            buffer.append(event)
            for q in subscribers:
                q.put_nowait(event)

    # subscribe/replay：先重放缓冲事件，再流式新事件
    # 注册队列在缓冲快照之前，确保无竞态交接
```

## 上下文压缩

```python
# agent/_agent.py (line 300)
async def _compress_context_impl(self):
    # 触发条件：token 估算 > trigger_ratio * context_size（默认 80%）

    # 分割逻辑 (_split_context_for_compression, line 1676)：
    # - msgs_to_compress：要摘要的旧消息
    # - msgs_to_reserve：精确保留的最近消息
    # - 使用 reserve_ratio * context_size 的二分搜索
    # - 在块级别分割，避免孤立的 tool_call/tool_result 对

    # 摘要生成：
    summary = await model.generate_structured_output(
        messages=msgs_to_compress + existing_summary,
        schema=SummarySchema(
            task_overview=str,
            current_state=str,
            important_discoveries=list[str],
            next_steps=list[str],
            context_to_preserve=str,
        ),
    )
    state.summary = summary

    # 如果有 Offloader，压缩消息卸载到工作区存储
    # 工具结果压缩 (_split_tool_result_for_compression, line 1805)：
    # 超过 tool_result_limit (3000 token) 的工具结果被分割
```

## 工具上下文缓存

```python
# state/_state.py (line 23)
class ToolContext:
    read_file_cache: list[ReadCacheEntry]   # LRU 文件读取缓存
    max_cache_files: int = 100              # 最大缓存文件数
    max_cache_bytes: int = 25000            # 最大缓存大小 (KB)
    activated_groups: list[str]             # 已激活的工具组名

    def get_cache(file_path):
        # 验证缓存：检查文件系统 mtime 与存储的 updated_at
        # 过时或文件缺失返回 None

    def cache_file(file_path, lines):
        # LRU 淘汰：按数量和字节数

    def clean_file_cache(reserved_file_paths):
        # 上下文压缩后调用，清除不再引用的文件缓存
```

## 消息持久化流程

```python
# app/_service/_chat.py (line 76)
async def stream_chat(self, ...):
    # 1. 构建中间件（包括 ToolOffloadMiddleware）
    # 2. 通过 get_agent() 组装 Agent（加载配置、状态、模型、工具）
    # 3. 在 SessionManager.run() 上下文中运行 Agent
    # 4. 新消息：持久化输入消息，流式事件，构建回复消息
    # 5. 继续：从存储加载现有回复消息，应用事件
    # 6. 通过 upsert_message 持久化回复消息
    # 7. 通过 update_session_state 持久化 Agent 状态
```

## 任务跟踪

```python
# state/_task.py (line 10)
class Task(BaseModel):
    subject: str
    description: str
    metadata: dict
    created_at: str               # ISO 时间戳
    state: Literal["pending", "in_progress", "completed"]
    id: str                       # UUID hex
    owner: str | None
    blocks: list[str]             # 被此任务阻塞的任务 ID
    blocked_by: list[str]         # 阻塞此任务的任务 ID
```

## 关键文件

| 文件 | 行数 | 用途 |
|------|------|------|
| `state/_state.py` | 140-177 | AgentState 完整状态 |
| `state/_state.py` | 23-131 | ToolContext 文件缓存 |
| `state/_task.py` | 10-39 | Task 任务模型 |
| `agent/_agent.py` | 94-2485 | Agent 类（状态流、压缩） |
| `agent/_config.py` | 56-125 | ContextConfig、SummarySchema |
| `app/_service/_chat.py` | 30-238 | ChatService 会话编排 |
| `app/_manager/_session_manager.py` | 49-198 | 会话锁、事件扇出 |
| `app/storage/_base.py` | 21-425 | StorageBase 抽象 |
| `app/storage/_redis_storage.py` | 58-857 | Redis 存储实现 |
| `app/storage/_model/_session.py` | 55-74 | SessionRecord |
| `message/_base.py` | 65 | Msg 消息模型 |
