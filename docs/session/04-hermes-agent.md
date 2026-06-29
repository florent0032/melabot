# Hermes-Agent Session 机制分析

## 架构概述

Hermes-Agent 使用集中式 SQLite 数据库（`SessionDB` 类，~4120 行）管理所有会话持久化。支持 WAL 模式、FTS5 全文搜索、压缩链式会话分割、原子压缩锁。

## SessionDB 核心类

```python
# hermes_state.py (line 376)
class SessionDB:
    def __init__(self, db_path):
        self.conn = sqlite3.connect(db_path, check_same_thread=False, timeout=1.0)
        # isolation_level=None：手动事务管理
        apply_wal_with_fallback(self.conn)
        self._init_schema()
```

### 写入竞争模型

```python
# hermes_state.py (lines 384-397, 545-595)
def _execute_write(self, fn):
    """BEGIN IMMEDIATE 事务 + 随机抖动重试（20-150ms，最多 15 次）"""
    for attempt in range(15):
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            result = fn()
            self.conn.execute("COMMIT")
            return result
        except sqlite3.OperationalError:
            time.sleep(random.uniform(0.02, 0.15))
    # 每 50 次成功写入执行一次 PASSIVE WAL checkpoint
```

## 数据库 Schema

```sql
-- hermes_state.py (lines 229-308)
CREATE TABLE sessions (
    id              TEXT PRIMARY KEY,
    source          TEXT NOT NULL,          -- 'cli', 'telegram', 'discord', 'tui', 'tool', 'cron'
    parent_session_id TEXT REFERENCES sessions(id),  -- 压缩链自引用
    model           TEXT,
    model_config    TEXT,                   -- JSON
    system_prompt   TEXT,
    started_at      REAL,
    ended_at        REAL,
    end_reason      TEXT,                   -- 'compression', 'user', 'error'
    message_count   INTEGER,
    tool_call_count INTEGER,
    input_tokens    INTEGER,
    output_tokens   INTEGER,
    cache_read_tokens  INTEGER,
    cache_write_tokens INTEGER,
    reasoning_tokens   INTEGER,
    title           TEXT,
    archived        INTEGER,
    rewind_count    INTEGER,
    -- handoff 列...
);

CREATE TABLE messages (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id          TEXT REFERENCES sessions(id),
    role                TEXT,
    content             TEXT,
    tool_call_id        TEXT,
    tool_calls          TEXT,               -- JSON
    tool_name           TEXT,
    timestamp           REAL,
    token_count         INTEGER,
    finish_reason       TEXT,
    reasoning           TEXT,
    reasoning_content   TEXT,
    reasoning_details   TEXT,               -- JSON
    platform_message_id TEXT,
    observed            INTEGER,
    active              INTEGER NOT NULL DEFAULT 1  -- 软删除用于 rewind
);

CREATE TABLE state_meta (scope TEXT, key TEXT, value TEXT, ...);
CREATE TABLE compression_locks (session_id TEXT PRIMARY KEY, holder TEXT, acquired_at REAL, expires_at REAL);
```

## FTS5 全文搜索

```sql
-- hermes_state.py (lines 320-373)
-- 标准 FTS5（unicode61 分词器）
CREATE VIRTUAL TABLE messages_fts USING fts5(
    content, tool_name, tool_calls,
    content=messages, content_rowid=id
);

-- Trigram FTS5（CJK 子串搜索）
CREATE VIRTUAL TABLE messages_fts_trigram USING fts5(
    content, tool_name, tool_calls,
    content=messages, content_rowid=id,
    tokenize='trigram'
);

-- INSERT/DELETE/UPDATE 触发器自动维护两个 FTS 表
```

### 搜索方法

```python
# hermes_state.py (line 2699)
def search_messages(self, query, ...):
    # 路径 1：标准 FTS5 MATCH（非 CJK 查询）
    # 路径 2：Trigram FTS5（CJK 查询，3+ 字符/token）
    # 路径 3：LIKE 回退（短 CJK 查询，1-2 字符）

    # 返回：snippet() 高亮、周围上下文（前后 1 条消息）、会话元数据
    # 支持：source/role 过滤、按 newest/oldest/BM25 排序
```

## 压缩链式会话分割

### 分割流程

```python
# agent/conversation_compression.py (lines 501-536)
# 在 compress_context() 中：
# 1. 结束旧会话
agent._session_db.end_session(agent.session_id, "compression")

# 2. 生成新会话 ID
new_id = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"

# 3. 创建新会话，设置 parent_session_id = 旧会话 ID
agent._session_db.create_session(new_id, parent=old_id, ...)

# 4. 标题自动编号
title = get_next_title_in_lineage(new_id)

# 5. 重置 flush cursor
agent._last_flushed_db_idx = 0
```

