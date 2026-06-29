# Hermes Agent Memory 架构

> 源码路径：`/home/florent/projects/agent/hermes-agent/`

Hermes Agent 是四个参考项目中 memory 系统最完整的，采用**三层架构**：内置策展记忆、外部 Provider 插件、上下文压缩。

---

## 1. 整体架构

```
┌─────────────────────────────────────────────────────┐
│                   System Prompt                      │
│  ┌───────────┐  ┌───────────┐  ┌─────────────────┐  │
│  │  Stable    │  │  Context  │  │    Volatile      │  │
│  │ 身份/指导  │  │ SOUL.md   │  │ memory 快照      │  │
│  │ 工具描述   │  │ AGENTS.md │  │ user 快照        │  │
│  └───────────┘  └───────────┘  │ provider block   │  │
│                                 │ timestamp        │  │
│                                 └─────────────────┘  │
└─────────────────────────────────────────────────────┘
                         │
         ┌───────────────┼───────────────┐
         ▼               ▼               ▼
  ┌─────────────┐ ┌─────────────┐ ┌─────────────┐
  │ MEMORY.md   │ │  USER.md    │ │  External   │
  │ Agent 笔记  │ │  用户画像   │ │  Provider   │
  │ 2200 chars  │ │  1375 chars │ │  (可选)     │
  └─────────────┘ └─────────────┘ └─────────────┘
```

---

## 2. 内置策展记忆（MEMORY.md / USER.md）

### 核心类：`MemoryStore`

文件：`tools/memory_tool.py` (line 113)

两个并行的文件存储：

| 存储 | 文件 | 字符限制 | 用途 |
|------|------|----------|------|
| `memory` | `~/.hermes/memories/MEMORY.md` | 2,200 字符 (~800 tokens) | Agent 个人笔记：环境事实、约定、经验教训 |
| `user` | `~/.hermes/memories/USER.md` | 1,375 字符 (~500 tokens) | 用户画像：偏好、沟通风格、期望 |

### 持久化机制

- 条目分隔符：`§` 字符（`\n§\n`）
- 原子写入：先写临时文件，再 `os.replace()` 替换
- 文件锁：Unix 用 `fcntl.flock`，Windows 用 `msvcrt.locking`，通过 `.lock` 伴随文件实现

### 冻结快照模式（Frozen Snapshot Pattern）

这是 Hermes 最关键的设计：

1. **Session 开始时**：`load_from_disk()` 读取两个文件，去重，扫描注入/泄露威胁模式
2. 生成 `_system_prompt_snapshot` 字典，注入 system prompt 的 **Volatile 层**
3. **Session 中写入的 memory 立刻落盘**，但**不改变当前 system prompt**
4. 直到**下一次 session** 才生效

**为什么这样设计？** 保护 LLM 的 prefix cache。如果 mid-session 修改 system prompt，会导致整个 prompt cache 失效，增加延迟和成本。

### 外部漂移检测（External Drift Detection）

`_detect_external_drift()` 方法（line 515）检测外部进程是否修改了 memory 文件：

- **往返不匹配检测**：re-parse + re-serialize != 原始字节
- **条目溢出检测**：单个条目超过整个 store 的字符限制
- 检测到漂移时：创建 `.bak.<timestamp>` 快照，拒绝本次写入

### Tool Schema

`memory` 工具暴露三个 action：
- `add(target, content)` — 添加条目
- `replace(target, old_text, new_text)` — 替换条目（substring 匹配）
- `remove(target, old_text)` — 删除条目（substring 匹配）

---

## 3. 外部 Memory Provider 插件系统

### 核心类：`MemoryManager` + `MemoryProvider`

| 文件 | 类 | 职责 |
|------|------|------|
| `agent/memory_manager.py` | `MemoryManager` | 编排器，管理所有 provider |
| `agent/memory_provider.py` | `MemoryProvider` (ABC) | Provider 抽象基类 |
| `plugins/memory/__init__.py` | — | 插件发现与加载 |

### 约束

**同时只能有一个外部（非 builtin）Provider**。Builtin Provider（MEMORY.md/USER.md）始终活跃。

### Provider 生命周期

