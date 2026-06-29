# FlAgent 上下文管理系统总览

## 核心问题

LLM 有固定的上下文窗口（如 128K token），但 Agent 的多轮对话会不断累积消息：
- 用户消息、LLM 回复
- 工具调用结果（常常很大，如文件内容、搜索结果）
- 系统提示、长期记忆、技能指令

当累积超过窗口限制时，必须压缩或截断，否则 API 调用失败。

## FlAgent 的解决方案：三层管理

```
┌───────────────────────────────────────────────────────┐
│  Layer 1: 轮内压缩（ContextManager）                   │
│  每次调用 LLM 前自动触发，保证本轮不爆 token            │
│  渐进式降级：工具结果压缩 → 中间摘要 → 截断             │
├───────────────────────────────────────────────────────┤
│  Layer 2: 会话压缩（Session Compaction）                │
│  run 结束后按需触发，压缩持久化的历史消息                │
│  LLM 结构化摘要，保留最近 N 条                          │
├───────────────────────────────────────────────────────┤
│  Layer 3: 后台笔记（SessionNoteTaker）                  │
│  异步提取结构化笔记，不阻塞主对话                        │
│  压缩时可作为高质量摘要源                                │
└───────────────────────────────────────────────────────┘
```

## 关键组件

| 组件 | 文件 | 职责 |
|---|---|---|
| `ContextManager` | `context/manager.py` | 轮内压缩管线主入口 |
| `MessageCompressor` | `context/compressor.py` | 工具结果三级决策（keep/compress/drop） |
| `MiddleSummaryCompressor` | `context/compressor.py` | 护头护尾中间摘要（Hermes 式） |
| `ContextTruncator` | `context/truncator.py` | 按轮/按条截断 + tool 链修复 |
| `TokenCounter` | `context/token_counter.py` | Token 估算（中英差异化） |
| `SessionManager` | `memory/session_manager.py` | 会话生命周期 + 持久化 |
| `BaseSession` | `memory/session.py` | Session 抽象（load/insert/compact） |
| `SessionNoteTaker` | `memory/session_note.py` | 后台结构化笔记提取 |
| `RunContextWrapper` | `agent/run_context.py` | 运行时上下文（阈值、配置） |

## 触发时机

```
AgentRunner.run()
    │
    ├── 每轮循环开始前
    │   └── context_manager.process(conversation)
    │       ├── 估算 token < 0.8 * 阈值 → 跳过
    │       ├── Step 1: 工具结果压缩
    │       ├── Step 2: 中间摘要
    │       └── Step 3: 截断兜底
    │
    ├── 每轮循环结束后
    │   ├── 增量持久化新消息到 SQLite
    │   └── SessionNoteTaker.try_extract()（异步）
    │
    └── run 结束后
        └── _maybe_compact_session()
            └── 如果历史 token 超阈值 → LLM 摘要压缩
```

## 文件索引

```
flagent/core/context/
├── __init__.py          # 统一导出
├── manager.py           # ContextManager（渐进式降级管线）
├── compressor.py        # MessageCompressor + MiddleSummaryCompressor
├── truncator.py         # ContextTruncator（截断 + tool 链修复）
└── token_counter.py     # TokenCounter（中英差异化估算）

flagent/core/memory/
├── session.py           # BaseSession 抽象
├── session_manager.py   # SessionManager（CRUD + 当前会话路由）
├── session_db.py        # SQLiteSessionStore（SQLite 实现）
├── session_note.py      # SessionNoteTaker（后台笔记）
├── summarizer.py        # LLM 摘要器（会话压缩用）
└── retriever.py         # 长期记忆检索 + LLM 相关性选择

flagent/core/agent/
├── runner.py            # AgentRunner（编排压缩时机）
└── run_context.py       # RunContextWrapper（阈值配置）
```
