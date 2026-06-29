# Claude Code 多 Agent 架构分析

## 项目概述

Claude Code 是 Anthropic 官方的 CLI Agent 工具（此处为逆向/反编译版本），基于 Bun + TypeScript 构建。提供丰富的多 Agent 架构，包括子 Agent、Swarm 团队、Coordinator 协调模式、后台任务等。

## 整体架构

```
claude-code/
├── src/
│   ├── query.ts              ← 核心 Agent 循环（async generator）
│   ├── Tool.ts               ← 工具类型定义
│   ├── tools.ts              ← 工具注册表
│   ├── QueryEngine.ts        ← 查询生命周期管理
│   ├── coordinator/          ← 协调器模式
│   ├── tasks/                ← 后台任务类型
│   │   ├── LocalAgentTask/   ← 本地 Agent 任务
│   │   ├── InProcessTeammateTask/  ← 进程内队友
│   │   ├── RemoteAgentTask/  ← 远程 Agent 任务
│   │   └── DreamTask/        ← 记忆整理任务
│   ├── services/
│   │   ├── tools/            ← 工具执行引擎
│   │   ├── compact/          ← 上下文压缩（多层）
│   │   ├── contextCollapse/  ← 上下文折叠
│   │   └── api/              ← Claude API 调用
│   ├── utils/
│   │   ├── forkedAgent.ts    ← 分叉 Agent（缓存安全复用）
│   │   ├── swarm/            ← Swarm 多 Agent 团队
│   │   ├── permissions/      ← 权限系统
│   │   └── sandbox/          ← 沙箱执行
│   └── commands/             ← 100+ 斜杠命令
└── packages/builtin-tools/
    └── src/tools/
        └── AgentTool/        ← Agent 工具（子 Agent 入口）
```

## 核心 Agent 循环

```typescript
// src/query.ts (line 276)
// 整个查询循环基于 async generator
async function* query(input, deps): AsyncGenerator<StreamEvent | Message> {
    while (true) {
        // 1. 上下文准备（多层压缩）
        await applySnipCompaction(state);
        await applyMicrocompact(state);
        await applyContextCollapse(state);
        await applyAutocompact(state);

        // 2. API 调用（流式）
        const stream = await deps.callModel(messages, tools);
        for await (const event of stream) {
            yield event;  // 流式输出给调用者
        }

        // 3. 后处理恢复
        if (promptTooLong) await reactiveCompact(state);
        if (maxOutputTokens) await escalateAndRetry(state);

        // 4. 工具执行
        if (needsFollowUp) {
            const results = await runTools(toolUseBlocks, state);
            messages.push(...results);
        }

        // 5. 状态继续
        turnCount++;
        if (terminal) break;
    }
}
```

### 状态转换

```typescript
// src/query/transitions.ts
// 终态：completed, blocking_limit, model_error, aborted_streaming,
//       aborted_tools, prompt_too_long, stop_hook_prevented, max_turns
// 继续态：next_turn, collapse_drain_retry, reactive_compact_retry,
//         max_output_tokens_escalate, token_budget_continuation
```

## 多 Agent 模式

### 模式一：AgentTool 子 Agent

主 Agent 可以通过 AgentTool 生成子 Agent。

```typescript
// packages/builtin-tools/src/tools/AgentTool/AgentTool.tsx
// 模型调用参数：
{
    prompt: "研究这个 API 的认证机制",
    description: "API 认证研究",
    subagent_type: "Explore",  // 可选：指定子 Agent 类型
    model: "sonnet",           // 可选：指定模型
    run_in_background: true,   // 可选：后台运行
    isolation: "worktree"      // 可选：worktree 隔离
}
```

#### runAgent 执行

```typescript
// packages/builtin-tools/src/tools/AgentTool/runAgent.ts (line 257)
async function runAgent(prompt, opts) {
    // 1. 创建隔离的 ToolUseContext
    const context = createSubagentContext(parentContext, opts);

    // 2. 生成新的 agentId
    const agentId = generateAgentId();

    // 3. 调用 query() 执行子 Agent
    const result = await query(messages, { ...deps, context });

    // 4. 记录 sidechain 转录
    recordSidechainTranscript(agentId, messages);

    return result;
}
```

