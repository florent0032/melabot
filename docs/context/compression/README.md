# 上下文压缩策略对比

## 压缩管线对比

### FlAgent：四步渐进降级

```
gate: est >= threshold * 0.8
  │
  ├─ Step 1: 工具结果压缩（LLM 分类 keep/compress/drop）
  │   └─ 保护最近 3 个工具结果
  │   └─ dropped → "[工具结果已省略以节省上下文]"
  │   └─ check: est < threshold → return
  │
  ├─ Step 2: 中间摘要（head 1 轮 + tail 4 轮）
  │   └─ LLM 生成三段摘要：[任务进展] [关键信息] [待办]
  │   └─ check: est < threshold → return
  │
  ├─ Step 3: 按轮次截断（keep_turns=6）
  │
  └─ Step 4: 消息折半（min 2 条）
```

### AstrBot：两阶段压缩

```
每次 step() 调用：
  │
  ├─ Phase 1: enforce_max_turns 硬截断（可选）
  │   └─ truncate_by_turns(keep_most_recent_turns, drop_turns)
  │
  └─ Phase 2: token 压缩（usage_rate > 0.82）
      ├─ 路径 A: TruncateByTurnsCompressor
      │   └─ truncate_by_dropping_oldest_turns(drop_turns=1)
      │
      ├─ 路径 B: LLMSummaryCompressor
      │   └─ split_into_rounds → split_recent_rounds_by_token_ratio
      │   └─ LLM 总结旧轮次（五点结构化）
      │   └─ 保留：[system] + [summary_pair] + [recent_rounds]
      │
      └─ 安全网: truncate_by_halving（如果仍超限）
```

### AgentScope：单次结构化压缩

```
ReAct 循环每次推理前：
  │
  └─ token > trigger_ratio * context_size
      ├─ 线性扫描从尾部找分割点（消息级→块级）
      ├─ 工具对完整性检查（不拆分 tool_call/result 对）
      ├─ LLM 生成 SummarySchema 结构化输出
      │   └─ task_overview(300) + current_state(300)
      │   └─ important_discoveries(300) + next_steps(200)
      │   └─ context_to_preserve(300)
      ├─ 格式化为 summary_template
      ├─ 卸载压缩消息到工作区（可选）
      └─ 清理不再引用的文件读取缓存
```

### Hermes-Agent：三阶段压缩 + 会话分割

```
compress_context() 编排：
  │
  ├─ 获取压缩锁（原子，DB 支撑）
  ├─ 通知记忆提供者 on_pre_compress()
  │
  ├─ Stage 1: 裁剪旧工具结果（无 LLM 调用）
  │   ├─ Pass 1: MD5 去重（相同内容→"[Duplicate]"）
  │   ├─ Pass 2: 字符串>200→摘要化，图片→"[screenshot removed]"
  │   └─ Pass 3: 工具调用参数>500→截断（保持 JSON 有效）
  │
  ├─ Stage 2: 保护 head + tail
  │   ├─ head: 系统提示 + 前 3 条非系统消息
  │   └─ tail: 按 token 预算（默认 20K），至少 3 条
  │
  ├─ Stage 3: LLM 结构化摘要（13 字段模板）
  │   ├─ 首次：全量摘要
  │   └─ 后续：迭代更新（PREVIOUS SUMMARY + NEW TURNS）
  │
  └─ 会话分割
      ├─ end_session(old_id, "compression")
      ├─ create_session(new_id, parent=old_id)
      └─ 通知记忆提供者 on_session_switch()
```

### Claude Code：五层纵深防御