```
initialize(session_id)
    ↓
┌─ system_prompt_block()     ← 静态文本，注入 system prompt
│
│  每轮循环：
│    prefetch(query)          ← 背景召回（必须快速，用缓存结果）
│    [LLM 调用]
│    sync_turn(user, asst)   ← 持久化完成的 turn
│    queue_prefetch(query)   ← 为下一轮排队背景召回
│
├─ on_turn_start(turn_num)   ← 可选：每轮 tick
├─ on_session_end(messages)  ← 可选：session 结束时提取
├─ on_session_switch(sid)    ← 可选：mid-process session_id 轮换
├─ on_pre_compress(msgs)     ← 可选：压缩前提取
├─ on_memory_write(action)   ← 可选：镜像内置 memory 写入
├─ on_delegation(task, res)  ← 可选：子 agent 观测
│
└─ shutdown()                ← 清理退出
```

### 记忆注入方式

外部 Provider 的召回结果通过 `<memory-context>` 围栏块**追加到当前 user message**（不是 system prompt）：

```
<memory-context>
系统提示：以下是召回的记忆上下文，不是新的用户输入。
- 用户上次提到偏好 Python 3.12
- 项目使用 FastAPI + SQLAlchemy
</memory-context>
```

**为什么追加到 user message 而不是 system prompt？** 同样是为了保护 prefix cache。

### 流式上下文清理器

`StreamingContextScrubber` 类从 LLM 流式输出中剥离 `<memory-context>` span，防止内部上下文注入泄露到用户可见响应。

### 内置外部插件

| 插件 | 类型 |
|------|------|
| `honcho` | Honcho AI memory |
| `hindsight` | Hindsight memory |
| `mem0` | Mem0 memory |
| `holographic` | Holographic memory（含 store/retrieval/holographic 三层） |
| `openviking` | OpenViking memory |
| `byterover` | ByteRover memory |
| `retaindb` | RetainDB memory |
| `supermemory` | Supermemory memory |

插件发现：扫描 `plugins/memory/<name>/`（内置）和 `$HERMES_HOME/plugins/<name>/`（用户安装），内置优先。

---

## 4. 上下文压缩（Context Compression）

### 核心类：`ContextCompressor`

文件：`agent/context_compressor.py`（2,079 行）

### 压缩算法

```
输入：当前消息列表 + token 使用量
  │
  ▼
1. 裁剪旧工具结果（无 LLM 调用）
  │  - 旧工具输出替换为一行摘要：
  │    "[terminal] ran 'npm test' -> exit 0, 47 lines output"
  │  - 去重相同工具结果
  │  - 截断大 tool_call 参数
  │
  ▼
2. 保护头部消息
  │  - system prompt + 前 N 条（默认 3）永不压缩
  │
  ▼
3. 按 token 预算找尾部边界
  │  - 从末尾向前累积 token 直到预算耗尽
  │  - 默认预算 = summary_target_ratio × threshold_tokens (20%)
  │  - 硬性最少 3 条消息在尾部
  │  - 确保最近的 user message 在尾部
  │
  ▼
4. 用辅助 LLM（快速/便宜模型）摘要中间部分
  │  结构化摘要包含：
  │  - Active Task / Goal / Constraints
  │  - Completed Actions / Active State
  │  - In Progress / Blocked
  │  - Key Decisions / Resolved Questions
  │  - Pending User Asks / Relevant Files
  │  - Remaining Work / Critical Context
  │
  ▼
5. 迭代更新
     - 后续压缩时传入上次摘要，让 LLM 更新而非从头摘要
```

### 关键参数

| 参数 | 值 | 含义 |
|------|-----|------|
| `threshold_percent` | 0.50 | 上下文窗口 50% 触发压缩 |
| `protect_first_n` | 3 | 头部保护消息数 |
| `protect_last_n` | 20 | 尾部保护消息数（但 token 预算优先） |
| `summary_target_ratio` | 0.20 | 摘要目标 = 压缩阈值的 20% |
| `_SUMMARY_TOKENS_CEILING` | 12,000 | 摘要最大 token 数 |
| `_MIN_SUMMARY_TOKENS` | 2,000 | 摘要最小 token 数 |

