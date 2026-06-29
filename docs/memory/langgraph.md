# LangGraph Memory 架构

> 源码路径：`/home/florent/projects/agent/langgraph/`

LangGraph 实现了**双层记忆系统**：Checkpoint（线程内图状态快照）+ Store（跨线程 KV 存储）。两者解耦，互不干扰。

---

## 1. 整体架构

```
┌────────────────────────────────────────────────┐
│                  LangGraph                      │
│                                                │
│  ┌──────────────────┐  ┌─────────────────────┐ │
│  │   Checkpoint     │  │      Store           │ │
│  │  (线程内状态)     │  │   (跨线程记忆)       │ │
│  │                  │  │                     │ │
│  │  对话历史        │  │  用户偏好            │ │
│  │  图节点状态      │  │  事实知识            │ │
│  │  channel 值      │  │  会话间共享数据      │ │
│  │                  │  │                     │ │
│  │  InMemory        │  │  InMemory           │ │
│  │  SQLite          │  │  SQLite             │ │
│  │  PostgreSQL      │  │  PostgreSQL         │ │
│  └──────────────────┘  └─────────────────────┘ │
└────────────────────────────────────────────────┘
```

---

## 2. Checkpoint 系统（图状态持久化）

### 核心抽象

文件：`libs/checkpoint/langgraph/checkpoint/base/__init__.py`

#### Checkpoint (TypedDict)

```python
class Checkpoint(TypedDict):
    v: int                              # 格式版本
    id: str                             # 单调递增 ID
    ts: str                             # ISO 时间戳
    channel_values: dict[str, Any]      # 所有 channel 状态快照
    channel_versions: dict[str, str]    # 每 channel 单调版本字符串
    versions_seen: dict[str, dict]      # 每个节点已看到的版本
    updated_channels: list[str] | None  # 更新的 channels
```

#### CheckpointMetadata (TypedDict)

```python
class CheckpointMetadata(TypedDict):
    source: str         # "input" / "loop" / "update" / "fork"
    step: int           # 步骤号
    parents: dict       # 父 checkpoint 映射
    run_id: str | None  # 运行 ID
    # + delta channel 计数器
```

#### CheckpointTuple (NamedTuple)

```python
CheckpointTuple = NamedTuple(
    config, checkpoint, metadata,
    parent_config, pending_writes
)
```

#### BaseCheckpointSaver[V]

所有 checkpoint saver 的抽象基类：

| 方法 | 用途 |
|------|------|
| `get(config)` / `get_tuple(config)` | 获取 checkpoint |
| `list(config, filter, before, limit)` | 列出 checkpoints |
| `put(config, checkpoint, metadata, new_versions)` | 存储 checkpoint |
| `put_writes(config, writes, task_id, task_path)` | 存储中间写入 |
| `delete_thread(thread_id)` | 删除线程 |
| `delete_for_runs(run_ids)` | 按运行 ID 删除 |
| `copy_thread(source, target)` | 线程分叉 |
| `prune(thread_ids, strategy)` | 修剪旧 checkpoints |
| `get_delta_channel_history(config, channels)` | 获取 delta channel 历史（beta） |

所有操作都有异步对应（`aget_tuple`, `aput`, 等）。

**`thread_id`** 是主键。Config 通过 `{"configurable": {"thread_id": "..."}}` 传递。

### 序列化

`SerializerProtocol`（默认 `JsonPlusSerializer`）：
- JSON + pickle 回退
- msgpack 支持
- `EncryptedSerializer` 装饰器添加加密

---

## 3. Checkpoint 实现

| 实现 | 后端 | 说明 |
|------|------|------|
| `InMemorySaver` | Python dicts | 测试/调试用。三个存储结构：`storage`（thread→ns→id→(checkpoint,metadata,parent)）、`writes`、`lobs` |
| `SqliteSaver` | SQLite | 轻量同步使用。另有 `AsyncSqliteSaver` |
| `PostgresSaver` | PostgreSQL | 生产级。表：`checkpoints`、`checkpoint_blobs`、`checkpoint_writes`，JSONB 列，迁移支持 |

---

## 4. Delta Channel 系统（Beta）

大状态的优化：

- `DeltaChannel` 在非快照步骤仅在 `channel_values` 中存储哨兵
- 实际 delta 累积在 `checkpoint_writes` 中
- 重建时沿 parent 链走 `get_delta_channel_history()` 直到找到 `_DeltaSnapshot` blob
- 减少频繁写入 channel 的存储

---

## 5. Store 系统（跨线程长期记忆）

### 核心抽象

文件：`libs/checkpoint/langgraph/store/base/__init__.py`

#### BaseStore

与 Checkpoint 不同：Store **跨线程持久化**，支持**层次化命名空间**。

| 方法 | 用途 |
|------|------|
| `get(namespace, key)` | 获取单条 |
| `put(namespace, key, value, index, ttl)` | 存储（可选向量索引和 TTL） |
| `delete(namespace, key)` | 删除 |
| `search(namespace_prefix, query, filter, limit)` | 搜索（支持向量相似度） |
| `list_namespaces(prefix, suffix, max_depth)` | 列出命名空间 |

