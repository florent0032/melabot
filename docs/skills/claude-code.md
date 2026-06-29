# Claude Code Skills 策略分析

Claude Code 是所有参考项目中 Skill 系统最完整的实现，支持 5 种 Skill 来源、2 种执行模式、条件激活、热重载等高级特性。

## 1. Skill 定义格式

### SKILL.md 文件格式

Skill 以目录形式存储在 `.claude/skills/<skill-name>/SKILL.md`：

```yaml
---
name: my-skill
description: 一行描述（展示给用户和 Model）
allowed-tools: "Bash(gh:*)"           # 工具权限模式
argument-hint: "<arg1> <arg2>"        # 参数提示
when_to_use: 详细描述何时应该使用此 Skill  # Model 调用指引
model: haiku                          # 模型覆盖（haiku/opus/inherit）
user-invocable: true                  # 用户是否可以 /name 调用
context: fork                         # 执行模式：inline（默认）或 fork
agent: my-agent-type                  # fork 模式下的 Agent 类型
effort: high                          # 努力级别
paths: "src/**/*.py"                  # 条件激活的 glob 模式
shell: bash                           # !cmd 块使用的 shell
arguments:                            # 命名参数定义
  - name: target
    description: 目标路径
    required: true
---
# Skill 标题

这是 Skill 的正文内容，使用 Markdown 格式。

你可以使用 ${VARIABLE} 模板变量和 !`shell_command` 内联 shell 执行。
```

### TypeScript 类型定义

```typescript
// src/types/command.ts

type PromptCommand = {
  type: 'prompt'
  progressMessage: string           // 执行中显示的消息
  contentLength: number
  argNames?: string[]               // 参数名列表
  allowedTools?: string[]           // 允许的工具列表
  model?: string                    // 模型覆盖
  source: SettingSource | 'builtin' | 'mcp' | 'plugin' | 'bundled'
  hooks?: HooksSettings             // Hook 配置
  skillRoot?: string                // Skill 根目录
  context?: 'inline' | 'fork'       // 执行模式
  agent?: string                    // fork 模式的 Agent 类型
  effort?: EffortValue              // 努力级别
  paths?: string[]                  // 条件激活的 glob 模式
  getPromptForCommand(args, context): Promise<ContentBlockParam[]>
}

type CommandBase = {
  name: string
  description: string
  aliases?: string[]
  argumentHint?: string
  whenToUse?: string               // 详细的使用场景描述
  version?: string
  userInvocable: boolean           // 用户是否可以 /name 调用
  disableModelInvocation: boolean  // 是否禁止 Model 调用
  loadedFrom: 'skills' | 'plugin' | 'bundled' | 'mcp' | 'managed'
  isHidden: boolean
  isEnabled: boolean
}
```

## 2. 五种 Skill 来源

### A. 内置 Skill（Bundled）

编译到 CLI 中的 Skill，启动时注册：

```typescript
// src/skills/bundledSkills.ts

interface BundledSkillDefinition {
  name: string
  description: string
  whenToUse?: string
  isEnabled?: boolean | (() => boolean)
  isHidden?: boolean
  userInvocable?: boolean
  disableModelInvocation?: boolean
  aliases?: string[]
  allowedTools?: string[]
  model?: string
  getPrompt(): string
}

function registerBundledSkill(definition: BundledSkillDefinition): void {
  // 注册到全局命令注册表
}
```

内置 Skill 示例：`/debug`、`/verify`、`/skillify`、`/remember`、`/simplify`、`/batch`、`/stuck`、`/loop`

### B. 文件系统 Skill（File-based）

从 `.claude/skills/` 目录自动发现，支持多级目录：

```typescript
// src/skills/loadSkillsDir.ts

// 发现位置（按优先级）：
// 1. Managed policy: {managedFilePath}/.claude/skills/
// 2. User home: ~/.claude/skills/
// 3. Project dirs: .claude/skills/（向上遍历到 home）
// 4. Additional dirs: --add-dir 路径
// 5. Legacy commands/ 目录

function loadSkillsFromSkillsDir(dirPath: string): Promise<Command[]> {
  // 只支持目录格式：skill-name/SKILL.md
  // 扫描子目录，解析 YAML frontmatter
}
```

### C. 插件 Skill（Plugin）

从外部 git 仓库克隆到磁盘的插件：