### 模式二：分叉 Agent（缓存安全复用）

```typescript
// src/utils/forkedAgent.ts (line 495)
async function runForkedAgent(input, parentState) {
    // 关键设计：分叉 Agent 继承父级的 CacheSafeParams
    // （系统提示词、用户/系统上下文、工具定义、消息前缀）
    // 这样可以共享父级的 prompt cache，降低 API 成本

    const cacheSafeParams: CacheSafeParams = {
        systemPrompt: parentState.systemPrompt,
        userContext: parentState.userContext,
        toolUseContext: parentState.toolUseContext,
        forkContextMessages: parentState.messages,
    };

    return await query(input, { cacheSafeParams });
}
```

### 模式三：子 Agent 上下文隔离

```typescript
// src/utils/forkedAgent.ts (line 347)
function createSubagentContext(parentContext, opts) {
    return {
        readFileState: clone(parentContext.readFileState),
        abortController: new AbortController(),  // 新的子控制器，链接到父级
        setAppState: noop,                        // 后台 Agent 不能修改 UI
        shouldAvoidPermissionPrompts: true,       // 后台 Agent 不能弹出权限对话框
        memoryTriggers: new Set(),                // 新的记忆触发器
        toolDecisions: new Map(),                 // 新的工具决策记录
        agentId: generateAgentId(),
        queryTracking: { depth: parent.depth + 1 },
    };
}
```

### 模式四：Swarm 团队

```typescript
// src/utils/swarm/
// 多 Agent "团队"模式

// TeammateIdentity（进程内队友身份）
interface TeammateIdentity {
    name: string;       // Agent 名称
    teamName: string;   // 团队名称
    color: string;      // 显示颜色
    planMode: boolean;  // 是否为计划模式
}

// 工具：
// TeamCreateTool  - 创建团队
// TeamDeleteTool  - 删除团队
// SendMessageTool - Agent 间通信
// LeaderWorkerPermissionBridge - 领导者-工作者权限桥
```

### 模式五：Coordinator 协调器

```typescript
// src/coordinator/coordinatorMode.ts
// 当 CLAUDE_CODE_COORDINATOR_MODE=1 时启用
// 主 Agent 作为协调器，将任务委派给 worker
// 调整用户上下文和工具池以适应编排场景
```

### 模式六：后台任务

```typescript
// src/tasks/
// 多种后台任务类型：
LocalAgentTask     // 前台/后台本地 Agent
RemoteAgentTask    // 通过 teleport 远程执行
DreamTask          // 记忆组织
LocalShellTask     // 后台 Shell 命令
LocalWorkflowTask  // 工作流执行
```

## 工具系统

### Tool 类型

```typescript
// src/Tool.ts (line 383)
interface Tool {
    call(input, context): Promise<ToolResult>;
    description(): string;
    inputSchema: ZodSchema;
    isConcurrencySafe(): boolean;    // 是否可并行
    isReadOnly(): boolean;           // 是否只读
    isDestructive(): boolean;        // 是否破坏性
    checkPermissions(input): PermissionResult;
    validateInput(input): ValidationResult;
    prompt(): string;                // 生成工具的系统提示词部分
    mapToolResultToToolResultBlockParam(result): ToolResultBlock;
    maxResultSizeChars: number;      // 大结果持久化到磁盘的阈值
}
```

### 50+ 内置工具

```
BashTool, FileEditTool, AgentTool, GrepTool, GlobTool,
ReadTool, WriteTool, WebSearchTool, ComputerTool,
FileSearchTool, CodeInterpreterTool, ...
```

### 流式工具执行

```typescript
// src/services/tools/StreamingToolExecutor.ts (line 42)
class StreamingToolExecutor {
    // 在模型流式输出时就开始执行工具
    // 而不是等待完整响应
    // 并发安全的工具并行执行
    // 非并发工具获得独占访问
    // 结果缓冲并按顺序发出
}
```

### 工具编排

