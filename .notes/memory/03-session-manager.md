# SessionManager — 会话生命周期管理

## 职责

管理会话的元数据（sessions 表）和"当前会话"路由，不直接操作消息正文。

**文件**：`flagent/core/memory/session_manager.py`

## 数据库 Schema

```sql
CREATE TABLE sessions (
    session_id    TEXT PRIMARY KEY,
    user_key      TEXT NOT NULL DEFAULT 'default',
    title         TEXT,
    model         TEXT,
    persona_id    TEXT,
    input_tokens  INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens  INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    archived      INTEGER NOT NULL DEFAULT 0,
    meta          TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX idx_sessions_user_updated ON sessions (user_key, updated_at DESC);
```

## SessionMeta 模型

```python
class SessionMeta(BaseModel):
    session_id: str
    user_key: str = "default"     # 用户标识（platform:type:id 格式）
    title: str = ""
    model: str = ""               # 使用的模型
    persona_id: str = ""
    input_tokens: int = 0         # 累计输入 token
    output_tokens: int = 0        # 累计输出 token
    total_tokens: int = 0         # 累计总 token
    created_at: str = ""
    updated_at: str = ""
    archived: bool = False        # 归档标记
    meta: dict = Field(default_factory=dict)
```

## 核心 API

### 创建会话

```python
async def new(self, user_key="default", title="", model="", session_id=None, set_current=True):
    sid = session_id or uuid4().hex
    now = _now_iso()
    meta = SessionMeta(session_id=sid, user_key=user_key, title=title, model=model, ...)
    # 写入 sessions 表
    conn.execute("INSERT INTO sessions (...) VALUES (...)", ...)
    if set_current:
        self._current[user_key] = sid  # 设为当前会话
    return meta
```

### 当前会话路由

```python
_current: dict[str, str] = {}  # user_key → session_id 内存缓存

async def get_current_id(self, user_key="default"):
    # 1. 先看内存缓存
    sid = self._current.get(user_key)
    if sid is not None:
        return sid
    # 2. 回落到 DB：取最近更新的会话
    sessions = await self.list(user_key=user_key, limit=1)
    if sessions:
        self._current[user_key] = sessions[0].session_id
        return sessions[0].session_id
    return None

async def get_or_create_current(self, user_key="default"):
    sid = await self.get_current_id(user_key)
    if sid is not None:
        return sid
    meta = await self.new(user_key=user_key)
    return meta.session_id
```

**设计**：内存缓存 + DB 兜底。大多数情况下直接从内存取，DB 只在缓存 miss 时查询。

### Store 复用

```python
_stores: dict[str, SQLiteSessionStore] = {}  # session_id → store 实例缓存

def get_store(self, session_id) -> SQLiteSessionStore:
    store = self._stores.get(session_id)
    if store is None:
        store = SQLiteSessionStore(session_id=session_id, db_path=self.db_path)
        self._stores[session_id] = store
    return store
```

**复用**：同一个 session_id 的 Store 实例只创建一次，避免重复建连接。

### 用量累加

```python
async def touch_usage(self, session_id, input_tokens=0, output_tokens=0, total_tokens=0):
    conn.execute("""
        UPDATE sessions
        SET input_tokens = input_tokens + ?,
            output_tokens = output_tokens + ?,
            total_tokens = total_tokens + ?,
            updated_at = ?
        WHERE session_id = ?
    """, (input_tokens, output_tokens, total_tokens, _now_iso(), session_id))
```

每次 run 结束后调用，累加本轮的 token 用量到会话元数据。

### 会话删除

```python
async def delete(self, session_id):
    # 1. 清空消息正文
    store = self.get_store(session_id)
    await store.clear()
    # 2. 删除元数据行
    conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
    # 3. 清缓存
    self._stores.pop(session_id, None)
    for uk, sid in list(self._current.items()):
        if sid == session_id:
            self._current.pop(uk, None)
```

## 与 Runner 的集成

```python
# runner.py
session, resolved_session_id = await self._resolve_session(
    session=session,
    session_manager=session_manager,
    user_key=user_key,
    session_id=session_id,
    agent=agent,
)

# _resolve_session 逻辑：
# 1. 直接传了 session → 原样用
# 2. 传了 session_manager → 用指定 session_id，或 get_or_create_current
# 3. 都没传 → 无持久化
```