```typescript
// src/utils/plugins/loadPluginCommands.ts

// 插件 manifest 定义 skillsPath/skillsPaths 目录
// 插件的 Skill 自动发现并注册
```

### D. 内置插件 Skill（Built-in Plugin）

```typescript
// src/plugins/builtinPlugins.ts

// 每个内置插件可提供 skills、hooks、MCP servers
// 用户通过 /plugin UI 启用/禁用
```

### E. MCP Skill

从 MCP 服务器的 `skill://` URI 资源发现：

```typescript
// src/skills/mcpSkills.ts

async function fetchMcpSkillsForClient(client: McpClient): Promise<Command[]> {
  // 1. 列出 MCP server 的 resources（skill:// URI）
  // 2. 读取每个 resource 的 markdown 内容
  // 3. 解析 YAML frontmatter
  // 4. 创建 Command，名称格式：mcp__<serverName>__<resourceName>
}
```

## 3. 两种执行模式

### Inline 模式（默认）

Skill 内容注入为 `isMeta: true` 的 user message，主 Agent 处理：

```typescript
// src/utils/processUserInput/processSlashCommand.tsx

async function getMessagesForPromptSlashCommand(command, args, context) {
  // 1. 调用 command.getPromptForCommand(args, context) 获取内容
  // 2. 注册 Skill hooks
  // 3. 记录 Skill 调用（用于 compaction preservation）
  // 4. 返回 isMeta: true 的 user messages
}
```

### Fork 模式（子 Agent）

启动独立子 Agent 执行，有独立的 token budget：

```typescript
// src/utils/processUserInput/processSlashCommand.tsx

async function executeForkedSlashCommand(command, args, context) {
  // 通过 runAgent() 启动子 Agent
  // 子 Agent 有独立的 token 预算
  // 执行完成后返回文本结果
  // 在 assistant 模式下可在后台运行
}
```

## 4. Skill 与 Tool 的关系

```
┌─────────────────────────────────────────────┐
│  用户输入 "/skill-name args"                  │
│  或 Model 调用 Skill 工具                     │
└──────────────────┬──────────────────────────┘
                   ▼
┌─────────────────────────────────────────────┐
│  Skill 展开为 prompt 内容                     │
│  （可能临时允许额外的 Tool）                    │
└──────────────────┬──────────────────────────┘
                   ▼
┌─────────────────────────────────────────────┐
│  Agent 根据 prompt 指令调用 Tool              │
│  （Bash, Read, Write, Edit, Grep 等）        │
└─────────────────────────────────────────────┘
```

**关键：** Skill 不是 Tool，而是通过 **Skill 工具** 桥接：

```typescript
// Skill 工具的输入 schema
{ skill: string, args?: string }

// Model 调用 Skill 工具时：
// 1. 查找 Skill
// 2. 检查权限
// 3. 展开内容（inline 或 fork）
// 4. 返回结果
```

## 5. 条件激活

Skill 可以声明 `paths` frontmatter，只在 Model 触及匹配文件时激活：

```typescript
// src/skills/loadSkillsDir.ts

// paths 使用 gitignore 风格的 glob 模式
// 当 Model 读取/编辑文件时，匹配的 Skill 被激活
// 通过 activateConditionalSkillsForPaths() 实现
```

## 6. 用户调用方式

```
# REPL 中输入
/skill-name arg1 arg2

# 自动补全
/  → 显示所有可用 Skill 列表
/s → 过滤以 s 开头的 Skill
```

## 关键文件索引

| 文件 | 用途 |
|------|------|
| `src/types/command.ts` | Command、PromptCommand 类型定义 |
| `src/commands.ts` | 中央命令注册表 |
| `src/skills/bundledSkills.ts` | 内置 Skill 注册 |
| `src/skills/loadSkillsDir.ts` | 文件系统 Skill 发现 |
| `src/skills/mcpSkills.ts` | MCP Skill 发现 |
| `src/utils/frontmatterParser.ts` | YAML frontmatter 解析 |
| `src/utils/processUserInput/processSlashCommand.tsx` | Slash command 执行 |
| `packages/builtin-tools/src/tools/SkillTool/SkillTool.ts` | Skill 工具（Model 接口） |
| `packages/builtin-tools/src/tools/DiscoverSkillsTool/DiscoverSkillsTool.ts` | TF-IDF Skill 搜索 |
