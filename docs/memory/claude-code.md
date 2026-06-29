# Claude Code Memory 架构

> 源码路径：`/home/florent/projects/agent/claude-code/`

Claude Code 采用**纯文件系统**的多层记忆架构，无数据库、无向量库。核心理念：**只存储无法从当前项目状态推导的信息**。

---

## 1. 整体架构（9 层，从持久到临时）

```
┌─────────────────────────────────────────────────────────┐
│  Layer 1: CLAUDE.md 指令文件（Managed/User/Project/Local）│
│  Layer 2: Auto-Memory（memdir，文件系统 + MEMORY.md 索引） │
│  Layer 3: Team Memory（团队共享记忆）                      │
│  Layer 4: Agent Memory（per-agent-type 持久记忆）          │
│  Layer 5: Local Memory（KV 存储）                         │
│  Layer 6: Session Memory（当前会话结构化笔记）              │
│  Layer 7: Conversation Compaction（上下文压缩）            │
│  Layer 8: Context Collapse（粒度化上下文管理，stub）        │
│  Layer 9: Prompt History（用户输入历史）                   │
└─────────────────────────────────────────────────────────┘
```

---

## 2. Auto-Memory（memdir）— 核心记忆层

### 存储结构

纯文件系统，每个记忆是一个带 YAML frontmatter 的 Markdown 文件：

```
~/.claude/projects/<sanitized-git-root>/memory/
  MEMORY.md                    ← 入口索引（仅链接，不含内容）
  user_role.md                 ← 单条记忆文件
  feedback_testing.md
  logs/YYYY/MM/YYYY-MM-DD.md   ← KAIROS 日志
  team/                        ← 团队记忆子目录
    MEMORY.md
    ...
```

### MEMORY.md 入口索引

**双上限**：200 行 AND 25KB。`truncateEntrypointContent()` 同时强制两个限制。

每个条目是**单行指针**：`- [Title](file.md) -- one-line hook`

索引本身**不含记忆内容**，纯链接列表。

### 四类型分类法

关键约束：**只存储无法从当前项目状态推导的信息**。代码模式、架构、文件路径、git 历史**明确排除**。

| Type | 内容 | 示例 |
|------|------|------|
| `user` | 用户角色、目标、偏好、知识 | "我是数据科学家"、"10 年 Go 经验" |
| `feedback` | 用户对 AI 行为的指导（来自失败和成功） | "不要 mock 数据库"、"单 PR 更好" |
| `project` | 不可推导的项目上下文 | "周四开始 merge freeze"、"Auth 重写是合规驱动" |
| `reference` | 外部系统指针 | "Pipeline bug 在 Linear INGEST 项目" |

### 记忆文件格式

```markdown
---
name: {{memory name}}
description: {{one-line description — 用于相关性匹配}}
type: {{user, feedback, project, reference}}
metadata:
  type: user | feedback | project | reference
---

{{memory content}}
```

`description` 字段**至关重要**——它是召回系统的搜索关键词，不是给人看的摘要。

### 路径解析优先级

1. `CLAUDE_COWORK_MEMORY_PATH_OVERRIDE` 环境变量
2. `autoMemoryDirectory` in settings.json（仅可信来源——projectSettings 被排除，防止恶意仓库重定向到 `~/.ssh`）
3. 默认：`~/.claude/projects/<sanitized-git-root>/memory/`

同一 git 仓库的所有 worktree 共享一个 memory 目录（通过 `findCanonicalGitRoot()` 解析）。

### 启用/禁用链

1. `CLAUDE_CODE_DISABLE_AUTO_MEMORY` 环境变量
2. `CLAUDE_CODE_SIMPLE`（--bare 模式）禁用
3. CCR 无持久存储时禁用
4. `autoMemoryEnabled` in settings.json
5. 默认：启用

---

## 3. 记忆召回：Sonnet 相关性选择

文件：`src/memdir/findRelevantMemories.ts`

**不是所有记忆都与每次对话相关**。系统用**轻量 Sonnet 副查询**选择最相关的（最多 5 条）：

### 流程

```
1. scanMemoryFiles()
   │  扫描 memory 目录所有 .md 文件（排除 MEMORY.md）
   │  读取 frontmatter（前 30 行）
   │  返回 MemoryHeader[]，按最新排序，上限 200 文件
   │
   ▼
2. selectRelevantMemories()
   │  将记忆清单发送给 Sonnet（sideQuery）
   │  结构化 JSON 输出：{ selected_memories: string[] }
   │
   ▼
3. Recent-tool 去噪
   │  当模型正在使用工具时，跳过该工具的使用参考文档
   │  但仍然选择警告/注意事项
   │
   ▼
4. Already-surfaced 去重
   │  alreadySurfaced 集合过滤先前 turn 已展示的文件
   │  5 个槽位预算用于新鲜候选
```

### 陈旧处理

超过 1 天的记忆附加新鲜度警告：

