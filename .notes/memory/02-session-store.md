# SQLiteSessionStore — 会话消息存储

## 设计原则

一个 `SQLiteSessionStore` 实例对应一个 `session_id`，管理该会话的所有消息。

**文件**：`flagent/core/memory/session_db.py`

## 数据库 Schema

```sql
CREATE TABLE messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    role TEXT,                    -- user/assistant/system/tool
    item_type TEXT DEFAULT 'message',  -- message/summary/event
    tool_call_id TEXT,            -- 工具调用 ID（方便按工具查询）
    tool_name TEXT,               -- 工具名称（方便审计）
    active INTEGER DEFAULT 1,    -- 软删标记（压缩时旧消息置 0）
    data TEXT NOT NULL,           -- 序列化的完整消息 JSON
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- 索引
CREATE INDEX idx_messages_session_id_id ON messages (session_id, id);
CREATE INDEX idx_messages_session_id_type ON messages (session_id, item_type);
```

### 关键字段设计

- **`active`**：软删标记。压缩时旧消息 `active=0`，保留审计记录。`load()` 默认只返回 `active=1`。
- **`item_type`**：区分消息类型。`message`（普通消息）、`summary`（压缩摘要）、`event`（事件记录）。`load()` 时 summary 排在最前。
- **`tool_call_id` / `tool_name`**：从消息中提取的工具信息，独立成列方便按工具名查询和审计。
- **`data`**：完整消息的 JSON 序列化，包含所有内容块。

## 序列化机制

### MessageSerializer

```python
class MessageSerializer:
    @staticmethod
    def dumps(message: BaseModel) -> str:
        payload = {
            "__message_type__": message.role,  # "user"/"assistant"/"system"/"tool"
            "data": message.model_dump(),
        }
        return json.dumps(payload, ensure_ascii=False)

    @staticmethod
    def loads(data: str) -> Any:
        payload = json.loads(data)
        message_type = payload["__message_type__"]
        model_cls = MESSAGE_REGISTRY.get(message_type)  # role → Pydantic 类
        return model_cls.model_validate(payload["data"])
```

### MESSAGE_REGISTRY

```python
MESSAGE_REGISTRY = {
    "user": UserMessage,
    "assistant": AssistantMessage,
    "system": SystemMessage,
    "tool": ToolMessage,
}
```

**关键**：序列化时带上 `__message_type__` 标记，反序列化时能精确还原为对应的 Pydantic 类，而不是退化成普通 dict。这样 `load()` 回来的消息可以直接拼入 conversation 喂给 LLM。

### 序列化选择

```python
def _serialize(self, item):
    if isinstance(item, BaseModel):
        return MessageSerializer.dumps(item)  # Pydantic 消息：带类型标记
    return json.dumps(item, ensure_ascii=False, default=self._json_default)  # 其他：普通 JSON

def _deserialize(self, data):
    obj = json.loads(data)
    if isinstance(obj, dict) and "__message_type__" in obj:
        return MessageSerializer.loads(data)  # 有标记：精确还原
    return obj  # 无标记：返回 dict
```

## 核心 API

### load() — 加载历史

```python
async def load(self, include_inactive=False):
    active_clause = "" if include_inactive else "AND active = 1"
    # summary 类型排在最前，其余按 id 升序
    sql = f"""
        SELECT data FROM messages
        WHERE session_id = ? {active_clause}
        ORDER BY
            CASE WHEN item_type = 'summary' THEN 0 ELSE 1 END,
            id ASC
    """
    return [self._deserialize(row[0]) for row in conn.execute(sql, (self.session_id,))]
```

**排序逻辑**：summary 排在最前面（它代表被压缩的历史），然后是正常消息按时间顺序。

### insert() / insert_batch() — 增量写入

```python
async def insert(self, item, item_type_override=None):
    item = await self.on_before_add(item)  # Hook：可过滤/改写
    role = self._extract_role(item)
    item_type = item_type_override or self._extract_item_type(item)
    tool_call_id, tool_name = self._extract_tool_fields(item)
    data = self._serialize(item)

    conn.execute(
        "INSERT INTO messages (session_id, role, item_type, tool_call_id, tool_name, data) VALUES (?, ?, ?, ?, ?, ?)",
        (self.session_id, role, item_type, tool_call_id, tool_name, data),
    )
    await self.on_after_add(item)  # Hook：日志/trace
```

**`item_type_override`**：用于 `append_summary()` 时强制指定 `item_type="summary"`。

### deactivate_before() — 软删

```python
async def deactivate_before(self, keep_last_n):
    """把除最近 keep_last_n 条之外的 active 消息标记为 active=0"""
    conn.execute("""
        UPDATE messages SET active = 0
        WHERE session_id = ? AND active = 1
        AND id NOT IN (
            SELECT id FROM messages WHERE session_id = ? AND active = 1
            ORDER BY id DESC LIMIT ?
        )
    """, (self.session_id, self.session_id, keep_last_n))
```

**用途**：压缩时旧消息软删而非硬删，保留审计记录。通过 `include_inactive=True` 可查看完整历史。

### compact() — 压缩

三种模式：

```python
async def compact(self, strategy, summarizer):
    mode = strategy.get("mode", "rolling_window")
    preserve_last_n = strategy.get("preserve_last_n", 50)

    if mode == "summarize":
        # 1. 加载 active 消息
        active = await self.load()
        old_messages = active[:-preserve_last_n]

        # 2. 调用 LLM 生成摘要
        summary_text = await summarizer(old_messages)

        # 3. 追加摘要（item_type="summary"）
        await self.append_summary(summary_text)

        # 4. 旧消息软删
        await self.deactivate_before(keep_last_n=preserve_last_n + 1)

    elif mode in ("rolling_window", "truncate"):
        # 硬删：只保留最近 N 条
        conn.execute("""
            DELETE FROM messages WHERE session_id = ?
            AND id NOT IN (
                SELECT id FROM messages WHERE session_id = ?
                ORDER BY id DESC LIMIT ?
            )
        """, (self.session_id, self.session_id, preserve_last_n))
```

### load_for_prompt() — 拼 prompt 用

```python
async def load_for_prompt(self, recent_k=20, include_summary=True):
    recent_items = await self.get_recent(recent_k)
    if not include_summary:
        return recent_items
    summaries = await self.get_by_type("summary", limit=1)
    return summaries + recent_items  # 摘要 + 最近消息
```

## 并发安全

```python
_locks: ClassVar[dict[str, threading.RLock]] = {}  # 按 db_path 共享锁
_local = threading.local()  # 线程本地连接

def _conn(self):
    if not hasattr(self._local, "conn"):
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        self._local.conn = conn
    return self._local.conn
```

- **WAL 模式**：允许并发读写
- **线程本地连接**：每个线程有自己的连接，避免跨线程问题
- **RLock**：同一 db_path 的所有 Store 实例共享一把锁
