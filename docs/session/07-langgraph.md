# LangGraph Session 机制分析

## 架构概述

LangGraph 使用 **Checkpoint 系统**管理图执行状态的持久化。每个线程（thread）的图状态通过 Channel 快照序列化，支持暂停/恢复、时间旅行调试和人机交互。长期记忆通过独立的 **BaseStore** 提供。

## Checkpoint 系统

### BaseCheckpointSaver

```python
# libs/checkpoint/langgraph/checkpoint/base/__init__.py (lines 176-723)
class BaseCheckpointSaver:
    """所有检查点保存器的抽象基类"""

    serde: SerializerProtocol  # 默认 JsonPlusSerializer

    def get_tuple(config) -> CheckpointTuple:
        """按 config 获取检查点"""

    def put(config, checkpoint, metadata, new_versions):
        """存储检查点"""

    def put_writes(config, writes, task_id):
        """存储中间写入"""

    def list(config, filter, before, limit) -> Iterator[CheckpointTuple]:
        """列出检查点（支持过滤）"""

    def delete_thread(thread_id):
        """删除线程的所有检查点"""

    def copy_thread(source, target):
        """克隆线程历史"""

    def prune(thread_ids, strategy):
        """修剪旧检查点"""
```

### Checkpoint 结构

```python
# libs/checkpoint/langgraph/checkpoint/base/__init__.py (lines 92-124)
class Checkpoint(TypedDict):
    v: int                                # 格式版本（当前 1）
    id: str                               # 单调递增唯一 ID
    ts: str                               # ISO 8601 时间戳
    channel_values: dict[str, Any]        # Channel 名 -> 反序列化值
    channel_versions: ChannelVersions     # Channel 名 -> 版本字符串
    versions_seen: dict[str, ChannelVersions]  # 节点 -> channel -> 已见版本
    updated_channels: list[str] | None    # 此检查点中更新的 Channel
```

### CheckpointMetadata

```python
# libs/checkpoint/langgraph/checkpoint/base/__init__.py (lines 38-86)
class CheckpointMetadata:
    source: str          # "input" / "loop" / "update" / "fork"
    step: int            # 步数
    parents: dict        # checkpoint_ns -> parent_checkpoint_id
    run_id: str | None
    # delta channel 计数器...
```

### CheckpointTuple

```python
# line 139
class CheckpointTuple(NamedTuple):
    config: dict
    checkpoint: Checkpoint
    metadata: CheckpointMetadata
    parent_config: dict | None
    pending_writes: list[tuple] | None
```

## 线程管理

```python
# 线程身份完全通过 config["configurable"] 携带：
config = {
    "configurable": {
        "thread_id": "thread_123",           # 主键
        "checkpoint_ns": "subgraph_name",    # 子图命名空间
        "checkpoint_id": "specific_id",      # 特定检查点
    }
}

# CheckpointMetadata.parents 字典映射命名空间到父检查点 ID
# 支持 fork/时间旅行操作
```

## InMemorySaver

```python
# libs/checkpoint/langgraph/checkpoint/memory/__init__.py (lines 33-631)
class InMemorySaver:
    # 三个内存数据结构：
    storage: dict[thread_id, dict[ns, dict[checkpoint_id, (bytes, bytes, parent_id)]]]
    writes: dict[(thread_id, ns, checkpoint_id), dict[(task_id, idx), (task_id, channel, bytes, path)]]
    blobs: dict[(thread_id, ns, channel, version), (type_str, bytes)]

    # put() 方法 (line 427)：
    # 将 channel_values 从检查点体分离
    # 每个 channel 值存储为类型化 blob，键为 (thread, ns, channel, version)
    # 允许相同 channel 值跨检查点无重复引用

    # 版本生成 (line 619)：
    # "00000000000000000000000000000001.0.123456"
    # 32 位计数器 + 随机浮点数
```

## SqliteSaver

```python
# libs/checkpoint-sqlite/langgraph/checkpoint/sqlite/__init__.py
class SqliteSaver:
    # 同步 SQLite 检查点保存器
    # 使用 threading.Lock 保证线程安全
    # 支持 from_conn_string() 上下文管理器
    # 实现与 InMemorySaver 相同的 get_tuple/put/put_writes/list 模式
```

## 检查点序列化与恢复