### 谱系遍历

```python
# hermes_state.py
def _session_lineage_root_to_tip(session_id):  # line 2406
    """沿 parent_session_id 向后走到根，返回 root-to-tip 链"""

def resolve_resume_session_id(session_id):      # line 2253
    """沿 parent_session_id 向前走到有消息的后代"""

def get_compression_tip(session_id):            # line 1520
    """沿压缩延续链向前走，返回链中最新会话"""

def get_messages_as_conversation(session_id, include_ancestors=True):  # line 2318
    """加载谱系中所有会话的消息，按 id 排序，去重重放的用户消息"""
```

## 原子压缩锁

```python
# hermes_state.py (lines 981-1105)
def try_acquire_compression_lock(self, session_id, holder, ttl_seconds=300):
    """基于 TTL 的原子锁，防止两个压缩路径竞争同一 session_id"""
    # 使用 compression_locks 表
    # 锁持有到 compress + rotation 完成
    # TTL 用于崩溃恢复
```

## 上下文压缩机制

```python
# agent/context_compressor.py (line 271)
async def compress_context(self, agent, messages):
    # 1. 检查辅助压缩模型可行性
    # 2. 获取压缩锁（原子，DB 支撑）
    # 3. 通知记忆提供者 on_pre_compress()
    # 4. 调用 context_compressor.compress(messages)
    # 5. 如果中止（辅助 LLM 失败），返回原消息
    # 6. 在 SQLite 中轮转会话（结束旧的，创建新的带 parent 链接）
    # 7. 通知上下文引擎和记忆提供者会话轮转
    # 8. 释放锁
```

### 压缩算法

```python
# agent/conversation_compression.py (line 522)
class ContextCompressor:
    # 1. 裁剪旧工具结果（廉价，无 LLM 调用）
    # 2. 保护头部消息（系统提示词 + 前 N 轮）
    # 3. 保护尾部消息（按 token 预算，最近 ~20K token）
    # 4. 用结构化 LLM 提示词摘要中间轮次
    # 5. 后续压缩迭代更新先前摘要

    # 阈值：max(int(context_length * 0.50), 64K)
```

## 记忆管理器集成

```python
# agent/memory_manager.py (line 244)
class MemoryManager:
    def on_session_switch(self, new_id, parent_id, reset, reason):
        """通知所有提供者 session_id 轮转（压缩、/resume、/branch、/new）"""

    def on_pre_compress(self, messages):
        """压缩前通知提供者，返回文本用于摘要提示词"""
```

## 消息持久化

```python
# run_agent.py (line 1507)
def _flush_messages_to_session_db(self):
    """从 _last_flushed_db_idx 迭代，调用 session_db.append_message() 持久化每条新消息"""
    # 去重游标确保不重复写入
    # 压缩后重置为 0
```

## 恢复流程

```python
# 使用 /resume 时：
# 1. resolve_resume_session_id() 沿压缩链向前走找到有消息的后代
# 2. get_messages_as_conversation(session_id, include_ancestors=True) 加载完整谱系
```

## 搜索工具

```python
# tools/session_search_tool.py
# 三种调用模式：
# DISCOVERY：传 query → FTS5 搜索 + 谱系去重 + 锚定视图
# SCROLL：传 session_id + around_message_id → 锚定窗口
# BROWSE：无参数 → 最近会话列表
```

## 关键文件

| 文件 | 行数 | 用途 |
|------|------|------|
| `hermes_state.py` | 376-4120 | SessionDB、Schema、FTS5、压缩锁 |
| `hermes_state.py` | 229-308 | SCHEMA_SQL |
| `hermes_state.py` | 320-373 | FTS5 虚拟表 + 触发器 |
| `hermes_state.py` | 545-595 | _execute_write 抖动重试 |
| `hermes_state.py` | 2699-3008 | search_messages FTS5 搜索 |
| `agent/context_compressor.py` | 271-614 | compress_context 编排 |
| `agent/conversation_compression.py` | 522-670 | ContextCompressor 类 |
| `agent/conversation_compression.py` | 501-536 | 会话分割 |
| `agent/memory_manager.py` | 244-553 | MemoryManager 提供者编排 |
| `tools/session_search_tool.py` | 1-500 | 会话搜索工具 |
