# OpenAI Agents Python Memory 架构

> 源码路径：`/home/florent/projects/agent/openai-agents-python/`

OpenAI Agents Python 实现了**基于 Session 协议的记忆系统**，三层架构：对话历史（Session）、运行时状态（RunState）、Sandbox 记忆生成。

---

## 1. 核心 Session 协议

文件：`src/agents/memory/session.py`

### Session Protocol

```python
@runtime_checkable
class Session(Protocol):
    async def get_items(self, limit: int | None = None) -> list[TResponseInputItem]: ...
    async def add_items(self, items: list[TResponseInputItem]) -> None: ...
    async def pop_item(self) -> TResponseInputItem | None: ...
    async def clear_session(self) -> None: ...
```

这是一个 **Protocol 类**（结构化子类型），任何实现了这 4 个方法的类都自动满足 Session 接口。同时提供 `SessionABC` 抽象基类用于内置实现。

### SessionSettings

```python
class SessionSettings(BaseModel):
    limit: int | None = None  # 获取历史时的最大条目数
```

支持通过 `resolve()` 进行 overlay/merge。

### SessionInputCallback

```python
SessionInputCallback = Callable[
    [list[TResponseInputItem], list[TResponseInputItem]],
    list[TResponseInputItem]
]
```

允许调用者自定义 session 历史如何与新 turn 输入合并。

---

## 2. Session 实现

### SQLiteSession

文件：`src/agents/memory/sqlite_session.py`

| 特性 | 说明 |
|------|------|
| 存储 | SQLite（文件或内存） |
| 表结构 | `agent_sessions` + `agent_messages` |
| 线程安全 | 每文件 `RLock` |
| 异步 | `asyncio.to_thread` 包装同步操作 |

### OpenAIConversationsSession

文件：`src/agents/memory/openai_conversations_session.py`

- 懒创建 conversation：`openai_client.conversations.create()`
- 条目存储在**服务端**（OpenAI API）
- 本地不持久化

### OpenAIResponsesCompactionSession

文件：`src/agents/memory/openai_responses_compaction_session.py`

**装饰器模式**：包装任意本地 Session，当候选条目超过阈值（默认 10）时触发 `responses.compact` API。

三种压缩模式：
- `previous_response_id`：使用上一个 response ID
- `input`：使用输入
- `auto`：自动选择

**不能**包装 `OpenAIConversationsSession`（服务端管理的 session）。

### 扩展 Session

在 `extensions/memory/` 中提供额外后端：

| 后端 | 说明 |
|------|------|
| `RedisSession` | Redis 存储 |
| `SQLAlchemySession` | SQLAlchemy ORM |
| `MongoDBSession` | MongoDB 存储 |
| `DaprSession` | Dapr 分布式运行时 |
| `AsyncSQLiteSession` | 异步 SQLite |
| `AdvancedSQLiteSession` | 增强 SQLite |
| `EncryptedSession` | 装饰器，为任意 Session 添加加密 |

---

## 3. Session 持久化集成

文件：`src/agents/run_internal/session_persistence.py`

这是 Session 与运行管线的集成层。

### prepare_input_with_session()

```
1. 加载 session 历史
2. 与新用户输入合并（可选通过 session_input_callback）
3. 去重
4. 返回：准备好的 model input + 待持久化的 items
```

### save_result_to_session()

```
1. 持久化一个 turn 生成的 items
2. 追踪 run_state._current_turn_persisted_item_count
   （避免流式重试时的重复持久化）
3. 如果 session 支持压缩 → 触发 compaction
```

### rewind_session_items()

当对话需要重试时（如锁错误），回滚 session 尾部最近持久化的 items：
- 使用指纹匹配识别要移除的精确后缀

### wait_for_session_cleanup()

轮询 session 尾部确认回滚的 items 确实已移除，然后再重试。

---

## 4. RunState — 可序列化的暂停/恢复状态

文件：`src/agents/run_state.py`

`RunState` 是 agent 运行的**全面可序列化快照**，专为 **Human-in-the-Loop (HITL)** 暂停/恢复流设计。

### 存储内容

