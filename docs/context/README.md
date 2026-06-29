# 上下文管理策略研究

本目录包含对各项目上下文管理策略的深度分析，重点关注如何在有限的上下文窗口内高效管理对话历史。

## 核心问题

Agent 系统面临的核心矛盾：**LLM 上下文窗口有限** vs **对话历史持续增长**。

解决方案分为两大类：
1. **上下文管理**（Context Management）—— 在运行时控制发送给 LLM 的内容
2. **上下文压缩**（Context Compression）—— 将长历史压缩为更短的表示

## 目录结构

```
docs/context/
├── README.md                    ← 本文件：上下文管理策略总览
└── compression/
    ├── README.md                ← 压缩策略横向对比
    ├── 01-flagent.md            ← 四步渐进降级管线
    ├── 02-astrbot.md            ← 按轮次截断 + LLM 摘要
    ├── 03-agentscope.md         ← 结构化摘要 + 工具结果卸载
    ├── 04-hermes-agent.md       ← 工具裁剪 + 迭代摘要 + 会话分割
    ├── 05-claude-code.md        ← 五层纵深防御
    ├── 06-openai-agents.md      ← 双列表模式 + Handoff 过滤
    └── 07-langgraph.md          ← Channel 快照 + 外部节点
```

## 各项目上下文管理策略概览

### FlAgent

**策略**：运行时四步渐进降级 + 运行后会话级压缩

```
每次 LLM 调用前：
  工具结果压缩 → 中间摘要 → 按轮次截断 → 消息折半

每次 Agent 运行后：
  会话级摘要（五段结构化）或滚动窗口
```

- 触发条件：估算 token >= 80% 的 context_threshold（默认 50,000）
- 保护策略：保留 head（系统+首轮）+ tail（最近 4 轮）
- 工具对修复：每步后 fix_tool_pairs 确保 tool_use/tool_result 配对

### AstrBot

**策略**：按轮次截断 + 可选 LLM 摘要

```
每次 step() 调用前：
  1. enforce_max_turns 硬截断（可选）
  2. token 压缩（82% 阈值）：
     - TruncateByTurnsCompressor：丢弃最旧 N 轮
     - LLMSummaryCompressor：LLM 总结旧轮次 + 保留最近轮次
     - 安全网：truncate_by_halving
```

- Token 估算：中文 0.6 token/字，其他 0.3 token/字，图片 765 token
- 工具结果溢出：>27,500 token 的结果写入磁盘，替换为预览

### AgentScope

**策略**：结构化摘要 + 工具结果卸载

```
ReAct 循环中每次推理前：
  1. 估算 token，超过 trigger_ratio * context_size 时触发
  2. 线性扫描从尾部找到分割点
  3. LLM 生成结构化摘要（SummarySchema 五字段）
  4. 压缩消息可卸载到工作区存储
  5. 清理不再引用的文件读取缓存
```

- 工具结果压缩：超过 3000 token 的工具结果在执行时立即分割
- 摘要持久化：`state.summary` 在每次压缩时更新，旧摘要作为压缩输入

### Hermes-Agent

**策略**：三阶段压缩 + 会话分割

```
上下文压缩时：
  1. 裁剪旧工具结果（去重 + 摘要化 + 参数截断）
  2. 保护 head（系统提示 + 前 3 条非系统消息）
  3. 保护 tail（按 token 预算，默认 20K token）
  4. LLM 结构化摘要（13 个字段模板）
  5. 迭代更新先前摘要（非全量重建）
  6. 会话分割（结束旧会话，创建新会话带 parent 链接）
```

- 阈值：max(context_length * 0.50, 64,000)
- 抗抖动：连续 2 次压缩节省 <10% 则跳过
- 压缩锁：原子 per-session 锁防止并发压缩

### Claude Code

**策略**：五层纵深防御

