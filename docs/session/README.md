# Session 机制研究与对比分析

本目录包含对 FlAgent 同目录下 7 个工程项目的 Session/会话管理机制的深度分析。

## 目录索引

| 文档 | 项目 | 存储后端 | 核心特性 |
|------|------|----------|----------|
| [01-flagent.md](./01-flagent.md) | FlAgent | SQLite | 两级架构、软删除、会话摘要 |
| [02-astrbot.md](./02-astrbot.md) | AstrBot | SQLite + SharedPreferences | 统一消息源标识、会话-对话分离、检查点 |
| [03-agentscope.md](./03-agentscope.md) | AgentScope | Redis | AgentState 完整状态快照、会话锁序列化 |
| [04-hermes-agent.md](./04-hermes-agent.md) | Hermes-Agent | SQLite WAL | FTS5 全文搜索、压缩链式会话分割 |
| [05-claude-code.md](./05-claude-code.md) | Claude Code | JSONL 文件 | 五层压缩、父链恢复、子代理 sidechain |
| [06-openai-agents.md](./06-openai-agents.md) | OpenAI SDK | 多后端协议 | Session 协议、RunState 暂停/恢复 |
| [07-langgraph.md](./07-langgraph.md) | LangGraph | Checkpoint 多后端 | Pregel 检查点、Channel 快照、时间旅行 |

## 横向对比：存储架构

| 项目 | 存储后端 | 消息格式 | 会话标识 | 多用户隔离 |
|------|----------|----------|----------|-----------|
| **FlAgent** | SQLite (单文件) | JSON (Pydantic 序列化) | uuid4 hex | user_key 字段 |
| **AstrBot** | SQLite + 内存缓存 | JSON (OpenAI 格式) | unified_msg_origin | platform:msg_type:session_id |
| **AgentScope** | Redis | JSON (Msg Pydantic) | uuid hex | user_id + agent_id |
| **Hermes-Agent** | SQLite WAL | 原始文本 + JSON | 时间戳+uuid6 | source 字段 |
| **Claude Code** | JSONL 文件 | JSONL (parentUuid 链) | uuid4 | cwd 隔离 |
| **OpenAI SDK** | 协议接口 | JSON (Session items) | session_id 字符串 | 实现决定 |
| **LangGraph** | Checkpoint 接口 | Channel 快照 | thread_id (config) | namespace 隔离 |

## 横向对比：上下文压缩

| 项目 | 压缩策略 | 触发条件 | 摘要格式 | 保留策略 |
|------|----------|----------|----------|----------|
| **FlAgent** | 工具结果压缩→中间摘要→截断 | 80% context_threshold | 五段结构化摘要 | head+tail |
| **AstrBot** | 按轮次截断 + LLM 摘要 | 82% token 使用率 | user/assistant 消息对 | 最近 N 轮 |
| **AgentScope** | 结构化摘要 + 工具结果卸载 | 80% context_size | SummarySchema 五字段 | reserve_ratio |
| **Hermes-Agent** | 工具裁剪 + LLM 摘要 + 会话分割 | 50% context_length | 结构化模板 | head + token budget tail |
| **Claude Code** | 五层：snip→micro→collapse→auto→reactive | 多级阈值 | compact_boundary 消息 | 自动恢复文件 |
| **OpenAI SDK** | run_compaction() (可选) | 服务端决定 | 服务端格式 | 取决于 Session 实现 |
| **LangGraph** | Channel checkpoint | 图步边界 | Channel 快照 | 完整状态 |

## 横向对比：搜索能力

| 项目 | 全文搜索 | 语义搜索 | 跨会话搜索 | 工具化搜索 |
|------|----------|----------|-----------|-----------|
| **FlAgent** | ❌ (仅 LIKE) | ❌ | ❌ | ❌ |
| **AstrBot** | ILIKE | ❌ | ✅ (get_filtered_conversations) | ❌ |
| **AgentScope** | ❌ | ❌ | ❌ | ❌ |
| **Hermes-Agent** | ✅ FTS5 + trigram | ❌ | ✅ (search_messages) | ✅ session_search 工具 |
| **Claude Code** | ❌ | ❌ | ❌ | ❌ |
| **OpenAI SDK** | 取决于实现 | 取决于实现 | 取决于实现 | ❌ |
| **LangGraph** | ❌ | ✅ (BaseStore) | ✅ (跨 thread) | ❌ |

## 横向对比：恢复与持久化

| 项目 | 崩溃恢复 | 暂停/恢复 | 会话历史链 | 软删除 |
|------|----------|----------|-----------|--------|
| **FlAgent** | ✅ 增量持久化 | ❌ | ❌ | ✅ active 字段 |
| **AstrBot** | ✅ 每轮持久化 | ❌ | ❌ (检查点是标记) | ❌ |
| **AgentScope** | ✅ reply 后持久化 | ✅ (确认/外部执行) | ❌ | ❌ |
| **Hermes-Agent** | ✅ flush cursor | ❌ | ✅ parent_session_id 链 | ✅ active 字段 |
| **Claude Code** | ✅ JSONL 追加 | ✅ (resume) | ✅ parentUuid 链 | ✅ snip |
| **OpenAI SDK** | ✅ Session 持久化 | ✅ RunState | ❌ | ❌ |
| **LangGraph** | ✅ Checkpoint | ✅ interrupt/Command | ✅ parent 链 | ❌ |
