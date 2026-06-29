# FlAgent 渐进式开发路线

> 基于对 FlAgent 现状的全面分析，以及对兄弟项目（Hermes Agent、OpenAI Agents SDK、LangGraph、LangMem）的深度调研，制定的渐进式开发路线。

---

## 一、FlAgent 现状评估

| 能力 | 状态 | 成熟度 |
|------|------|--------|
| 多 Provider LLM (13+) | ✅ 已实现 | ⭐⭐⭐⭐ |
| ReAct Agent 运行时 | ✅ 已实现 | ⭐⭐⭐⭐ |
| SSE 流式 | ✅ 已实现 | ⭐⭐⭐⭐ |
| 三层记忆系统 | ✅ 已实现 | ⭐⭐⭐ |
| 工具系统 + MCP | ✅ 已实现 | ⭐⭐⭐⭐ |
| 渐进式工具发现 | ✅ Phase 3 | ⭐⭐⭐⭐ |
| 知识库 / 语料库 | ✅ 已实现 | ⭐⭐⭐ |
| Skills 系统 | ⚠️ 元数据就绪 | ⭐⭐ |
| 多 Agent 编排 | ⚠️ 占位 | ⭐ |
| 平台接入 | ⚠️ 占位 | ⭐ |
| 插件系统 | ⚠️ 占位 | ⭐ |
| 事件总线 | ⚠️ 占位 | ⭐ |

---

## 二、兄弟项目关键借鉴点

### 从 Hermes Agent 借鉴

- **Skills 自改进闭环**：Curator 后台维护 skill 生命周期（active/stale/archived），skill 使用中可自我优化
- **Prompt 注入防御**：上下文/记忆/cron 统一扫描威胁模式
- **渐进式上下文发现**：懒加载项目上下文文件，保护 prompt cache
- **闭环学习**：agent 从复杂任务中自主创建 skill → curator 维护 → skill 使用中自改进

### 从 OpenAI Agents SDK 借鉴

- **Handoff vs as_tool 区分**：agent 接管（handoff）vs agent 作为子程序调用（as_tool），控制流语义不同
- **四层 Guardrails**：input / output / tool-input / tool-output，可并行执行
- **Tracing 管道**：每个操作都有 Span，可插拔导出器
- **生命周期 Hooks**：on_agent_start/end, on_tool_start/end, on_handoff
- **RetryPolicy**：分类错误，自动重试 + fallback 模型

### 从 LangGraph 借鉴

- **图编排 + 持久化执行**：节点通过 channel 通信，状态可 checkpoint，支持中断恢复
- **Human-in-the-loop**：`interrupt()` 暂停 + `Command(resume=...)` 恢复
- **Durable execution**：三种持久化模式（sync/async/exit）
- **Runtime 注入**：节点声明参数自动注入，保持签名简洁

### 从 LangMem 借鉴

- **Prompt 自优化**：gradient descent 式的 prompt 迭代改进
- **后台 Reflection**：异步提取记忆 + 优化 prompt，不阻塞对话
- **结构化记忆提取**：Pydantic schema 定义记忆类型，而非纯文本
- **双路径记忆**：热路径（agent 工具调用）+ 冷路径（后台异步提取）

---

## 三、推荐的渐进式开发路线

按照 **"先内后外、先深后广"** 的原则分 4 个阶段。

---

### Phase 1：深化核心（1-2 周）— 最高优先级

**目标：** 让现有功能更健壮、更智能

| 项目 | 借鉴来源 | 说明 |
|------|----------|------|
| **1. Skill Harness 激活** | Hermes | Skill 目前只是元数据。实现触发判定 + 指令注入 + 工具集绑定，让 `/skill` 真正影响运行时 |
| **2. 生命周期 Hooks** | OpenAI SDK | 在 Agent/Runner 中添加 `on_agent_start`, `on_tool_start/end`, `on_llm_start/end` 等回调点，为后续功能奠基 |
| **3. 增强错误处理** | OpenAI SDK | 分类错误（网络/限流/模型错误），自动重试 + fallback 模型 |
| **4. Prompt 注入防御** | Hermes | 在上下文注入系统 prompt 前扫描威胁模式 |

**为什么先做这些：** 这些是后续所有高级功能的基础设施，做好了后面事半功倍。

---

### Phase 2：多 Agent 编排（2-3 周）

**目标：** 从单 Agent 升级到多 Agent 协作

| 项目 | 借鉴来源 | 说明 |
|------|----------|------|
| **1. AgentProfile CRUD** | 自有 roadmap | `/api/agents` 端点，每个 profile 有独立的 system prompt、tools、model |
| **2. Handoff 机制** | OpenAI SDK | Agent A → Agent B 的对话移交，支持 typed input、历史过滤 |
| **3. Agent-as-Tool** | OpenAI SDK | 子 Agent 作为工具调用，父 Agent 保持控制权 |
| **4. 子 Agent 运行时** | Hermes | 隔离的子 Agent，受限工具集，防止递归委派 |

**关键设计决策：** 先做 handoff（简单），再做 as_tool（需要嵌套运行时），最后做图编排。

---

### Phase 3：可观测性 + 安全（1-2 周）

**目标：** 让系统可调试、可审计

| 项目 | 借鉴来源 | 说明 |
|------|----------|------|
| **1. Tracing 系统** | OpenAI SDK | Trace → Span 树，覆盖 LLM 调用、工具执行、handoff、guardrails |
| **2. Guardrails** | OpenAI SDK | 四层防护：input/output/tool-input/tool-output |
| **3. 事件总线** | 自有 roadmap | 内部事件 pub/sub，为 WebSocket 推送和插件系统奠基 |
| **4. 记忆增强** | LangMem | 向量化语义检索 + 后台自动记忆提取 |

---

### Phase 4：平台化（2-3 周）

**目标：** 从单机 Agent 变成平台

| 项目 | 借鉴来源 | 说明 |
|------|----------|------|
| **1. 插件系统** | Hermes | 清单格式 + 加载器 + 工具注册 |
| **2. 平台适配器** | Hermes | Telegram / Discord / 飞书等，统一 adapter 接口 |
| **3. Prompt 自优化** | LangMem | 后台 Reflection：分析对话轨迹 → 优化 system prompt |
| **4. 多模态支持** | 自有 roadmap | 图片/音频输入输出 |

---

## 四、各阶段依赖关系

```
Phase 1 (深化核心)
  ├── Skill Harness ──────────────┐
  ├── Lifecycle Hooks ────────────┤
  ├── Error Handling ─────────────┤
  └── Prompt Injection Defense ───┤
                                  ▼
Phase 2 (多 Agent)
  ├── AgentProfile CRUD ──────────┐
  ├── Handoff ────────────────────┤
  ├── Agent-as-Tool ──────────────┤
  └── Sub-agent Runtime ──────────┤
                                  ▼
Phase 3 (可观测性)
  ├── Tracing ────────────────────┐
  ├── Guardrails ─────────────────┤
  ├── EventBus ───────────────────┤
  └── Memory Enhancement ─────────┤
                                  ▼
Phase 4 (平台化)
  ├── Plugin System
  ├── Platform Adapters
  ├── Prompt Self-optimization
  └── Multimodal Support
```

每个 Phase 内部的项目可以并行开发，但 Phase 之间有依赖关系（如 EventBus 是插件系统的基础，Lifecycle Hooks 是 Tracing 的基础）。
