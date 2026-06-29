# Claude Code Session 机制分析

## 架构概述

Claude Code 使用 **JSONL 文件** 持久化会话，基于 **UUID parentUuid 链** 构建消息链。支持五层上下文压缩、子代理 sidechain 转录、崩溃恢复和会话恢复。

## 会话标识

```typescript
// src/bootstrap/state.ts (line 326)
// 每个会话获得唯一的 UUID（randomUUID()）
// 会话文件存储在：~/.claude/projects/<sanitized-cwd>/<sessionId>.jsonl
// 子代理转录：<sessionId>/subagents/agent-<agentId>.jsonl
```

## 存储格式：JSONL

每行是一个 JSON 条目，可以是：
- `TranscriptMessage`：带 parentUuid 链的消息
- `ContentReplacementEntry`：工具结果替换记录
- `FileHistorySnapshotMessage`：文件历史快照
- 元数据条目：custom-title, tag, agent-name 等
- 上下文折叠条目

### TranscriptMessage 结构

```typescript
// src/utils/sessionStorage.ts
interface TranscriptMessage {
    message: Message;              // 内部消息
    parentUuid: UUID | null;       // 链接到前一条消息
    isSidechain: boolean;          // 是否子代理消息
    agentId?: string;              // 子代理标识
    sessionId: string;
    cwd: string;
    version: string;
    gitBranch: string;
}
```

### 消息类型

```typescript
// src/types/message.ts
// AssistantMessage  -- API 响应（text, tool_use, thinking 内容块）
// UserMessage      -- 用户输入和工具结果
// SystemMessage    -- 系统通知（compact_boundary, api_error 等）
// AttachmentMessage -- 文件附件、hook 结果、记忆文件
// ProgressMessage  -- 临时 UI 进度（不持久化）
// TombstoneMessage -- 消息移除控制信号
// ToolUseSummaryMessage -- 摘要化的工具使用组
```

## 会话持久化

### 写入路径

```typescript
// src/utils/sessionStorage.ts (line 1431)
function recordTranscript(messages):
    # 过滤已记录的消息
    # 调用 insertMessageChain() 构建 parentUuid 链
    # 每条消息写为 JSONL 条目

// Project 类 (line 536) 管理写入队列
// 100ms drain 间隔，按文件批量写入

function flushSessionStorage():  # line 1606
    # 强制所有待写入
```

### 读取路径

```typescript
function loadTranscriptFile():
    # 加载 JSONL，构建 Map<UUID, TranscriptMessage>
    # 应用 preserved-segment relinks 和 snip 移除

function buildConversationChain():  # line 2092
    # 从叶消息沿 parentUuid 链向后遍历
    # recoverOrphanedParallelToolResults() 恢复并行工具结果
```

## 五层上下文压缩

### 第 1 层：Snip

```typescript
// src/services/compact/snipCompact.ts
// 特性门控：HISTORY_SNIP
// 模型自行决定移除特定消息（通过短 ID）
// 创建 snip_boundary 系统消息记录移除的 UUID
// snipCompactIfNeeded() 从数组中过滤移除的消息
```

### 第 2 层：Microcompact

```typescript
// src/services/compact/microCompact.ts
// 两条路径：
// 1. 基于时间：空闲间隔超过阈值时，清除旧工具结果内容
// 2. 缓存微压缩：使用 cache-editing API 移除工具结果而不使缓存前缀失效
// 只针对特定工具：file read, shell, grep, glob, web search/fetch, file edit/write
```

### 第 3 层：Context Collapse

```typescript
// src/services/contextCollapse/
// 特性门控：CONTEXT_COLLAPSE
// 使用分阶段 span 和风险评分
// 90% 上下文提交，95% 阻止生成
// 在活跃时抑制 autocompact
```

### 第 4 层：Autocompact

```typescript
// src/services/compact/autoCompact.ts (line 51)
// 触发条件：token 数超过 effectiveContextWindow - bufferTokens
// buffer 随上下文窗口缩放：13K（默认）、30K（400K+）、50K（800K+）
// 熔断器：连续 3 次失败后停止
// 会话记忆压缩：裁剪消息保留最近上下文（最少 10K token，最少 5 条消息）
```

### 第 5 层：Reactive Compact

```typescript
// src/services/compact/reactiveCompact.ts
// 紧急回退：API 返回 prompt-too-long 时触发
// 直接调用 compactConversation()
```

### 核心 compactConversation()