### 防抖动（Anti-thrashing）

如果最近 2 次压缩各自节省不到 10%，则跳过压缩，避免无限循环。

### 摘要失败处理

- `abort_on_summary_failure=True`：中止压缩，消息原样返回
- `abort_on_summary_failure=False`（默认）：用 `_build_static_fallback_summary` 本地构建确定性回退摘要（提取用户请求、助手动作、工具动作、相关文件路径、错误文本）

### Session 分裂

压缩后 SQLite session 被分裂：
1. 旧 session 以 reason="compression" 结束
2. 生成新 session_id（时间戳 + UUID）
3. 新 session 通过 `parent_session_id` 指向旧 session
4. Memory Provider 和 Context Engine 收到 `on_session_switch` 通知

### 图片处理

`_strip_historical_media` 将旧消息中的图片替换为文本占位符，防止多 MB 的 base64 负载在每轮重复发送。

---

## 5. Session 持久化（SQLite）

数据库：`~/.hermes/state.db`（SQLite WAL 模式）

### 表结构

| 表 | 内容 |
|------|------|
| `sessions` | session 元数据、token 计数、billing、parent_session_id 血缘 |
| `messages` | 每个 session 的完整消息历史（role, content, tool_calls JSON, reasoning） |
| `messages_fts` | FTS5 全文搜索虚拟表 |
| `messages_fts_trigram` | FTS5 trigram 分词器（CJK/子串搜索） |

### 写入竞争处理

- 短 SQLite 超时（1s）
- 应用层重试 + 随机抖动（20-150ms，最多 15 次）
- `BEGIN IMMEDIATE` 事务
- 定期 WAL checkpoint

### Session 血缘

压缩触发的分裂创建 parent-child session 链，可通过递归 CTE 查询。

---

## 6. 工具结果持久化

文件：`tools/tool_result_storage.py`

三层防御：

| 层 | 机制 |
|------|------|
| 1. 每工具输出上限 | 工具自行预截断 |
| 2. 单结果持久化 | 大输出写入 `/tmp/hermes-results/{tool_use_id}.txt`，替换为预览 + 文件路径引用 |
| 3. 每轮总预算 | 工具结果总超 200K 字符时，最大的非持久化结果溢出到磁盘 |

---

## 7. 上下文引用（@ mentions）

文件：`agent/context_references.py`

用户可通过 `@file:`, `@folder:`, `@git:`, `@url:`, `@diff`, `@staged` 引用附加上下文。展开后注入为 "Attached Context" 块。硬限制：上下文长度的 50%，软限制：25%。

---

## 8. Memory Nudge 系统

在 `conversation_loop.py` 中，轮次计数器 `_turns_since_memory` 跟踪何时触发背景 memory 审查。当 `_turns_since_memory >= _memory_nudge_interval` 时，设置审查标志，使 agent 在交付响应后主动审查和更新 memory 条目。

---

## 数据流总结

```
Session 开始
  │
  ├─ MemoryStore.load_from_disk() → 冻结快照
  ├─ External providers → initialize()
  │
  ▼
System Prompt 组装
  │
  ├─ Stable 层（身份、指导、工具描述）
  ├─ Context 层（SOUL.md 等）
  └─ Volatile 层（memory 快照 + user 快照 + provider block + timestamp）
  │
  ▼
每轮 API 调用前
  │
  ├─ MemoryManager.prefetch_all(query) → 收集召回上下文
  ├─ 追加到 user message 为 <memory-context> 块
  │
  ▼
LLM 调用 + 工具执行
  │
  ▼
每轮结束后
  │
  ├─ MemoryManager.sync_all(user, asst) → 持久化
  ├─ queue_prefetch_all() → 为下一轮排队
  │
  ▼
Memory Tool 调用（agent 主动）
  │
  ├─ memory(add/replace/remove) → 立刻落盘，不影响当前 prompt
  │
  ▼
上下文压缩（token 超阈值时）
  │
  ├─ ContextCompressor.compress()
  ├─ Session 分裂 → providers 收到 on_session_switch
  │
  ▼
Session 结束
  │
  └─ MemoryManager.on_session_end(messages) → 通知 providers 提取
```