| 字段 | 说明 |
|------|------|
| `current_turn` | 当前轮次 |
| `current_agent` / `starting_agent` | 当前/起始 agent 引用 |
| `original_input` | 原始用户输入 |
| `model_responses` | 所有模型响应（含 usage） |
| `generated_items` | 生成的 items |
| `session_items` | session items |
| `context_wrapper` | 上下文包装器（approvals, usage） |
| `tool_input` | 工具输入 |
| `guardrail_results` | 护栏结果 |
| `conversation_id` | 对话 ID |
| `previous_response_id` | 上一个 response ID（服务端管理历史） |
| `prompt_cache_key` | prompt 缓存 key |
| `trace_state` | 追踪状态 |
| `sandbox_resume_payload` | sandbox 恢复负载 |
| `tool_use_tracker_snapshot` | 工具使用追踪快照 |
| `schema_version` | 模式版本（当前 "1.10"，向后兼容到 "1.0"） |

### 序列化

```python
state.to_json() / state.from_json()
state.to_string() / state.from_string()
```

上下文序列化支持：Mappings、Pydantic models、dataclasses、自定义类型（通过 `context_serializer`/`context_deserializer` 回调）。

---

## 5. RunContextWrapper

文件：`src/agents/run_context.py`

泛型 dataclass，包装用户提供的 context 对象，附加：

| 字段 | 说明 |
|------|------|
| `usage` | 使用量追踪 |
| `turn_input` | 当前 turn 输入 |
| `_approvals` | 审批记录（可永久或按 call ID） |
| `tool_input` | 工具输入 |

Fork 方法创建共享 approvals 和 usage 的子上下文。

---

## 6. Handoff 历史管理

文件：`src/agents/handoffs/history.py`

当 agents 之间 handoff 时：

```python
nest_handoff_history()
```

将前一个 agent 的 transcript 摘要为单条 assistant message，包裹在 `<CONVERSATION HISTORY>` 标记中。

`default_handoff_history_mapper` 将每个 transcript item 格式化为编号行。可通过自定义 `HandoffHistoryMapper` 替换。

系统也能解析这些标记以展平嵌套的 handoff 摘要。

---

## 7. Sandbox Memory 系统

文件：`src/agents/sandbox/memory/`

独立的 sandbox 环境记忆子系统。

### SandboxMemoryStorage

| 文件 | 用途 |
|------|------|
| `raw_memories` | 原始记忆 |
| `rollout_summaries` | rollout 摘要 |
| `MEMORY.md` | 最终记忆文件 |

管理**两阶段记忆生命周期**。

### SandboxMemoryGenerationManager

管理 sandbox session 期间的**后台记忆生成**：

```
Phase 1: Per-rollout 提取
  │  追加 run segments 到 per-rollout JSONL 文件
  │  运行提取 → RolloutExtractionArtifacts
  │    - rollout_slug
  │    - rollout_summary
  │    - raw_memory
  │
  ▼
Phase 2: 合并
  │  将多个 rollout 提取合并为全局记忆摘要
  │  写入 MEMORY.md
```

---

## 8. 设计模式总结

### 协议化接口

Session 是 Protocol 而非 ABC，这意味着：
- 结构化子类型：只要实现了 4 个方法就自动满足
- 无需继承：第三方实现更灵活
- 运行时可检查：`isinstance(obj, Session)`

### 装饰器模式

`OpenAIResponsesCompactionSession` 和 `EncryptedSession` 都是装饰器：
- 包装任意 Session 实现
- 添加横切关注点（压缩、加密）
- 不修改被包装的 Session

### 全面序列化

`RunState` 的设计目标是**任何时刻都可以暂停、序列化、恢复**：
- 支持 HITL 流程
- 支持分布式执行
- 版本化 schema 确保向前兼容

### 分层持久化

```
┌─────────────────────────────┐
│     RunState (运行时)        │  ← 暂停/恢复用
├─────────────────────────────┤
│     Session (对话历史)       │  ← 持久化对话
├─────────────────────────────┤
│     Sandbox Memory          │  ← 长期记忆提取
│     (两阶段生成)             │
└─────────────────────────────┘
```

---

## 9. 与 FlAgent 的对比

| 维度 | OpenAI Agents | FlAgent 现状 |
|------|---------------|-------------|
| Session 接口 | Protocol（4 方法） | ABC（load/insert/delete 等） |
| Session 后端 | SQLite / Redis / MongoDB / OpenAI 服务端 | 仅 SQLite |
| 压缩 | 装饰器 + `responses.compact` API | LLM-based 中间摘要 + 截断 |
| 运行时状态 | RunState 全面序列化 | 无（session 外无状态） |
| 长期记忆 | Sandbox Memory 两阶段 | CRUD 但未注入 |
| HITL 支持 | RunState 暂停/恢复 | 无 |
