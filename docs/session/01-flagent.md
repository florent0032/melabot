# FlAgent Session 机制分析

## 架构概述

FlAgent 采用两级会话架构：**元数据层**（`sessions` 表，由 `SessionManager` 管理）和**消息层**（`messages` 表，由 `SQLiteSessionStore` 管理）。两者共存于同一个 SQLite 数据库文件 `.data/flagent.db`。

## 会话标识

- **session_id**: `uuid4().hex`，32 位十六进制字符串
- **user_key**: 用户标识，默认 `"default"`，JWT 认证时为用户 ID

## 数据库 Schema

### sessions 表

```sql
-- flagent/core/memory/session_manager.py (lines 74-91)
CREATE TABLE sessions (
    session_id  TEXT PRIMARY KEY,        -- uuid4 hex
    user_key    TEXT NOT NULL DEFAULT 'default',
    title       TEXT,
    model       TEXT,
    persona_id  TEXT,
    input_tokens   INTEGER DEFAULT 0,
    output_tokens  INTEGER DEFAULT 0,
    total_tokens   INTEGER DEFAULT 0,
    created_at  TEXT NOT NULL,           -- ISO 8601 UTC
    updated_at  TEXT NOT NULL,           -- 每次变更刷新
    archived    INTEGER DEFAULT 0,       -- 软归档
    meta        TEXT DEFAULT '{}'        -- JSON 扩展字段
);
CREATE INDEX idx_sessions_user_updated ON sessions(user_key, updated_at DESC);
```

### messages 表

```sql
-- flagent/core/memory/session_db.py (lines 111-125)
CREATE TABLE messages (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id   TEXT NOT NULL,
    role         TEXT,                    -- user/assistant/system/tool
    item_type    TEXT DEFAULT 'message',  -- message/summary/tool_call/tool_result/event
    tool_call_id TEXT,                    -- 从 ToolUseBlock/ToolResultBlock 提取
    tool_name    TEXT,                    -- 提取的工具名
    active       INTEGER DEFAULT 1,       -- 软删除：0 = 已停用（压缩/摘要后）
    data         TEXT NOT NULL,           -- JSON 序列化的完整消息
    created_at   TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_messages_session_id_id   ON messages(session_id, id);
CREATE INDEX idx_messages_session_id_type ON messages(session_id, item_type);
```

## 消息序列化

```python
# flagent/core/memory/message_serializer.py (lines 1-35)
# Pydantic 模型序列化为带 __message_type__ 鉴别器的 JSON：
{
    "__message_type__": "user",
    "data": {"role": "user", "content": [{"type": "text", "text": "hello"}]}
}

# 反序列化时通过 MESSAGE_REGISTRY 映射回 Pydantic 类：
# "user"      -> UserMessage
# "assistant"  -> AssistantMessage
# "system"     -> SystemMessage
# "tool"       -> ToolMessage
```

## 会话生命周期

### 创建

```python
# session_manager.py (lines 132-179)
def new(self, user_key, title=None, model=None, ...):
    session_id = uuid4().hex
    meta = SessionMeta(session_id=session_id, user_key=user_key, ...)
    # 插入 sessions 表
    # 设置 _current[user_key] = session_id（内存路由）
```

### 更新

```python
# session_manager.py
def rename(session_id, title):       # 更新标题和 updated_at
def touch_usage(session_id, ...):    # 原子递增 token 计数器，刷新 updated_at
                                      # 每次 Agent 运行结束调用 (runner.py:347)
```

### 归档与删除

```python
def archive(session_id):             # 设置 archived=1，从默认列表隐藏
def delete(session_id):              # 三步清理：
    # 1. store.clear() 删除所有消息
    # 2. 删除 sessions 元数据行
    # 3. 清除 _stores 缓存和 _current 路由
```

### 当前会话路由

```python
def switch(user_key, session_id):         # 内存中切换当前会话
def get_or_create_current(user_key):      # 返回当前会话或创建新会话
def get_current_id(user_key):             # 先查内存 _current，再查 DB 最近更新
```

## 消息持久化

### 增量持久化（崩溃安全）

```python
# flagent/core/agent/runner.py (lines 94-102)
# AgentRunner.persist_messages() 在每步后调用 session.insert_batch()
# 用户消息在 LLM 调用前立即持久化 (line 255)
# assistant/tool 消息在每步后持久化 (line 311)
# 进程崩溃时不会丢失消息
```

### 字段提取

```python
# session_db.py (lines 207-264)
# 插入时从消息中提取：
_extract_role()        # 提取 role 字段
_extract_item_type()   # 提取 item_type 或 type，默认 "message"
_extract_tool_fields() # 从 ToolUseBlock/ToolResultBlock 提取 (tool_call_id, tool_name)
                       # 存入专用列以支持查询
```

