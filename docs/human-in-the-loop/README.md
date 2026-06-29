# Human-in-the-Loop (HITL) 机制研究

本目录包含对各项目 Human-in-the-Loop 实现的深度分析。HITL 是指 Agent 在执行过程中暂停，等待人类用户做出决策（批准/拒绝/编辑/提供输入）后继续执行的机制。

## 目录索引

| 文档 | 项目 | HITL 实现程度 | 核心模式 |
|------|------|--------------|---------|
| [01-flagent.md](./01-flagent.md) | FlAgent | ❌ 无实现 | AgentHook 已定义但未调用 |
| [02-astrbot.md](./02-astrbot.md) | AstrBot | ❌ 无实现 | 静态角色权限 + 用户中断 |
| [03-agentscope.md](./03-agentscope.md) | AgentScope | ✅ 完整实现 | 权限引擎 + 工具调用状态机 + 确认事件 |
| [04-hermes-agent.md](./04-hermes-agent.md) | Hermes-Agent | ✅ 完整实现 | 危险命令审批 + clarify 工具 + 分层防御 |
| [05-claude-code.md](./05-claude-code.md) | Claude Code | ✅ 完整实现 | 权限管线 + 分类器 + 交互对话框 + Plan 模式 |
| [06-openai-agents.md](./06-openai-agents.md) | OpenAI SDK | ✅ 完整实现 | needs_approval + RunState 暂停/恢复 |
| [07-langgraph.md](./07-langgraph.md) | LangGraph | ✅ 完整实现 | interrupt() + Command(resume=) |

## HITL 模式分类

### 1. 工具执行审批（Tool Approval）

在工具执行前暂停，请求用户批准/拒绝。

```
LLM 决定调用工具 → 检查是否需要审批 → 暂停 → 用户决策 → 批准/拒绝 → 执行/跳过
```

**实现项目**：OpenAI SDK (`needs_approval`)、Claude Code (权限管线)、AgentScope (PermissionEngine)、Hermes (approval.py)

### 2. 危险命令拦截（Dangerous Command Gating）

检测危险命令并要求确认。

```
工具调用 → 模式匹配检测危险命令 → 暂停 → 用户确认 → 执行/拒绝
```

**实现项目**：Hermes (HARDLINE_PATTERNS + DANGEROUS_PATTERNS)、Claude Code (DANGEROUS_BASH_PATTERNS)

### 3. 用户输入收集（User Input Collection）

Agent 主动向用户提问以获取信息或澄清。

```
Agent 决定需要用户输入 → 调用 clarify 工具 → 暂停 → 用户回答 → 继续
```

**实现项目**：Hermes (clarify 工具)、Claude Code (AskUserQuestion 工具)

### 4. 执行中断/恢复（Interrupt/Resume）

暂停整个 Agent 执行，序列化状态，稍后恢复。

```
Agent 执行中 → interrupt() → 状态序列化 → 用户决策 → Command(resume=) → 恢复执行
```

**实现项目**：LangGraph (interrupt/Command)、OpenAI SDK (RunState)

### 5. 权限模式（Permission Modes）

预定义的权限级别，控制 Agent 的自主程度。

```
DEFAULT    — 默认，询问用户
EXPLORE    — 只读模式
ACCEPT_EDITS — 接受编辑
BYPASS     — 绕过所有权限
DONT_ASK   — 不询问（自动拒绝）
AUTO       — 使用分类器自动决策
PLAN       — 计划模式（只读分析）
```

**实现项目**：AgentScope (5 级)、Claude Code (7 级)

## 横向对比

| 特性 | FlAgent | AstrBot | AgentScope | Hermes | Claude Code | OpenAI SDK | LangGraph |
|------|---------|---------|------------|--------|-------------|------------|-----------|
| 工具审批 | ❌ | ❌ | ✅ | ✅ | ✅ | ✅ | ✅ |
| 危险命令拦截 | ❌ | ❌ | ❌ | ✅ | ✅ | ❌ | ❌ |
| 用户输入收集 | ❌ | ❌ | ❌ | ✅ | ✅ | ❌ | ❌ |
| 执行中断/恢复 | ❌ | ❌ | ✅ | ❌ | ❌ | ✅ | ✅ |
| 权限模式 | ❌ | ❌ | ✅ 5级 | ❌ | ✅ 7级 | ❌ | ❌ |
| 分类器自动决策 | ❌ | ❌ | ❌ | ✅ (LLM) | ✅ (2阶段) | ❌ | ❌ |
| 规则系统 | ❌ | ❌ | ✅ | ❌ | ✅ | ❌ | ❌ |
| 子 Agent 审批 | ❌ | ❌ | ❌ | ✅ | ✅ | ✅ | ✅ |

## FlAgent 现状

FlAgent 当前**零 HITL 实现**：
- `AgentHook` 已定义（4 个钩子）但从未被调用
- `RunEvent` 系统无 HITL 事件类型
- `ToolExecutor` 无审批门控
- SSE 协议为单向，无双向用户输入通道
- 路线图 Phase 6.2/6.4 提议了 `PermissionEngine` 和检查点/恢复
