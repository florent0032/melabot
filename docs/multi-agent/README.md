# Multi-Agent 架构研究与 FlAgent 发展路线图

本目录包含对 FlAgent 同目录下 7 个工程项目的多 Agent 实现方式的深度分析，以及基于这些分析得出的 FlAgent 多 Agent 开发路线图。

## 目录索引

| 文档 | 项目 | 核心模式 | 参考价值 |
|------|------|----------|----------|
| [01-astrbot.md](./01-astrbot.md) | AstrBot | HandoffTool 委托 + 事件驱动 Pipeline | 多 Agent 委托模式、插件系统、消息平台集成 |
| [02-agentscope.md](./02-agentscope.md) | AgentScope | 统一 Agent 类 + 中间件洋葱模型 | 消息块协议、工具分组、权限引擎 |
| [03-hermes-agent.md](./03-hermes-agent.md) | Hermes-Agent | delegate_task 委托 + Kanban 任务板 | 子 Agent 隔离、迭代预算、工具自注册 |
| [04-claude-code.md](./04-claude-code.md) | Claude Code | AgentTool 子 Agent + Swarm 团队 | 流式工具执行、上下文分层压缩、缓存安全复用 |
| [05-openai-agents.md](./05-openai-agents.md) | OpenAI Agents SDK | Handoff + Agent-as-Tool | Guardrails 安全框架、生命周期 Hooks、追踪 |
| [06-langmem.md](./06-langmem.md) | LangMem | 三层记忆系统 + 后台反思 | 长期语义记忆、提示词优化、命名空间模板 |
| [07-langgraph.md](./07-langgraph.md) | LangGraph | 状态图编排 + Pregel 运行时 | 检查点持久化、条件路由、Map-Reduce |
| [08-flagent-roadmap.md](./08-flagent-roadmap.md) | FlAgent 路线图 | — | 6 个 Phase 的渐进式开发计划 |

## 横向对比：多 Agent 编排模式

| 项目 | 编排模式 | Agent 间通信 | 状态持久化 | 工具并发 |
|------|----------|-------------|-----------|---------|
| **AstrBot** | HandoffTool (Agent 即工具) | 返回结果给父 Agent | SQLite 对话管理 | ThreadPoolExecutor |
| **AgentScope** | 当前无内置编排 | Msg 对象传递 | AgentState (内存) | asyncio.gather |
| **Hermes-Agent** | delegate_task + Kanban | 结果摘要 + 进度回调 | SQLite + FTS5 | ThreadPoolExecutor(8) |
| **Claude Code** | AgentTool + Swarm | MessageQueueManager | 会话文件 | StreamingToolExecutor |
| **OpenAI SDK** | Handoff + Agent.as_tool | 过滤后的对话历史 | Session 协议 | 并发 guardrails |
| **LangMem** | 无编排 (记忆层) | N/A (纯记忆) | BaseStore | N/A |
| **LangGraph** | 状态图 (节点+边) | 共享状态通道 | Checkpointer | Pregel 并行执行 |

## 横向对比：关键特性

| 特性 | AstrBot | AgentScope | Hermes | Claude Code | OpenAI SDK | LangGraph |
|------|---------|------------|--------|-------------|------------|-----------|
| Handoff/委托 | ✅ | ❌ | ✅ | ✅ | ✅ | ✅ (Send) |
| 子 Agent 嵌套 | ❌ | ❌ | ✅ (depth 限制) | ✅ | ✅ | ✅ (子图) |
| 流式输出 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| 工具并发 | ✅ | ✅ | ✅ | ✅ | ❌ | ✅ |
| 检查点/恢复 | ❌ | ❌ | ❌ | ❌ | ✅ (RunState) | ✅ |
| 权限系统 | ❌ | ✅ | ✅ | ✅ | ✅ (Guardrails) | ❌ |
| 中间件/Hooks | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ |
| 多平台集成 | ✅ (16+) | ❌ | ✅ (7+) | ❌ | ❌ | ❌ |
| MCP 支持 | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ |
| 向量记忆 | ❌ | ❌ | ✅ | ❌ | ❌ | ✅ (BaseStore) |
