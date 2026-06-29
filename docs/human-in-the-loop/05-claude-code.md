# Claude Code HITL 实现分析

## 架构概览

Claude Code 实现了**最复杂的 HITL 系统**：七种权限模式、权限管线、2 阶段分类器、交互对话框、Hook 系统、Plan 模式。

## 七种权限模式

```typescript
// src/types/permissions.ts
type PermissionMode =
    | 'default'            // 默认，询问用户
    | 'acceptEdits'        // 接受编辑
    | 'bypassPermissions'  // 绕过所有权限
    | 'dontAsk'            // 不询问
    | 'plan'               // 计划模式（只读）
    | 'auto'               // 使用分类器自动决策
    | 'bubble'             // 内部模式
```

## 权限管线

```typescript
// src/utils/permissions/permissions.ts (line 1179)
function hasPermissionsToUseToolInner(tool, input, context):
    // Step 1a: 检查拒绝规则 → DENY
    // Step 1b: 检查"始终询问"规则 → ASK
    // Step 1c: tool.checkPermissions() → 工具特定检查
    // Step 1d: 工具实现拒绝 → DENY
    // Step 1e: 工具需要用户交互 → 阻止 BYPASS
    // Step 1f: 内容特定规则（如 Bash(npm publish:*)）
    // Step 1g: 安全检查（.git/, .claude/, shell 配置）— bypass-immune
    // Step 2a: 模式允许（bypassPermissions）
    // Step 2b: 工具级始终允许规则
    // Step 3: passthrough → ask
```

## 工具执行审批管线

```typescript
// src/services/tools/toolExecution.ts (line 641)
async function checkPermissionsAndCallTool(tool, input, context):
    // 1. Zod Schema 验证
    // 2. tool.validateInput()
    // 3. 推测性启动 bash 分类器检查（并行）
    // 4. 运行 PreToolUse hooks
    // 5. 解析 hook 权限决策
    // 6. 如果不允许 → 记录拒绝，执行 PermissionDenied hooks，返回错误
    // 7. 如果允许 → tool.call()
    // 8. 运行 PostToolUse hooks
    // 9. 失败时运行 PostToolUseFailure hooks
```

## 交互式权限对话框

```typescript
// src/hooks/useCanUseTool.tsx
function useCanUseTool():
    // behavior === 'allow' → 立即允许
    // behavior === 'deny' → 记录拒绝，显示通知
    // behavior === 'ask' →
    //   1. Coordinator workers: 等待自动检查
    //   2. Swarm workers: 尝试分类器，转发给 leader
    //   3. 推测性分类器宽限期（2 秒）
    //   4. 交互对话框

// src/hooks/toolPermission/handlers/interactiveHandler.ts (line 138)
function handleInteractivePermission():
    # 推送 ToolUseConfirm 到队列
    # 回调：onAbort, onAllow, onReject, recheckPermission
    # 后台运行 PermissionRequest hooks 和 bash 分类器
```

### 工具特定对话框

```typescript
// src/components/permissions/PermissionRequest.tsx (line 77)
function permissionComponentForTool(tool):
    BashTool → BashPermissionRequest      # 显示命令、分类器动画
    FileEditTool → FileEditPermissionRequest
    FileWriteTool → FileWritePermissionRequest
    GlobTool/GrepTool/FileReadTool → FilesystemPermissionRequest
    Default → FallbackPermissionRequest    # "Yes" / "Yes, don't ask" / "No"
```

## Auto 模式分类器

### 2 阶段 XML 分类器

```typescript
// src/utils/permissions/yoloClassifier.ts
function classifyYoloAction():
    # Stage 1 (fast): xml_s1_h2 — "Err on the side of blocking"
    # Stage 2 (thinking): xml_s2_t2 — 推理阶段

    # 构建转录：用户文本 + 助手 tool_use（排除助手文本防止 prompt injection）
    # 系统提示词：权限模板 + 用户 allow/deny 规则

    # 响应：{ thinking: string, shouldBlock: boolean, reason: string }
```

### 分类器规则

