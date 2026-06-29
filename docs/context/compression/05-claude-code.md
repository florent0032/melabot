# Claude Code 上下文压缩策略

## 架构概览

Claude Code 采用**五层纵深防御**策略，从最轻量的服务端清除到重量级的完整压缩。

## 层次结构

```
API 调用前（轻→重）：
  Layer 1: API-based microcompact  — 服务端透明清除
  Layer 2: Snip compact            — 模型驱动选择性移除
  Layer 3: Microcompact            — 时间/缓存触发的工具结果清除
  Layer 4: Tool result budget      — 每消息 200K 字符聚合预算

API 调用后：
  Layer 5: Reactive compact        — prompt-too-long 紧急压缩
  Layer 6: Autocompact             — 超阈值主动压缩
```

## Layer 1：API-Based Microcompact

```typescript
// services/compact/apiMicrocompact.ts (line 64-150)
// 使用服务端 context_management 字段，客户端透明

// 思考清除：clear_thinking_20251015
// - 空闲 > 1h 时清除所有思考（缓存已冷）

// 工具结果清除：clear_tool_uses_20250919
// - 触发：input_tokens >= 180,000
// - 清除到：triggerThreshold - 40,000 tokens
// - 目标工具：Shell, Glob, Grep, FileRead, WebFetch, WebSearch

// 工具使用清除：clear_tool_uses_20250915
// - 排除：FileEdit, FileWrite, NotebookEdit
```

## Layer 2：Snip Compact

```typescript
// services/compact/snipCompact.ts
// 模型自行决定移除哪些消息

// 机制：
// 1. 当消息 >= 30 条时，提醒模型考虑 snip
// 2. 模型通过 snip 工具标记要移除的消息 UUID
// 3. 插入 snip_boundary 系统消息，记录 removedUuids
// 4. snipCompactIfNeeded() 过滤被标记的消息

// 投影：
// projectSnippedView() 收集所有 snip_boundary 的 removedUuids
// 模型面对的数组排除已 snip 的历史
```

## Layer 3：Microcompact

```typescript
// services/compact/microCompact.ts

// 时间路径（缓存冷）：
// - 触发：距上次助手消息 > 60 分钟
// - 保留最近 5 个工具结果
// - 替换为 '[Old tool result content cleared]'
// - 直接修改消息（缓存已冷，无需保留前缀）

// 缓存路径（缓存热）：
// - 触发：Claude 4.x 模型 + 主线程 + 活跃工具 > 10
// - 不修改本地消息，使用 cache_edits API
// - 排队 { type: 'cache_edits', edits: [{ type: 'delete_tool_result', tool_use_id }] }
```

## Layer 4：Tool Result Budget

```typescript
// utils/toolResultStorage.ts

// 单工具持久化：
// - 阈值：50,000 字符
// - 超过 → 写入 sessionDir/tool-results/{id}.{json|txt}
// - 替换为预览消息（文件路径 + 2KB 预览）

// 每消息聚合预算：
// - 限制：200,000 字符/用户消息
// - 三类候选：mustReapply（之前替换）、frozen（之前见过）、fresh（新的）
// - 最大的 fresh 结果优先持久化
// - ContentReplacementState 保证缓存稳定性（同一 tool_use_id 始终得到相同替换）
```

## Layer 5：Reactive Compact

```typescript
// services/compact/reactiveCompact.ts
// API 返回 prompt-too-long 时的紧急回退

async function tryReactiveCompact() {
    if (hasAttempted || aborted) return null;
    return await compactConversation({ isAutoCompact: true });
}
```

## Layer 6：Autocompact

```typescript
// services/compact/autoCompact.ts

// 阈值计算：
effectiveContextWindow = contextWindow - min(maxOutputTokens, 20,000)
bufferTokens = 13K (默认) | 30K (400K+窗口) | 50K (800K+窗口)
threshold = effectiveContextWindow - bufferTokens

// 决策守卫：
// - 递归保护：session_memory/compact/marble_origami 来源跳过
// - 上下文折叠：collapse 活跃时抑制（避免 90%/95% 竞争）
// - 反应模式：仅在 PTL 时触发
// - 熔断器：连续 3 次失败后停止

// 执行顺序：
// 1. 尝试 session memory compact（轻量）
// 2. 失败则 full compactConversation()
```