```
API 调用前（从轻到重）：
  1. API-based microcompact — 服务端清除旧工具结果/思考
  2. Snip compact — 模型决定移除哪些消息（UUID 标记）
  3. Microcompact — 时间触发清除旧工具结果内容
  4. Tool result budget — 每消息 200K 字符聚合预算

API 调用后：
  5. Reactive compact — prompt-too-long 时紧急压缩
  6. Autocompact — 超阈值时主动压缩

压缩执行：
  compactConversation() → 摘要 + 边界标记 + 文件恢复 + 工具重通告
```

- 缓冲缩放：13K（默认）→ 30K（400K+窗口）→ 50K（800K+窗口）
- 熔断器：连续 3 次失败后停止
- 缓存安全：分叉 Agent 共享父级 prompt cache

### OpenAI Agents SDK

**策略**：双列表模式 + Handoff 过滤

```
每次模型调用：
  generated_items（模型可见，可被 handoff 过滤）
  + session_items（完整未过滤历史）

Handoff 时：
  HandoffInputFilter 重写传递给下个 Agent 的历史
  nest_handoff_history 将整个历史折叠为单条消息

可选：
  call_model_input_filter — 每次模型调用前的自定义过滤
  responses.compact — 服务端压缩 API
```

### LangGraph

**策略**：无内置压缩，通过扩展点实现

```
Channel 快照：每步边界保存完整状态
pre_model_hook：模型调用前可替换消息列表
SummarizationNode：LangMem 提供的可插拔摘要节点
add_messages reducer：支持 RemoveMessage 和 REMOVE_ALL_MESSAGES
```

## 横向对比：触发机制

| 项目 | 触发条件 | 阈值 | 检查频率 |
|------|----------|------|----------|
| FlAgent | 估算 token >= 80% threshold | 50,000（可配） | 每次 LLM 调用前 |
| AstrBot | token 使用率 > 82% | max_context_tokens（可配） | 每次 step() |
| AgentScope | token > trigger_ratio * context_size | 80% * context_size | 每次推理前 |
| Hermes | token > threshold_tokens | max(ctx*0.50, 64K) | 每次对话循环 |
| Claude Code | 多级：空闲>60min / 180K token / 超阈值 | 有效窗口 - 缓冲 | 每次 API 调用前/后 |
| OpenAI SDK | 用户实现（call_model_input_filter） | 用户定义 | 每次模型调用前 |
| LangGraph | 无内置 | N/A | N/A |

## 横向对比：压缩方法

| 项目 | LLM 摘要 | 截断 | 工具结果处理 | 特殊机制 |
|------|----------|------|-------------|---------|
| FlAgent | ✅ 三段结构化 | ✅ 按轮次/折半 | LLM 分类 keep/compress/drop | fix_tool_pairs |
| AstrBot | ✅ 五点结构化 | ✅ 按轮次/折半 | 溢出写磁盘 | trusted_token_usage |
| AgentScope | ✅ 五字段 Schema | ✅ 线性扫描分割 | 执行时分割+卸载 | Offloader 协议 |
| Hermes | ✅ 13 字段模板 | ❌ | 三遍裁剪+摘要化 | 迭代更新+会话分割 |
| Claude Code | ✅ compactConversation | ✅ PTL 重试裁剪 | 磁盘持久化+预算 | 五层+缓存编辑 |
| OpenAI SDK | ✅ responses.compact | ❌ | ❌ | nest_handoff_history |
| LangGraph | 外部节点 | ❌ | ❌ | Channel 快照 |

## 横向对比：Token 估算方法

| 项目 | 方法 | 精度 | 特点 |
|------|------|------|------|
| FlAgent | 字符启发式（中1.0/英0.5） | 中等 | 1.1x 安全乘数，工具调用 1.2x |
| AstrBot | 字符启发式（中0.6/英0.3） | 中等 | 图片 765 token，可信 API 值优先 |
| AgentScope | UTF-8 字节 / 4 | 低 | 所有模型统一，无子类覆盖 |
| Hermes | 字符 / 4 + 图片 1500 | 低 | 压缩器内用单独的字符/token 计算 |
| Claude Code | 字符 / 4 | 低 | 保守 4/3x 填充 |
| OpenAI SDK | 取决于实现 | 取决于 | 无内置估算 |
| LangGraph | 无 | N/A | 无内置 |