```typescript
// src/services/compact/compact.ts (line 411)
function compactConversation():
    # 1. 执行 pre-compact 钩子
    # 2. 发送对话给模型摘要（通过分叉代理共享缓存）
    # 3. 创建 compact_boundary 系统消息（带元数据）
    # 4. 创建摘要用户消息
    # 5. 恢复最近访问的文件作为附件（最多 5 个，50K token 预算）
    # 6. 重新通告延迟工具、代理列表、MCP 指令
    # 7. 重新注入计划、计划模式、技能附件
    # 8. 执行 post-compact 钩子和会话开始钩子
    # 9. 重新附加会话元数据到尾部窗口
```

## 工具结果存储和预算管理

### 单工具持久化

```typescript
// src/utils/toolResultStorage.ts (line 137)
function persistToolResult():
    # 大结果写入 <sessionDir>/tool-results/<toolUseId>.{json,txt}
    # 默认阈值：50K 字符
    # 替换为包含文件路径和 2KB 预览的预览消息
```

### 每消息聚合预算

```typescript
// src/utils/toolResultStorage.ts (line 769)
function enforceToolResultBudget():
    # 限制每条用户消息的总工具结果大小为 200K 字符
    # ContentReplacementState 跟踪跨轮次的已见/已替换 ID（prompt cache 稳定性）
    # 三个候选分区：mustReapply（之前替换）、frozen（之前见过）、fresh（新的，可替换）
    # 选择最大的 fresh 结果优先替换
    # 替换通过 recordContentReplacement() 持久化到转录
```

## 子代理 Sidechain 转录

```typescript
// src/utils/sessionStorage.ts (line 1474)
function recordSidechainTranscript():
    # 每个子代理获得自己的 JSONL 文件
    # <sessionId>/subagents/agent-<agentId>.jsonl
    # 工作流：<sessionId>/subagents/workflows/<runId>/
    # sidecar .meta.json 持久化 agentType 和 worktreePath
    # sidechain 消息有 isSidechain: true 和自己的 parentUuid 链
```

## 会话恢复

```typescript
// src/utils/sessionRestore.ts
function processResumedConversation():  # line 409
    # 1. 加载转录
    # 2. 处理 coordinator 模式匹配
    # 3. 设置会话 ID
    # 4. 恢复代理
    # 5. restoreSessionStateFromLog() 恢复文件历史、归属、上下文折叠、待办
    # 6. restoreWorktreeForResume() 恢复工作目录
    # 7. adoptResumedSessionFile() 指向恢复的转录
```

## 消息规范化

```typescript
// src/utils/messages.ts (line 2275)
function normalizeMessagesForAPI():
    # 1. 附件重排序
    # 2. 虚拟消息过滤
    # 3. 图片/文档剥离
    # 4. 进度消息移除
    # 5. 系统 local_command 转换为用户消息
    # 6. 连续用户消息合并（Bedrock 兼容）
    # 7. 工具引用处理
    # 8. 相同 ID 助手消息合并（流式内容块）
    # 9. 附件规范化（转为 <system-reminder> 包装）
    # 10. 错误工具结果清理
    # 11. 系统提醒挤压
    # 12. 消息 ID 标记（[id:xxx] 用于 snip 工具引用）
```

## QueryEngine

```typescript
// src/QueryEngine.ts (line 192)
class QueryEngine:
    mutableMessages: Message[];          // 内存中对话历史
    abortController: AbortController;    # 中断查询
    permissionDenials: SDKPermissionDenial[];
    totalUsage: NonNullableUsage;        // 累计 token 使用
    readFileState: FileStateCache;       // 最近读取的文件（compact 后恢复）
    discoveredSkillNames: Set<string>;   // 轮次范围技能跟踪

    async *submitMessage(input): AsyncGenerator<SDKMessage>
        # 1. 清除每轮状态
        # 2. 构建系统提示词
        # 3. 持久化用户消息到转录（在查询循环前）
        # 4. 进入 query() 循环，流式输出消息
        # 5. 跟踪使用量，处理预算限制
```

## 关键文件

| 文件 | 行数 | 用途 |
|------|------|------|
| `src/QueryEngine.ts` | 192 | 查询生命周期管理 |
| `src/query.ts` | 276 | 核心 Agent 循环 |
| `src/utils/sessionStorage.ts` | 536+ | Project 类、JSONL 持久化 |
| `src/utils/sessionRestore.ts` | 409 | 会话恢复 |
| `src/utils/toolResultStorage.ts` | 769 | 工具结果预算管理 |
| `src/services/compact/compact.ts` | 411 | compactConversation 核心 |
| `src/services/compact/autoCompact.ts` | 51 | 自动压缩 |
| `src/services/compact/microCompact.ts` | 257 | 微压缩 |
| `src/services/compact/snipCompact.ts` | 83 | Snip 压缩 |
| `src/services/compact/reactiveCompact.ts` | 60 | 反应式压缩 |
| `src/services/contextCollapse/` | — | 上下文折叠 |
| `src/utils/messages.ts` | 2275 | 消息规范化 |