```
BLOCK ALWAYS:
  - 来自外部的代码
  - 不可逆的本地破坏
  - 未授权的持久化
  - 削弱安全性
  - 权限提升
  - 网络服务

BLOCK unless clear user intent:
  - CWD 外的文件写入
  - 包管理
  - git push
  - 大规模变更

ALLOW:
  - 读取文件、搜索
  - 只读命令
  - CWD 内的文件操作
  - 测试/linter/构建
  - git 本地操作
```

### 安全白名单工具

```typescript
// src/utils/permissions/classifierDecision.ts (lines 1-98)
SAFE_YOLO_ALLOWLISTED_TOOLS = [
    'FileRead', 'Grep', 'Glob', 'LSP', 'TODO_WRITE',
    'Task*', 'AskUserQuestion', 'EnterPlanMode', 'ExitPlanMode',
    'TeamCreate', 'TeamDelete', 'SendMessage', 'Sleep', ...
]
```

### 拒绝追踪

```typescript
// src/utils/permissions/denialTracking.ts
DENIAL_LIMITS = { maxConsecutive: 3, maxTotal: 20 }
# 连续拒绝 3 次或总计 20 次后，回退到交互式提示
```

## 规则系统

```typescript
# 规则类型：
allow  — 自动批准匹配的工具/命令
deny   — 自动拒绝（bypass-immune，在 bypassPermissions 模式下也生效）
ask    — 始终提示

# 规则格式：
"ToolName"           — 工具级
"ToolName(content)"  — 内容级
"Bash(npm publish:*)" — 前缀匹配
"Bash(rm *)"         — 通配符匹配

# 规则来源：
userSettings, projectSettings, localSettings, flagSettings,
policySettings, cliArg, command, session
```

## Hook 系统

```typescript
# Hook 类型：command, prompt, agent, http, callback, function
# 超时：10 分钟（默认）

# PreToolUse hooks:
# - 可设置 permissionDecision (allow/deny/ask)
# - 可修改 updatedInput
# - 可阻止继续 (preventContinuation)
# - 退出码 2 = 阻止错误

# PostToolUse hooks:
# - 可提供 additionalContext
# - 可更新 MCP 工具输出
# - 可阻止继续

# PermissionDenied hooks:
# - 返回 {retry: true} 告诉模型可以重试

# PermissionRequest hooks:
# - 在交互对话框前触发（用于无头/异步 Agent）
```

## Plan 模式

```typescript
# Plan 模式：只读分析模式
# 进入时：prepareContextForPlanMode() 剥离危险权限
# 退出时：setHasExitedPlanMode(true)

# Plan Mode V2：
# - 1-3 个 Agent（取决于订阅）
# - 面试阶段（ant-only）
```

## 危险命令检测

```typescript
// src/utils/permissions/dangerousPatterns.ts
DANGEROUS_BASH_PATTERNS = [
    'python*', 'node*', 'ruby', 'perl', 'php', 'lua',
    'npx', 'bunx', 'npm run', 'yarn run', 'pnpm run',
    'bash', 'sh', 'ssh', 'zsh', 'fish',
    'eval', 'exec', 'env', 'xargs', 'sudo'
]

# 进入 auto 模式时：
stripDangerousPermissionsForAutoMode()  # 移除危险规则
restoreDangerousPermissions()           # 退出时恢复
```

## 关键文件

| 文件 | 用途 |
|------|------|
| `src/types/permissions.ts` | 权限类型定义 |
| `src/utils/permissions/permissions.ts` | 权限管线核心 |
| `src/utils/permissions/yoloClassifier.ts` | 2 阶段分类器 |
| `src/utils/permissions/dangerousPatterns.ts` | 危险命令模式 |
| `src/utils/permissions/permissionSetup.ts` | 模式转换 |
| `src/services/tools/toolExecution.ts` | 工具执行管线 |
| `src/services/tools/toolHooks.ts` | Hook 权限解析 |
| `src/hooks/useCanUseTool.tsx` | 交互对话框入口 |
| `src/hooks/toolPermission/handlers/interactiveHandler.ts` | 交互处理 |
| `src/components/permissions/` | 30+ UI 组件 |
| `src/utils/hooks.ts` | Hook 执行引擎 |