所有操作都有异步对应。

#### Item

```python
class Item:
    namespace: tuple[str, ...]  # 层次化命名空间
    key: str
    value: dict
    created_at: datetime
    updated_at: datetime
```

#### SearchItem

扩展 Item，附加可选的 `score`（向量相似度结果）。

### 过滤操作符

`$eq`, `$ne`, `$gt`, `$gte`, `$lt`, `$lte`

### 命名空间通配符

支持 `*` 匹配，用于前缀/后缀模式。

---

## 6. Store 实现

### InMemoryStore

文件：`libs/checkpoint/langgraph/store/memory/__init__.py`

- Dict 支持
- 可选的余弦相似度向量搜索（numpy 加速）
- 存储：`_data`（namespace→key→Item）+ `_vectors`（namespace→key→path→embedding）

### 数据库实现

| 实现 | 位置 |
|------|------|
| `PostgresStore` | `checkpoint-postgres/langgraph/store/postgres/` |
| `SqliteStore` | `checkpoint-sqlite/langgraph/store/sqlite/` |

---

## 7. 向量/语义搜索

通过 `IndexConfig` 启用：

```python
class IndexConfig:
    dims: int                    # embedding 维度
    embed: EmbeddingsFunc        # embedding 函数
    fields: list[str] | None     # 要索引的字段路径
```

Store 的 `put()` 方法接受 `index` 参数，控制是否对 value 的特定字段生成 embedding。

`search()` 方法支持 `query` 参数进行向量相似度搜索，返回按 `score` 排序的 `SearchItem` 列表。

---

## 8. TTL 支持

通过 `TTLConfig` 启用：

```python
class TTLConfig:
    default_ttl: int | None      # 默认 TTL（分钟）
    sweep_interval: int | None   # 清理间隔（分钟）
```

`put()` 方法接受 `ttl` 参数覆盖默认值。过期 items 在 sweep 时被删除。

---

## 9. Cache 系统

文件：`libs/checkpoint/langgraph/cache/base/__init__.py`

### BaseCache[ValueT]

```python
class BaseCache(Protocol[ValueT]):
    async def get(self, keys: list[str]) -> dict[str, ValueT | None]: ...
    async def set(self, pairs: dict[str, ValueT], ttl: int | None = None) -> None: ...
    async def clear(self, namespaces: list[str] | None = None) -> None: ...
```

实现：
- `MemoryCache`（`cache/memory/`）
- `RedisCache`（`cache/redis/`）

---

## 10. Checkpoint vs Store 对比

| 维度 | Checkpoint | Store |
|------|-----------|-------|
| **作用域** | 线程内 | 跨线程 |
| **粒度** | Channel 级值 + 版本 | KV（层次命名空间） |
| **历史类型** | 分支 parent 链，支持 fork | 无分支，覆盖写 |
| **语义搜索** | 否 | 可选（IndexConfig） |
| **TTL** | 否 | 可选（TTLConfig） |
| **主要用途** | 图状态快照、暂停/恢复 | 用户偏好、事实知识、跨会话共享 |

---

## 11. 与 FlAgent 的对比

| 维度 | LangGraph | FlAgent 现状 |
|------|-----------|-------------|
| 线程内状态 | Checkpoint（channel 版本化快照） | Session（消息列表 + soft-delete） |
| 跨线程记忆 | Store（命名空间 KV + 向量搜索） | MemoryService（CRUD + LIKE 搜索） |
| 向量搜索 | 内置 IndexConfig | 无 |
| TTL | 内置 TTLConfig | 无 |
| 序列化 | JsonPlusSerializer（JSON + pickle + msgpack） | message_serializer（JSON + __message_type__） |
| 分叉 | `copy_thread` | 无 |
| 修剪 | `prune(strategy)` | 无 |
| 缓存 | BaseCache（Memory / Redis） | 无 |

---

## 12. 可借鉴的设计

### 命名空间分层

```python
# LangGraph 的命名空间设计
store.put(namespace=("users", "user123", "preferences"), key="theme", value={"dark": True})
store.put(namespace=("users", "user123", "facts"), key="language", value={"primary": "zh"})

# FlAgent 可以借鉴：将 type + user_key 组合为命名空间
# 替代当前的 type 字段 + LIKE 搜索
```

### 向量搜索集成

```python
# LangGraph 的 IndexConfig
index_config = IndexConfig(
    dims=1536,
    embed=lambda texts: openai.embeddings.create(input=texts, model="text-embedding-3-small"),
    fields=["value.content"]  # 只索引 value 的 content 字段
)

# FlAgent 可以借鉴：为 memories 表添加 embedding 列
# 用 SQLite-vss 或独立 FAISS/Chroma 实现语义搜索
```

### Checkpoint 作为 Session 替代

LangGraph 的 Checkpoint 比 FlAgent 的 Session 更强大：
- 完整图状态快照（不只是消息列表）
- 分叉支持（`copy_thread`）
- 版本化 channel
- 但复杂度也更高

对于 FlAgent 的对话场景，Session 模型已经足够。但如果未来要支持多 agent 协作或复杂工作流，Checkpoint 模型值得考虑。