```typescript
// src/services/tools/toolOrchestration.ts
function runTools(toolUseBlocks) {
    // 将工具调用分区为批次
    const batches = partitionToolCalls(toolUseBlocks);

    for (const batch of batches) {
        // 连续的 isConcurrencySafe 工具并行执行
        if (batch.allConcurrentSafe) {
            await runToolsConcurrently(batch, MAX_CONCURRENCY=10);
        } else {
            await runToolsSerially(batch);
        }
    }
}
```

### 工具执行管线

```typescript
// src/services/tools/toolExecution.ts (line 641)
async function checkPermissionsAndCallTool(tool, input, context) {
    // 1. Zod Schema 验证
    // 2. 工具特定 validateInput()
    // 3. 推测性分类器检查（BashTool）
    // 4. 前置钩子 (runPreToolUseHooks)
    // 5. 权限解析 (resolveHookPermissionDecision)
    // 6. tool.call() 调用
    // 7. 后置钩子 (runPostToolUseHooks)
    // 8. 工具结果映射和存储
}
```

## 上下文管理（多层压缩）

```
每次查询循环迭代时，按顺序应用：

1. Tool Result Budget    ← 工具结果大小预算
2. Snip Compaction       ← 删除旧消息，保留保护尾部
3. Microcompact          ← 轻量级逐消息优化
4. Context Collapse      ← 投影折叠视图
5. Autocompact           ← 接近上下文窗口时总结
6. Reactive Compact      ← API 返回 413 时触发
7. Predictive Autocompact ← 预测性提前压缩
```

### Autocompact

```typescript
// src/services/compact/autoCompact.ts (line 51)
async function autocompact(state) {
    const threshold = contextWindowSize - reservedOutputTokens;
    if (tokenUsage > threshold) {
        const summary = await runForkedAgent(
            "请总结以下对话...",
            state.messages
        );
        state.messages = [summary, ...recentMessages];
    }
}
```

## 权限系统

```typescript
// src/utils/permissions/PermissionMode.ts
type PermissionMode =
    | "default"  // 危险操作询问用户
    | "auto"     // 使用分类器自动批准/拒绝
    | "plan"     // 计划模式（只读分析）
    | "bypass";  // 绕过所有权限

// 权限管线：
// 1. hasPermissionsToUseTool() 检查规则
// 2. auto 模式使用 YOLO 分类器
// 3. 交互式会话显示权限对话框
// 4. coordinator 模式使用协调器权限处理
// 5. swarm worker 使用领导权限桥
```

## 消息队列管理

```typescript
// src/utils/messageQueueManager.ts
class MessageQueueManager {
    // 全局消息队列用于 Agent 间通信
    // 主线程处理 agentId===undefined 的消息
    // 子 Agent 处理自己 agentId 的消息
}
```

## 关键设计模式

### Async Generator 模式
整个查询循环基于 async generator，工具执行也通过 async generator 实现，实现流式组合。

### CacheSafe 分叉
分叉 Agent 通过 `CacheSafeParams` 共享父级 prompt cache，携带相同的系统提示词、工具定义和消息前缀，大幅降低 API 成本。

### 依赖注入容器
`ToolUseContext` 是贯穿整个系统的中央上下文对象，为子 Agent 克隆和修改。

### 构建时特性门
使用 `feature()` 进行死代码消除，`COORDINATOR_MODE`、`HISTORY_SNIP`、`CONTEXT_COLLAPSE` 等特性条件编译。

## 对 FlAgent 的参考价值

1. **AgentTool 模式**：将 Agent 包装为工具，支持 `subagent_type`、`model`、`run_in_background` 等参数，是最灵活的子 Agent 实现。
2. **流式工具执行**：`StreamingToolExecutor` 在模型流式输出时就开始执行工具，显著降低延迟。
3. **多层上下文压缩**：7 层渐进式压缩（从轻量 snip 到重量级 autocompact），确保长对话不丢失上下文。
4. **CacheSafe 分叉**：共享 prompt cache 的分叉 Agent 设计，降低子 Agent 的 API 成本。FlAgent 可以借鉴此模式优化多 Agent 调用的 token 消耗。
5. **消息队列管理**：基于 agentId 的消息路由，支持多 Agent 并发时的消息隔离。
6. **权限模式**：default/auto/plan/bypass 四种模式，auto 模式使用分类器自动决策，适合 Web UI 场景。
