# FlAgent 记忆持久化系统总览

## 三层记忆架构

FlAgent 的记忆系统分为三层，每层有不同的存储、生命周期和用途：

```
┌───────────────────────────────────────────────────────┐
│  Layer 1: 会话消息（Session Messages）                 │
│  存储：SQLite messages 表                              │
│  生命周期：单次 run 内增量写入，run 间持久化            │
│  用途：多轮对话历史、工具调用记录                        │
├───────────────────────────────────────────────────────┤
│  Layer 2: 会话笔记（Session Notes）                    │
│  存储：.data/session_notes/{session_id}.md             │
│  生命周期：对话过程中异步提取，跨 run 累积              │
│  用途：结构化任务笔记，可作为压缩摘要源                  │
├───────────────────────────────────────────────────────┤
│  Layer 3: 长期记忆（Long-term Memory）                 │
│  存储：SQLite memories 表                              │
│  生命周期：永久，用户主动管理或 Agent 自主管理           │
│  用途：用户偏好、事实、画像，注入 system prompt          │
└───────────────────────────────────────────────────────┘
```

## 存储位置

所有持久化数据共用同一个 SQLite 文件：

```
.data/
├── flagent.db                    # 统一数据库
│   ├── sessions 表               # 会话元数据
│   ├── messages 表               # 会话消息正文
│   └── memories 表               # 长期记忆
└── session_notes/
    └── {session_id}.md           # 会话笔记（Markdown 文件）
```

## 核心组件

| 组件 | 文件 | 职责 |
|---|---|---|
| `BaseSession` | `core/memory/session.py` | Session 抽象接口 |
| `SQLiteSessionStore` | `core/memory/session_db.py` | SQLite 消息存储实现 |
| `SessionManager` | `core/memory/session_manager.py` | 会话生命周期管理 |
| `SessionMeta` | `core/memory/session_meta.py` | 会话元数据模型 |
| `MessageSerializer` | `core/memory/message_serializer.py` | 消息序列化/反序列化 |
| `MESSAGE_REGISTRY` | `core/memory/message_registry.py` | 消息类型注册表 |
| `SessionNoteTaker` | `core/memory/session_note.py` | 后台会话笔记提取 |
| `MemoryService` | `server/services/memory_service.py` | 长期记忆 CRUD |
| `MemoryTool` | `core/tools/memory_tool.py` | Agent 自主管理记忆的工具 |
| `retriever.py` | `core/memory/retriever.py` | 记忆检索 + LLM 相关性选择 |
| `summarizer.py` | `core/memory/summarizer.py` | LLM 摘要器 |

## 数据流

```
用户发送消息
    ↓
AgentRunner.run()
    ↓
┌─ 加载历史：session.load() → SQLite messages 表
├─ 构建 system prompt：注入长期记忆 <long-term-memory>
├─ 多轮循环：
│   ├─ LLM 调用 → 产生 assistant/tool 消息
│   ├─ 增量持久化：session.insert_batch() → SQLite
│   └─ SessionNoteTaker.try_extract() → .md 文件
└─ run 结束：
    ├─ 会话压缩：session.compact() → 摘要 + 软删旧消息
    └─ 用量更新：session_manager.touch_usage()
```

## 文件索引

```
flagent/core/memory/
├── __init__.py              # 统一导出
├── session.py               # BaseSession 抽象 + CompactionStrategy
├── session_db.py            # SQLiteSessionStore（核心存储实现）
├── session_meta.py          # SessionMeta 元数据模型
├── session_manager.py       # SessionManager 生命周期管理
├── message_serializer.py    # MessageSerializer（带类型标记）
├── message_registry.py      # MESSAGE_REGISTRY（role → class 映射）
├── session_note.py          # SessionNoteTaker（后台笔记）
├── summarizer.py            # LLM 摘要器
└── retriever.py             # 长期记忆检索 + LLM 选择

flagent/server/services/
└── memory_service.py        # MemoryService（长期记忆 CRUD）

flagent/server/schemas/
└── advanced.py              # MemoryDTO / MemoryUpsert
```