```python
# libs/langgraph/langgraph/pregel/_checkpoint.py
def create_checkpoint(channels, ...):  # line 61
    """从活跃 channel 状态构建新的 Checkpoint"""
    # DeltaChannel 键写入 _DeltaSnapshot(value) blob
    # 其他 delta channel 被省略（从祖先写入恢复）

def channels_from_checkpoint(channels, checkpoint, ...):  # line 136
    """从检查点恢复 channel"""
    # 大多数 channel：spec.from_checkpoint(value)
    # DeltaChannel 值缺失时：调用 saver.get_delta_channel_history()
    #   遍历祖先并重放写入
```

## BaseStore 长期记忆

```python
# libs/checkpoint/langgraph/store/base/__init__.py
class BaseStore:
    """分层命名空间键值存储，支持可选向量搜索"""

    class Item:
        namespace: tuple[str, ...]    # 命名空间元组
        key: str                       # 键
        value: dict                    # 值
        created_at: str
        updated_at: str

    class SearchItem(Item):
        score: float | None            # 搜索相关性分数

    # 操作：GetOp, PutOp, SearchOp, ListOp
    # 支持 TTL、字段级索引、嵌入式语义搜索

# Checkpoint vs Store：
# Checkpoint 跟踪 per-thread 图执行状态
# Store 提供跨 thread 的长期记忆（用户偏好、知识库）
```

## Channel 类型

```python
# libs/langgraph/langgraph/channels/
class LastValue:                 # 存储单个值，并发写入报错
    # 默认用于简单状态键

class BinaryOperatorAggregate:   # 应用二元归约器
    # 用于 Annotated[list, operator.add] 状态键
    # 允许多个并行节点写入同一键

class Topic:                     # 发布/订阅主题
    # 多值 Channel

class EphemeralValue:            # 单写，读后清除

class DeltaChannel:              # 增量快照 Channel（beta）
    # 高效的 append-only 存储
```

## Pregel 运行时与检查点

```python
# libs/langgraph/langgraph/pregel/
# 执行循环：
# Plan  → 选择被 Channel 更新触发的 Actor
# Execute → 并行运行 Actor
# Update → 将 Actor 输出写入 Channel
# Checkpoint → 在每步边界创建检查点
# 重复直到没有 Actor 被调度或到达 END
```

## 人机交互（interrupt）

```python
# libs/langgraph/langgraph/types.py (line 811)
def interrupt(value: Any) -> Any:
    """暂停执行，将值发送给客户端"""
    # 需要 checkpointer
    # 客户端通过 Command(resume=...) 恢复

# 使用示例：
async def human_review(state):
    feedback = interrupt({"draft": state["draft"]})
    return {"feedback": feedback}

# 客户端：
result = await app.ainvoke(input)
if result interrupts:
    feedback = get_user_feedback(result.value)
    result = await app.ainvoke(Command(resume=feedback))
```

## 对 FlAgent 的参考价值

1. **Checkpoint 快照**：Channel 级别的状态快照比消息级持久化更细粒度，FlAgent 可以借鉴实现图执行的中间状态保存。
2. **线程身份隔离**：`thread_id` + `checkpoint_ns` 的两级命名空间支持子图隔离。
3. **BaseStore 长期记忆**：与 Checkpoint 分离的独立存储层，支持 TTL、向量搜索、分层命名空间。
4. **interrupt/Command 暂停恢复**：原生的人机交互支持，比 RunState 更底层。
5. **DeltaChannel**：高效的 append-only 存储，适合频繁更新的状态。

## 关键文件

| 文件 | 行数 | 用途 |
|------|------|------|
| `libs/checkpoint/langgraph/checkpoint/base/__init__.py` | 176-723 | BaseCheckpointSaver |
| `libs/checkpoint/langgraph/checkpoint/memory/__init__.py` | 33-631 | InMemorySaver |
| `libs/checkpoint-sqlite/langgraph/checkpoint/sqlite/` | — | SqliteSaver |
| `libs/langgraph/langgraph/pregel/_checkpoint.py` | 61-184 | 检查点创建/恢复 |
| `libs/langgraph/langgraph/channels/` | — | Channel 类型 |
| `libs/langgraph/langgraph/types.py` | 758-811 | Command, interrupt |
| `libs/langgraph/langgraph/store/base/__init__.py` | 1-200 | BaseStore 长期记忆 |
| `libs/langgraph/langgraph/pregel/main.py` | 448 | Pregel 运行时 |