> "This memory is N days old. Memories are point-in-time observations, not live state -- claims about code behavior or file:line citations may be outdated."

---

## 4. CLAUDE.md 指令文件

文件：`src/utils/claudemd.ts`

与 auto-memory **独立的**记忆层。用户管理的指令文件，从 CWD 向上遍历到文件系统根：

### 加载顺序（低到高优先级）

| 层级 | 路径 | 说明 |
|------|------|------|
| Managed | `/etc/claude-code/CLAUDE.md` | 全局指令（所有用户） |
| User | `~/.claude/CLAUDE.md` | 私有全局指令 |
| Project | `CLAUDE.md`, `.claude/CLAUDE.md`, `.claude/rules/*.md` | 从根到 CWD 每个目录都检查 |
| Local | `CLAUDE.local.md` | 私有项目指令（不入 VCS） |

### 关键特性

- **`@include` 指令**：`@path`, `@./relative`, `@~/home`, `@/absolute`。最大深度 5。仅允许文本扩展名
- **HTML 注释剥离**：`<!-- ... -->` 在注入前被移除
- **条件规则**：`.claude/rules/*.md` 的 `paths:` frontmatter 支持 glob 模式，仅对特定文件生效
- **外部 include 警告**：CWD 外的文件需要用户明确批准
- **记忆化**：`getMemoryFiles()` 被缓存，`/clear`、`/compact` 或设置变更时清除

### 注入方式

`getClaudeMds()` 将所有记忆文件格式化为单一字符串，前缀：

> "Codebase and user instructions are shown below. Be sure to adhere to these instructions. IMPORTANT: These instructions OVERRIDE any default behavior and you MUST follow them exactly as written."

---

## 5. 记忆注入到 Prompt

### 注入点 1：System Prompt

通过 `systemPromptSection('memory', () => loadMemoryPrompt())`：
- 记忆行为指令（如何保存、何时访问、类型分类、陈旧警告）作为 **system prompt section** 注入
- **记忆化**：每个 session 计算一次，缓存到 `/clear` 或 `/compact`

### 注入点 2：User Context

通过 `getUserContext()`：
- CLAUDE.md 内容作为 **user context message**（非 system prompt）注入
- 启用 prompt cache 前缀共享

### 注入点 3：Relevant Memory Attachments

通过 `findRelevantMemories`：
- 选中的记忆文件作为**对话附件**注入
- 陈旧记忆附带新鲜度说明

---

## 6. Session Memory（会话内笔记）

文件：`src/services/SessionMemory/`

自动维护一个 Markdown 文件，记录当前对话的结构化笔记。作为 **post-sampling hook**（后台 forked subagent）运行，不中断主流。

### 模板结构

```markdown
# Session Title
# Current State
# Task specification
# Files and Functions
# Workflow
# Errors & Corrections
# Codebase and System Documentation
# Learnings
# Key results
# Worklog
```

### 触发条件

| 条件 | 阈值 |
|------|------|
| 初始化 | `minimumMessageTokensToInit` = 10,000 tokens |
| 后续更新 | `minimumTokensBetweenUpdate` = 5,000 tokens 增长 **AND** `toolCallsBetweenUpdates` = 3 次工具调用 |
| 自然断点 | token 阈值满足 **AND** 最后 assistant turn 无工具调用 |

### 提取过程

Forked subagent 以 `canUseTool` 限制为仅 Edit session memory 文件。接收当前内存内容和更新 prompt，原地编辑文件。

### 自定义模板

用户可覆盖：
- `~/.claude/session-memory/config/template.md`
- `~/.claude/session-memory/config/prompt.md`

---

## 7. Context Compaction（上下文压缩）

文件：`src/services/compact/`

### 自动压缩阈值

```
有效上下文窗口 = 模型上下文窗口 - 预留输出 tokens（max 20K）
自动压缩阈值 = 有效窗口 - 缓冲 tokens（13K-50K，取决于窗口大小）
熔断器：连续 3 次失败后停止
```

### 压缩 Prompt（9 段结构化摘要）

1. Primary Request
2. Key Technical Concepts
3. Files and Code
4. Errors and Fixes
5. Problem Solving
6. All User Messages
7. Pending Tasks
8. Current Work
9. Optional Next Step

`<analysis>` 块是草稿便签，摘要进入 context 前被剥离。

### 压缩后恢复

| 恢复项 | 说明 |
|--------|------|
| 最近读取的文件 | 最多 5 个重新注入为附件 |
| 当前 plan 文件 | 保留 |
| 已调用 skill 内容 | 保留（预算 25K tokens） |
| Session start hooks | 重新触发（恢复 CLAUDE.md 等） |
| 异步 agent 任务状态 | 重新通告 |

### Session Memory Compaction

当 `tengu_session_memory` + `tengu_sm_compact` 特性标志开启时：
- 优先使用现有 Session Memory 文件作为摘要（而非调用压缩 API）
- 更快、更便宜、保留更多信息
- 保留最近消息（可配置：min 10K tokens, min 5 text messages, max 40K tokens）