## 会话压缩/摘要

### A. 运行时上下文压缩（内存中，每次 LLM 调用前）

```python
# flagent/core/context/manager.py (lines 1-119)
class ContextManager:
    def process(self, messages):
        # 1. 估算 token，低于 80% context_threshold 则跳过
        # 2. 工具结果压缩：LLM 分类 keep/compress/drop
        #    保护最近 3 个工具结果
        #    dropped 结果替换为 "[工具结果已省略以节省上下文]"
        # 3. 中间摘要：保留 head（系统+首轮）+ tail（最近 4 轮）
        #    中间部分总结为单条 SystemMessage
        # 4. 截断回退：truncate_by_turns(keep_turns=6)
        #    再 truncate_by_messages(max_messages=half)
        # 每步后 fix_tool_pairs() 确保 tool_use/tool_result 配对
```

### B. 运行后会话级压缩（持久化到 DB）

```python
# flagent/core/memory/session_db.py (lines 641-724)
def compact(self, strategy="summarize", preserve_last_n=20):
    if strategy in ("rolling_window", "truncate"):
        # 硬删除除最近 preserve_last_n 条外的所有消息
        ...
    elif strategy == "summarize"):
        # 调用 summarizer 生成结构化摘要
        # 插入为 item_type="summary" 的 SystemMessage
        # 旧消息软删除 (active=0)，保留用于审计
        # load() 时摘要始终排在最前
        #   ORDER BY CASE WHEN item_type='summary' THEN 0 ELSE 1 END
```

### 摘要提示词

```python
# flagent/core/memory/summarizer.py (lines 13-33)
SESSION_SUMMARY_PROMPT = """
请将以下对话历史总结为结构化摘要，包含以下五个部分：
1. 任务概述 - 对话的主要目标
2. 当前状态 - 任务进行到哪一步
3. 关键发现 - 重要的发现和结论
4. 下一步 - 接下来需要做什么
5. 需要保留的上下文 - 不能丢失的重要信息
"""
```

## 历史加载

```python
# flagent/core/agent/runner.py (lines 222-250)
# 1. session.load() 返回所有 active 消息，按 ID 排序，摘要在前
# 2. 组装：conversation = [systemMessage, *history_messages, userMessage]
# 3. 每次 LLM 调用前 ContextManager.process() 可能压缩
# 4. 运行后 _maybe_compact_session() 可能摘要旧历史
# 5. touch_usage() 更新 session 元数据的 token 计数
```

## 多用户隔离

- 每个 session 标记 `user_key`
- `SessionManager.list()` 按 `user_key` 过滤
- `get_current_id()` 维护 per-user 的 `_current` 字典
- REST 端点通过 JWT 依赖获取 `user_key`，所有操作限定当前用户
- `memories` 表也有 `user_key`，所有查询按用户过滤

## 搜索能力

**当前无全文搜索。** 可用的查询能力：
- 按用户列表（可选归档过滤和限制）
- 按类型获取消息（`get_by_type`）
- 获取最近 K 条消息（`get_recent`）
- 加载用于提示词（`load_for_prompt`）：最后摘要 + 最近 K 条
- 长期记忆 LIKE 搜索（`MemoryService.list`），但这是独立于会话消息的

## 关键文件

| 文件 | 行数 | 用途 |
|------|------|------|
| `flagent/core/memory/session.py` | 1-115 | BaseSession ABC, CompactionCapable 协议 |
| `flagent/core/memory/session_db.py` | 1-830 | SQLiteSessionStore：消息 CRUD、序列化、压缩 |
| `flagent/core/memory/session_manager.py` | 1-347 | SessionManager：元数据 CRUD、当前会话路由 |
| `flagent/core/memory/session_meta.py` | 1-31 | SessionMeta Pydantic 模型 |
| `flagent/core/memory/message_serializer.py` | 1-35 | 消息序列化/反序列化 |
| `flagent/core/memory/summarizer.py` | 1-91 | 摘要提示词和 summarizer 工厂 |
| `flagent/core/context/manager.py` | 1-119 | 运行时上下文压缩管线 |
| `flagent/core/context/compressor.py` | 1-310 | 工具结果压缩、中间摘要 |
| `flagent/core/context/token_counter.py` | 1-94 | Token 估算（中文 1:1，其他 2:1）|
| `flagent/core/context/truncator.py` | 1-141 | 截断策略、fix_tool_pairs |
| `flagent/core/agent/runner.py` | 1-382 | AgentRunner：会话解析、历史加载、增量持久化 |
| `flagent/server/services/session_service.py` | 1-158 | 服务层包装、DTO 转换 |
| `flagent/server/routers/sessions.py` | 1-83 | REST API |
