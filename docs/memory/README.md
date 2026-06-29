# Memory 系统文档

本目录包含对五个参考项目 memory 机制的详细分析，以及 FlAgent 的学习路线图。

## 文件索引

| 文件 | 内容 |
|------|------|
| [hermes-agent.md](./hermes-agent.md) | Hermes Agent 三层记忆架构（MEMORY.md + Provider 插件 + 上下文压缩） |
| [agentscope.md](./agentscope.md) | AgentScope 分布式记忆（AgentState + 结构化摘要 + workspace offload） |
| [openai-agents-python.md](./openai-agents-python.md) | OpenAI Agents Session 协议 + RunState 序列化 + Sandbox Memory |
| [langgraph.md](./langgraph.md) | LangGraph Checkpoint（图状态快照）+ Store（跨线程 KV + 向量搜索） |
| [claude-code.md](./claude-code.md) | Claude Code 纯文件系统多层记忆（memdir + CLAUDE.md + Session Memory） |
| [learning-roadmap.md](./learning-roadmap.md) | FlAgent Memory 学习路线图（Phase 1-7） |

## 快速对比

| 维度 | Hermes | AgentScope | OpenAI Agents | LangGraph | Claude Code |
|------|--------|------------|---------------|-----------|-------------|
| 核心模型 | 三层（策展+Provider+压缩） | 分布式（State+context+offload） | Session 协议 + RunState | Checkpoint + Store | 纯文件系统 9 层 |
| 存储 | SQLite | Redis | SQLite/Redis/MongoDB | SQLite/PostgreSQL | Markdown 文件 |
| 长期记忆 | MEMORY.md + 插件 | 无独立模块 | Sandbox Memory | Store（KV+向量） | memdir + CLAUDE.md |
| 相关性选择 | 全量 | 全量 | 全量 | 向量搜索 | LLM 副查询 |
| 上下文压缩 | 工具裁剪→摘要→分裂 | token→结构化摘要→offload | responses.compact | Delta Channel | 9 段结构化 + Session Note |
| 自动提取 | Memory Nudge | 无 | 两阶段提取 | 无 | Session Memory（后台） |
| 指令文件 | 无 | 无 | 无 | 无 | CLAUDE.md 4 级 |
| 向量搜索 | 否 | 否 | 否 | 内置 |
