# FlAgent 多 Agent 协作方案

## 文档结构

| 文件 | 内容 |
|------|------|
| [01-overview.md](01-overview.md) | 总体架构设计与调研总结 |
| [02-phase1-agent-profile.md](02-phase1-agent-profile.md) | Phase 1：Agent Profile 持久化 |
| [03-phase2-agent-as-tool.md](03-phase2-agent-as-tool.md) | Phase 2：Agent-as-Tool（子 Agent 调用） |
| [04-phase3-handoff.md](04-phase3-handoff.md) | Phase 3：Handoff（控制权转移） |
| [05-phase4-hooks-eventbus.md](05-phase4-hooks-eventbus.md) | Phase 4：生命周期 Hooks + EventBus |
| [06-phase5-orchestration.md](06-phase5-orchestration.md) | Phase 5：多 Agent 编排模式 |
| [07-frontend-changes.md](07-frontend-changes.md) | 前端改动清单 |
| [08-code-modifications.md](08-code-modifications.md) | 全部代码修改清单（按文件） |

## 调研来源

| 项目 | 借鉴模式 |
|------|---------|
| openai-agents-python | Handoff 数据类、Runner 循环检测、Agent.as_tool()、input_filter |
| AstrBot | HandoffTool、SubAgentOrchestrator、EventBus、PipelineScheduler、后台 handoff |
| claude-code | Coordinator/Worker、Fork 子 Agent、WorkflowTool |
| langgraph | StateGraph、条件路由、Send fan-out |

## 最小可行路径

```
Phase 1 (Agent Profile)  →  Phase 2 (Agent-as-Tool)
```

完成这两个 Phase 后，FlAgent 即具备基本多 Agent 能力：用户可创建多个专业 Agent，主 Agent 通过工具调用委托子任务。
