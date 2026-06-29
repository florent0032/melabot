# Skills 策略研究

本目录包含对各参考项目 Skill/Tool 系统的深度分析，以及 FlAgent 当前的实现现状。

## 核心概念

在 Agent 系统中，**Skill** 和 **Tool** 是两个相关但不同的概念：

- **Tool**：可被 LLM 直接调用的函数（如执行 shell、读写文件）。通过 function calling 协议与 LLM 交互。
- **Skill**：一组指令/流程/知识，不是直接可调用的函数，而是注入到 prompt 中引导 Agent 使用 Tool 完成复杂任务。

```
用户输入 "/skill-name args"
       ↓
Skill 被展开为 prompt 内容
       ↓
Agent 根据 prompt 指令，调用 Tool 完成任务
```

## 目录结构

```
docs/skills/
├── README.md                    ← 本文件：Skills 策略总览
├── claude-code.md               ← Claude Code：最完整的 Skill 系统
├── hermes-agent.md              ← Hermes Agent：Tool + Skill + Plugin 三层
├── agentscope.md                ← AgentScope：Tool + Skill + Toolkit 分组
├── openai-agents-python.md      ← OpenAI Agents SDK：@function_tool 装饰器
└── flagent.md                   ← FlAgent：当前实现现状
```

## 各项目 Skills 策略概览

| 维度 | Claude Code | Hermes Agent | AgentScope | OpenAI Agents SDK | FlAgent |
|------|------------|--------------|------------|-------------------|---------|
| Skill 定义格式 | SKILL.md (YAML frontmatter) | SKILL.md (YAML frontmatter) | SKILL.md (YAML frontmatter) | 无独立 Skill 概念 | SkillDTO (JSON) |
| Tool 定义格式 | TypeScript 类 | Python 模块级自注册 | ToolBase 抽象类 | @function_tool 装饰器 | Tool ABC 抽象类 |
| Tool 注册 | 多源注册表 | 单例 Registry + AST 发现 | Toolkit 分组管理 | Agent.tools 列表 | 单例 Registry + AST 发现 |
| Skill 来源 | 5 种：内置/文件/插件/内置插件/MCP | 4 层：内置/插件/MCP/Hub | 2 种：本地/加载器 | N/A | 1 种：JSON 持久化 |
| Skill 执行模式 | inline / fork (子 Agent) | 注入为 user message | SkillViewer 读取后执行 | N/A | 未实现 |
| 用户调用方式 | `/skill-name args` | `/skill-name` | N/A (Agent 自主) | N/A | REST API CRUD |
| Model 调用方式 | Skill 工具 | skill_view 工具 | SkillViewer 工具 | N/A | 未集成 |
| 条件激活 | paths glob 匹配 | 平台过滤 | N/A | N/A | 未实现 |
| MCP 集成 | 作为 Skill 来源 | 双向（Client + Server） | MCPTool 适配器 | 三种传输方式 | Stdio + HTTP |

## 横向对比：Skill 定义格式

### Claude Code SKILL.md

```yaml
---
name: my-skill
description: 一行描述
allowed-tools: "Bash(gh:*)"    # 工具权限
when_to_use: 详细使用场景        # Model 调用指引
model: haiku                    # 模型覆盖
context: fork                   # 执行模式
paths: "src/**/*.py"            # 条件激活
---
# Skill 正文（Markdown 指令）
```

### Hermes Agent SKILL.md

```yaml
---
name: skill-name
description: Brief description
version: 1.0.0
platforms: [macos, linux, windows]
prerequisites:
  env_vars: [API_KEY]
  commands: [curl, jq]
metadata:
  hermes:
    tags: [fine-tuning, llm]
---
# Skill 正文
```

### AgentScope SKILL.md

```yaml
---
name: skill-name
description: Brief description
---
# Skill 正文（Markdown 指令）
```

### FlAgent SkillDTO

```json
{
  "id": "deep-research",
  "name": "深度研究",
  "description": "深度研究技能",
  "enabled": true,
  "source": "builtin",
  "trigger": "用户需要深度研究时",
  "instructions": "详细指令...",
  "tools": ["kb_search"],
  "status": "planned"
}
```

## 横向对比：Tool 扩展方式

| 项目 | 方式 1 | 方式 2 | 方式 3 |
|------|--------|--------|--------|
| Claude Code | TypeScript 类继承 | N/A | MCP 工具 |
| Hermes Agent | 模块级自注册 | Plugin register() | MCP 工具 |
| AgentScope | ToolBase 继承 | FunctionTool 适配器 | MCPTool 适配器 |
| OpenAI Agents | @function_tool 装饰器 | Agent.as_tool() | MCP Server |
| FlAgent | Tool ABC 继承 | LocalFunctionTool | MCPTool 继承 |

## 横向对比：MCP 集成

| 项目 | 作为 Client | 作为 Server | 传输方式 |
|------|------------|------------|---------|
| Claude Code | 是（Skill 来源） | 否 | stdio/SSE/HTTP |
| Hermes Agent | 是（Tool 注册） | 是（暴露会话为工具） | stdio/HTTP/SSE |
| AgentScope | 是（MCPTool 适配） | 否 | stdio/HTTP |
| OpenAI Agents | 是（FunctionTool 转换） | 否 | stdio/SSE/HTTP |
| FlAgent | 是（MCPTool 继承） | 否 | stdio/HTTP/SSE |

## 对 FlAgent 的启示

1. **Skill 定义格式**：参考 Claude Code 的 SKILL.md 格式，支持 YAML frontmatter + Markdown 正文
2. **Skill 执行模式**：参考 Claude Code 的 inline/fork 双模式
3. **Tool 自注册**：FlAgent 已有 AST 发现机制，与 Hermes Agent 类似
4. **Skill 来源**：当前只有 JSON 持久化，可扩展为文件系统 + MCP + 插件
5. **用户调用**：当前只有 REST API，可增加 slash command（`/skill-name`）