## compactConversation() 核心流程

```typescript
// services/compact/compact.ts (line 411-792)
async function compactConversation(options) {
    // 1. Pre-compact hooks
    await executePreCompactHooks(trigger, customInstructions);

    // 2. 摘要生成
    const summary = await streamCompactSummary(messages, prompt);
    // 使用 runForkedAgent() 共享父级 prompt cache
    // PTL 重试：最多 3 次裁剪重试（truncateHeadForPTLRetry）

    // 3. 文件状态快照
    const fileState = captureFileState(readFileState);
    clearReadFileState();

    // 4. 恢复最近文件（最多 5 个，50K 预算）
    const fileAttachments = createPostCompactFileAttachments(
        readFileState, preservedMessages,
        { maxFiles: 5, tokenBudget: 50,000, maxTokensPerFile: 5,000 }
    );

    // 5. 恢复技能（5K/技能，25K 预算）
    const skillAttachments = createSkillAttachments(invokedSkills, {
        maxTokensPerSkill: 5,000, totalBudget: 25,000
    });

    // 6. 重通告工具/Agent/MCP
    const deferredTools = createDeferredToolsDelta(preCompactDiscoveredTools);
    const agentListing = createAgentListingDelta();
    const mcpInstructions = createMCPInstructionsDelta();

    // 7. Compact boundary 标记
    const boundary = createCompactBoundaryMessage({
        trigger, preCompactTokenCount, lastMessageUuid
    });

    // 8. 摘要消息
    const summaryMsg = getCompactUserSummaryMessage(summary, {
        transcriptPath, suppressFollowUpQuestions: true
    });

    // 9. Post-compact hooks
    await executePostCompactHooks(trigger, summary);

    return { boundary, summaryMessages, fileAttachments, skillAttachments, ... };
}
```

## 上下文窗口计算

```typescript
// services/compact/autoCompact.ts (line 33-49)
function getEffectiveContextWindowSize(model) {
    const reserved = min(getMaxOutputTokens(model), 20,000);
    let contextWindow = getContextWindowForModel(model);
    // 环境变量覆盖
    if (CLAUDE_CODE_AUTO_COMPACT_WINDOW)
        contextWindow = min(contextWindow, parsed);
    return contextWindow - reserved;
}

// getContextWindowForModel 优先级：
// 1. CLAUDE_CODE_MAX_CONTEXT_TOKENS 环境变量
// 2. 模型名中的 [1m] 后缀 → 1,000,000
// 3. 模型能力表 max_input_tokens
// 4. 默认 200,000
```

## 文件恢复

```typescript
// compact.ts
// 恢复最近读取的文件作为附件
// - 最多 5 个文件
// - 总预算 50,000 tokens
// - 每文件上限 5,000 tokens
// - 跳过已在保留消息中的文件
// - 以 AttachmentMessage 形式注入
```

## Post-Compact 清理

```typescript
// postCompactCleanup.ts
function runPostCompactCleanup() {
    // 重置 microcompact 状态
    // 重置上下文折叠
    // 清除记忆文件缓存
    // 重置系统提示词部分
    // 清除分类器审批
    // 清除推测性检查
    // 重置 beta 追踪
}
```

## 关键文件

| 文件 | 用途 |
|------|------|
| `services/compact/compact.ts` | compactConversation 核心 |
| `services/compact/autoCompact.ts` | 自动压缩阈值和决策 |
| `services/compact/microCompact.ts` | 微压缩（时间+缓存路径） |
| `services/compact/snipCompact.ts` | Snip 压缩 |
| `services/compact/reactiveCompact.ts` | 反应式压缩 |
| `services/compact/apiMicrocompact.ts` | API 压缩 |
| `services/compact/sessionMemoryCompact.ts` | 会话记忆压缩 |
| `utils/toolResultStorage.ts` | 工具结果存储和预算 |
| `constants/toolLimits.ts` | 工具限制常量 |