### 部分压缩

用户可选择消息边界，压缩 "from"（摘要后续消息，保留前面）或 "up_to"（摘要前面消息，保留后续）。

---

## 8. Agent Memory

文件：`packages/builtin-tools/src/tools/AgentTool/agentMemory.ts`

子 agent 可拥有独立的持久记忆目录，三个作用域：

| 作用域 | 路径 | 说明 |
|--------|------|------|
| user | `~/.claude/agent-memory/<agentType>/` | 跨所有项目 |
| project | `<cwd>/.claude/agent-memory/<agentType>/` | 通过 VCS 共享 |
| local | `<cwd>/.claude/agent-memory-local/<agentType>/` | 不入 VCS |

使用与 auto-memory 相同的 `buildMemoryPrompt()` 基础设施。

Snapshots 允许从项目级模板初始化 agent 记忆：`.claude/agent-memory-snapshots/<agentType>/`

---

## 9. Local Memory（KV 存储）

文件：`src/services/SessionMemory/multiStore.ts`

独立的 KV 存储：`~/.claude/local-memory/<store>/<key>.md`

每个 store 是目录，每个条目是 Markdown 文件。

`LocalMemoryRecallTool` 提供 `list_stores` / `list_entries` / `fetch` 操作：

| 安全措施 | 说明 |
|----------|------|
| 每 turn fetch 预算 | 100KB 总量 |
| 每次 fetch 上限 | 50KB（完整）/ 2KB（预览） |
| 有界读取 | 防止外部写入大文件导致 OOM |
| XML 转义 | 包装不可信内容防止 prompt 注入 |
| 用户审批 | 完整内容 fetch 需要审批（不可绕过） |

---

## 10. Team Memory

文件：`src/memdir/teamMemPaths.ts`

Auto-memory 的子目录：`<autoMemPath>/team/`

与 auto-memory 同时启用时，系统构建**组合 prompt**（私有 + 团队），按类型提供作用域指导。

### 安全措施

- 符号链接解析：`realpathDeepestExisting()`
- 空字节拒绝
- URL 编码遍历检测
- Unicode 规范化攻击防护
- 包含性验证（对真实 team 目录）

---

## 11. "Remember" Skill

文件：`src/skills/bundled/remember.ts`

内置 skill（ant-only），审查用户的**整个记忆景观**并提议提升：

1. 读取所有记忆层（CLAUDE.md, CLAUDE.local.md, auto-memory, team memory）
2. 按目的地分类每条条目
3. 识别重复/过时/冲突
4. 呈现结构化报告供用户审批
5. **不做任何未经明确批准的更改**

---

## 12. 搜索过往上下文

Memory prompt 包含 "Searching past context" 部分：
1. 在 memory 目录中搜索 topic 文件（用 Grep）
2. 搜索 session transcript 日志（`.jsonl` 文件）作为最后手段

使模型能从过往对话中找到信息，即使未被相关性选择器选中。

---

## 13. 关键设计特点

| 特点 | 说明 |
|------|------|
| **纯文件系统** | 无数据库、无向量库，Markdown + YAML frontmatter |
| **只存不可推导信息** | 代码模式/架构/文件路径/git 历史明确排除 |
| **索引 ≠ 内容** | MEMORY.md 是链接列表，不含记忆正文 |
| **LLM 侧相关性选择** | Sonnet 副查询选择最相关的 5 条记忆 |
| **陈旧性感知** | >1 天的记忆附加新鲜度警告 |
| **多层指令** | Managed → User → Project → Local 四级 CLAUDE.md |
| **后台提取** | Session Memory 作为 post-sampling hook，不阻塞主流 |
| **结构化压缩** | 9 段摘要 + `<analysis>` 草稿剥离 |
| **压缩后恢复** | 重新注入文件、plan、skill、hooks |
| **安全优先** | 路径遍历防护、prompt 注入防护、用户审批 |

---

## 14. 与 FlAgent 的对比

| 维度 | Claude Code | FlAgent 现状 |
|------|-------------|-------------|
| 存储 | 纯文件系统（Markdown） | SQLite |
| 索引 | MEMORY.md 链接列表 | memories 表 + LIKE |
| 相关性选择 | Sonnet 副查询 | 无（全部加载或不加载） |
| 记忆类型 | 4 类（user/feedback/project/reference） | 4 类（fact/preference/profile/episodic） |
| 指令文件 | CLAUDE.md 4 级 | 无 |
| 会话笔记 | Session Memory（后台 subagent） | 无 |
| 压缩 | 9 段结构化 + Session Memory 优先 | 5 段结构化 + 截断 |
| 陈旧处理 | >1 天警告 | 无 |
| Agent 记忆 | 3 作用域（user/project/local） | 无 |
| KV 存储 | Local Memory | MemoryService CRUD |
| 安全 | 路径遍历 + prompt 注入防护 | 基本 |
