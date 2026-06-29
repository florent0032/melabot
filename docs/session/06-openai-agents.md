# OpenAI Agents SDK Session 机制分析

## 架构概述

OpenAI Agents SDK 定义了一个 **Session 协议**接口，支持多种后端实现（SQLite、Redis、MongoDB、OpenAI 服务端等）。同时提供 **RunState** 机制支持人机交互的暂停/恢复。

## Session 协议

```python
# src/agents/memory/session.py (lines 13-54)
@runtime_checkable
class Session(Protocol):
    session_id: str
    session_settings: SessionSettings | None

    async def get_items(cls, limit: int | None = None) -> list[TResponseInputItem]:
        """获取对话历史"""

    async def add_items(cls, items: list[TResponseInputItem]) -> None:
        """追加到对话历史"""

    async def pop_item(cls) -> TResponseInputItem | None:
        """移除并返回最新条目"""

    async def clear_session(cls) -> None:
        """清除所有条目"""
```

### SessionSettings

```python
# src/agents/memory/session_settings.py (lines 24-51)
class SessionSettings:
    limit: int | None  # 控制获取多少条目

    def resolve(self, override: SessionSettings | None) -> SessionSettings:
        """合并设置"""
```

### 压缩感知会话

```python
# src/agents/memory/session.py (lines 107-151)
class OpenAIResponsesCompactionArgs(TypedDict):
    session_id: str
    # ...

class OpenAIResponsesCompactionAwareSession(Protocol):
    async def run_compaction(self, args: OpenAIResponsesCompactionArgs) -> None:
        """服务端响应压缩"""
```

## Session 实现

### SQLiteSession

```python
# src/agents/memory/sqlite_session.py (lines 17-363)
class SQLiteSession(SessionABC):
    # 两个表：
    # agent_sessions：会话元数据
    # agent_messages：JSON 序列化条目 + 自增 ID

    # 内存 DB：共享 sqlite3.Connection
    # 文件 DB：线程本地连接
    # 进程本地文件锁（_file_locks）保护并发访问
    # 所有操作通过 asyncio.to_thread() 避免阻塞事件循环

    async def get_items(self, limit=None):
        # 支持 limit 参数
        # ORDER BY id DESC LIMIT ? 然后反转
        # 获取最新 N 条，按时间顺序
```

### RedisSession

```python
# src/agents/extensions/memory/redis_session.py (lines 47-279)
class RedisSession:
    # 使用 Redis 列表：RPUSH / LRANGE / RPOP
    # 键模式：{prefix}:{session_id}:messages
    # 原子 ID 生成：INCR {session_id}:counter
    # 支持 TTL 过期
    # 所有操作由 asyncio.Lock 保护
```

### OpenAIConversationsSession

```python
# src/agents/memory/openai_conversations_session.py (lines 23-127)
class OpenAIConversationsSession:
    # 委托给 OpenAI 服务端 Conversations API
    # 懒创建：首次使用时调用 conversations.create()
    # get_items() 调用 conversations.items.list() 带分页
    # pop_item() 获取最后条目然后通过 API 删除
```

### 其他扩展

```python
# src/agents/extensions/memory/__init__.py
# 通过 __getattr__ 懒加载：
# AdvancedSQLiteSession, AsyncSQLiteSession,
# DaprSession, EncryptedSession, MongoDBSession,
# RedisSession, SQLAlchemySession
```

## RunState 暂停/恢复

```python
# src/agents/run_state.py (lines 183-1096)
class RunState:
    """人机交互流的中央暂停/恢复机制"""

    _current_turn: int                    # 当前轮次
    _current_agent: Agent                 # 当前处理对话的 Agent
    _starting_agent: Agent                # 根 Agent（恢复时身份解析）
    _original_input: str | list           # 原始用户输入
    _model_responses: list[ModelResponse] # 所有模型响应
    _context: RunContextWrapper            # 审批、使用量、元数据
    _generated_items: list                # 构建模型输入的条目（可能被 handoff 过滤）
    _session_items: list                  # 完整未过滤条目（会话历史）
    _max_turns: int | None                # 轮次限制
    _conversation_id: str | None          # 服务端对话跟踪
    _previous_response_id: str | None     # 最后服务端响应 ID
    _current_step: NextStepInterruption   # 当前中断步骤
    _sandbox: dict | None                 # 序列化的沙箱恢复载荷
    _schema_version: str                  # 兼容性 Schema 版本
```

### Schema 版本控制

```python
# src/agents/run_state.py (lines 131-149)
CURRENT_SCHEMA_VERSION = "1.10"
# 11 个 Schema 版本历史记录在 SCHEMA_VERSION_SUMMARIES
```

### 序列化

```python
# src/agents/run_state.py (line 656)
def to_json(self) -> str:
    # 序列化整个状态：
    # 模型响应、生成条目、会话条目
    # 护栏结果、审批、追踪状态、沙箱
    # 上下文序列化处理 Mapping、Pydantic 模型、dataclass、自定义类型

# line 1061
def from_json(cls, json_str: str) -> RunState:
    # 重建完整状态
    # _build_run_state_from_json (line 2358) 重建 Agent 图、恢复审批、反序列化所有条目
```

### HITL 中断流

```python
# src/agents/run_state.py
def get_interruptions(self):   # line 322
    """返回待处理的 ToolApprovalItem"""

def approve(self):              # line 331
    """修改上下文的审批记录"""

def reject(self):               # line 337
    """拒绝并修改审批记录"""

# 审批/拒绝后，用户用相同的 RunState 重新运行以继续
```

### Handoff 状态连续性

```python
# _generated_items 和 _session_items 跟踪跨 handoff 的条目
# 序列化时，每个条目记录其 agent
# _build_agent_map() / _build_agent_identity_map() 遍历整个 Agent 图
# 通过 handoff 引用构建 name->agent 映射用于反序列化
```

## Runner 运行循环

```python
# src/agents/run.py (line 197)
class Runner:
    @staticmethod
    async def run(
        starting_agent: Agent,
        input: str | list,
        session: Session | None = None,    # 可选 Session
        max_turns: int = 10,
        run_config: RunConfig = None,
    ) -> RunResult:
        # 如果提供了 Session：
        # 1. 从 Session 加载历史
        # 2. 追加新输入
        # 3. 运行 Agent 循环
        # 4. 将新条目写回 Session
```

## 对 FlAgent 的参考价值

1. **Session 协议**：四方法协议（get/add/pop/clear）简洁而完整，FlAgent 可以定义类似的抽象接口支持多后端。
2. **RunState 暂停/恢复**：完整的序列化状态支持人机交互流，FlAgent 的 Web UI 可以借鉴实现工具审批工作流。
3. **Schema 版本控制**：11 个版本的向前兼容，确保旧状态可以被新代码读取。
4. **多后端扩展**：SQLite、Redis、MongoDB、OpenAI 服务端等通过统一协议切换。

## 关键文件

| 文件 | 行数 | 用途 |
|------|------|------|
| `src/agents/memory/session.py` | 13-151 | Session 协议、SessionABC |
| `src/agents/memory/session_settings.py` | 24-51 | SessionSettings |
| `src/agents/memory/sqlite_session.py` | 17-363 | SQLiteSession |
| `src/agents/extensions/memory/redis_session.py` | 47-279 | RedisSession |
| `src/agents/memory/openai_conversations_session.py` | 23-127 | OpenAI 服务端 Session |
| `src/agents/run_state.py` | 183-1096 | RunState 暂停/恢复 |
| `src/agents/run.py` | 197 | Runner 运行循环 |