```
API 调用前（轻→重）：
  │
  ├─ Layer 1: API-based microcompact
  │   └─ 服务端 context_management 字段
  │   └─ clear_tool_uses (180K 触发, 清除到 40K)
  │   └─ clear_thinking (空闲>1h 时清除)
  │
  ├─ Layer 2: Snip compact
  │   └─ 模型自行决定移除哪些消息
  │   └─ snip_boundary 系统消息记录 removedUuids
  │   └─ 30+ 消息时提醒模型考虑 snip
  │
  ├─ Layer 3: Microcompact
  │   └─ 时间路径：空闲>60min → 清除旧工具结果内容
  │   └─ 缓存路径：Claude 4.x → queue cache_edits（不清除本地）
  │
  └─ Layer 4: Tool result budget
      └─ 每消息 200K 字符聚合预算
      └─ 最大的 fresh 结果优先持久化到磁盘
      └─ ContentReplacementState 保证缓存稳定性

API 调用后（重→轻）：
  │
  ├─ Layer 5: Reactive compact
  │   └─ prompt-too-long → compactConversation()
  │
  └─ Layer 6: Autocompact
      └─ 超阈值（有效窗口 - 缓冲）→ compactConversation()
      └─ 先尝试 session memory compact，再 full compact
      └─ 熔断器：连续 3 次失败后停止

compactConversation() 执行：
  pre-compact hooks
  → 摘要（分叉 Agent 共享缓存 / 流式回退）
  → PTL 重试循环（最多 3 次裁剪重试）
  → 恢复最近文件（最多 5 个，50K 预算）
  → 恢复技能（5K/技能，25K 预算）
  → 重通告工具/Agent/MCP
  → compact_boundary 标记
  → post-compact hooks
```

## 摘要格式对比

### FlAgent — 会话级（5 段）
```
[任务概述] — 用户在做什么，目标是什么
[当前状态] — 完成了哪些步骤，获得了什么
[关键发现] — 重要事实、约束、结论
[待办/下一步] — 未完成项、阻塞项
[需保留的上下文] — 用户偏好、专有名词、承诺
```

### FlAgent — 中间摘要（3 段）
```
[任务进展] — 做了什么，获得了什么结果
[关键信息] — 重要事实、约束、结论
[待办] — 未完成项、阻塞项
```

### AstrBot（5 点）
```
1. 核心主题和结论
2. 工具使用和洞察
3. 阅读的材料/文件（路径和范围）
4. 用户目标和当前进展
5. 如果任务进行中：最新结果 + 具体下一步
```

### AgentScope（5 字段，Pydantic Schema）
```
task_overview (300字) — 核心请求、成功标准、约束
current_state (300字) — 完成的事项、创建/修改的文件
important_discoveries (300字) — 技术约束、决策、错误
next_steps (200字) — 具体行动、阻塞项、优先级
context_to_preserve (300字) — 用户偏好、领域细节
```

### Hermes-Agent（13 字段）
```
## Active Task — 用户最近未满足的输入（逐字）
## Goal — 用户想要实现什么
## Constraints & Preferences
## Completed Actions — 编号列表（工具、目标、结果）
## Active State — 工作目录、分支、修改的文件
## In Progress
## Blocked — 错误、未解决的问题
## Key Decisions
## Resolved Questions
## Pending User Asks
## Relevant Files
## Remaining Work — 作为上下文而非指令
## Critical Context — 具体值、错误消息、配置
```

### Claude Code
```
由 compactConversation() 生成的摘要
包含：对话总结 + 继续指令 + 转录路径引用
+ 恢复的文件附件 + 恢复的技能附件
+ 重通告的工具/Agent/MCP
```

## 关键设计模式

### 1. 渐进降级（FlAgent, Claude Code）
从最轻的操作开始，逐步升级到更重的操作。每步后检查是否已降到阈值以下。

### 2. Head+Tail 保护（所有项目）
所有项目都保护对话的头部（系统提示 + 第一轮）和尾部（最近几轮）。中间部分是压缩的目标。

### 3. 工具对完整性（FlAgent, AstrBot, Hermes, Claude Code）
tool_use 和 tool_result 必须成对出现。压缩/截断后必须修复配对关系。

### 4. 结构化摘要（FlAgent, AstrBot, AgentScope, Hermes）
使用 Pydantic Schema 或固定模板强制 LLM 输出结构化摘要，比自由文本更可靠。

### 5. 迭代更新（Hermes）
后续压缩不是全量重建，而是基于先前摘要 + 新内容进行增量更新。

### 6. 会话分割（Hermes）
压缩时结束旧会话、创建新会话，通过 parent_session_id 链接。允许跨压缩边界搜索。

### 7. 缓存安全（Claude Code）
分叉 Agent 共享父级 prompt cache。压缩后的恢复操作（文件、工具、技能）需要精心安排以维持缓存命中。

### 8. 防抖动（Hermes）
连续压缩节省不足 10% 时跳过，避免无限压缩循环。

### 9. 熔断器（Claude Code）
连续失败 N 次后停止自动压缩，防止系统在压缩失败时陷入重试循环。
