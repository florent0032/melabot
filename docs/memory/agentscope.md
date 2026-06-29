# AgentScope Memory 架构

> 源码路径：`/home/florent/projects/agent/agentscope/`

AgentScope 没有独立的 "memory" 模块，而是将记忆能力**分布式实现**在多个组件中：AgentState、上下文压缩、工具结果截断、workspace offload、storage 持久化。

---

## 1. 核心状态：`AgentState`

文件：`src/agentscope/state/_state.py`

`AgentState`（Pydantic BaseModel）是所有 agent 记忆的中央容器：

```python
class AgentState(BaseModel):
    summary: str | list[TextBlock | DataBlock]  # 压缩摘要（旧上下文）
    context: list[Msg]                           # 活跃对话上下文
    session_id: str                              # session UUID
    reply_id: str                                # 当前回复周期 UUID
    cur_iter: int                                # 当前推理-行动循环迭代
    permission_context: PermissionContext        # session 内积累的权限规则
    tool_context: ToolContext                    # 文件读取缓存 + 激活的工具组
    tasks_context: TaskContext                   # 任务状态追踪
```

### 关键设计

- **`summary`**：压缩后的旧上下文，作为 UserMsg 插入 context 前端
- **`context`**：活跃的未压缩对话消息列表，直接送入 LLM
- 两者组合构成完整的记忆

---

## 2. 消息系统

文件：`src/agentscope/message/_base.py`, `_block.py`

消息（`Msg`）是记忆的原子单元：

```python
class Msg:
    name: str
    role: str           # user / assistant / system
    id: str             # UUID
    created_at: datetime
    finished_at: datetime
    usage: dict
    content: list[ContentBlock]  # 多态块列表
```

### ContentBlock 类型

| 类型 | 用途 |
|------|------|
| `TextBlock` | 纯文本 |
| `ThinkingBlock` | 模型推理/思考（允许 provider 特定额外字段） |
| `HintBlock` | 中间件注入的指令（API 调用时转为 user message） |
| `ToolCallBlock` | 工具调用，含状态机：PENDING → ASKING/ALLOWED → SUBMITTED → FINISHED |
| `ToolResultBlock` | 工具输出，可以是 str 或 list[TextBlock \| DataBlock] |
| `DataBlock` | 二进制/多模态内容（图片、音频），支持 Base64Source 或 URLSource |

工厂函数：`UserMsg()`, `AssistantMsg()`, `SystemMsg()`

---

## 3. 上下文压缩（核心机制）

文件：`src/agentscope/agent/_config.py`, `_agent.py`

### 配置：`ContextConfig`

```python
class ContextConfig:
    trigger_ratio: float = 0.8      # token 达到上下文窗口 80% 时触发
    reserve_ratio: float = 0.1      # 保留最近 10% token 的消息不压缩
    compression_prompt: str          # 指示模型写续接摘要的 prompt
    summary_template: str            # 结构化摘要模板
    summary_schema: dict             # SummarySchema 的 JSON Schema
    tool_result_limit: int = 3000    # 单个工具结果最大 token 数
```

### 结构化摘要：`SummarySchema`

这是 AgentScope 最值得学习的设计——用 JSON Schema 约束摘要格式：

```python
class SummarySchema:
    task_overview: str          # max 300 chars — 用户核心请求和约束
    current_state: str          # max 300 chars — 已完成的工作、创建/修改的文件
    important_discoveries: str  # max 300 chars — 技术约束、决策、错误
    next_steps: str             # max 200 chars — 具体待办、阻塞项
    context_to_preserve: str    # max 300 chars — 用户偏好、领域细节、承诺
```

**为什么用结构化摘要而不是自由文本？**
- 更稳定：格式固定，不会出现 LLM "发挥创意" 导致的格式漂移
- 可解析：下游代码可以提取特定字段（如只看 `next_steps`）
- 可模板化：通过 `summary_template` 控制最终呈现格式

### 压缩算法：`_compress_context_impl()`

```
输入：AgentState.context（消息列表）
  │
  ▼
1. 通过 model.count_tokens() 计算当前 token 数
  │
  ▼
2. 低于阈值（trigger_ratio × context_size）？→ 跳过
  │
  ▼
3. 分割上下文
  │  _split_context_for_compression():
  │  - 从末尾向前累积 token，找到保留 reserve_ratio × context_size
  │    token 的分割点
  │  - 边界消息可在 content-block 级别分割
  │  - 注意保持 tool_call/tool_result 配对完整
  │
  ▼
4. 构建压缩请求
  │  system prompt + 已有摘要 + 待压缩消息 + compression_prompt
  │
  ▼
5. 调用 model.generate_structured_output(SummarySchema)
  │  → 结构化 JSON 摘要
  │
  ▼
6. 如果压缩请求本身超上下文 → 逐条丢弃最旧消息直到能放下
  │
  ▼
7. 格式化结果 → 存入 state.summary
  │
  ▼
8. 如果有 Offloader → 将压缩消息 offload 到 workspace
  │  在摘要中附加文件路径提醒
  │
  ▼
9. 清理被压缩消息的文件读取缓存
  │
  ▼
10. state.context = 仅保留的最近消息
```

### 触发点

压缩在每个推理步骤开始时调用（`await self.compress_context()`），在模型被调用之前。

### 增量压缩

每次压缩周期保留已有摘要并在此基础上更新，创建压缩上下文的链式结构。

### 优雅降级

- 如果压缩请求本身超上下文：逐条丢弃最旧消息
- 如果 reserve_ratio 太大：回退到 0
- 永远不会因为压缩而崩溃

---

## 4. 工具结果压缩

文件：`src/agentscope/agent/_agent.py`（方法 `_split_tool_result_for_compression`）

超过 `tool_result_limit`（默认 3000 token）的单个工具结果被截断：

```
工具结果（原始）
  │
  ▼
1. 从末尾扫描 output blocks，累积 token 找边界
  │
  ▼
2. TextBlock 边界：按字符比例截断
  │
  ▼
3. 分割为：
  ├─ reserved_tool_result → 留在 context 中
  └─ offload_tool_result → 持久化到 workspace
  │
  ▼
4. 在 reserved 结果末尾追加：
   "<<<TRUNCATED>>> 完整输出见: {file_path}"
```

---

## 5. Workspace Offloading

### 协议：`Offloader`

文件：`src/agentscope/workspace/_offload_protocol.py`

```python
class Offloader(Protocol):
    def offload_context(session_id, msgs) -> str       # 持久化压缩的对话上下文
    def offload_tool_result(session_id, tool_result) -> str  # 持久化截断的工具结果
```

### `LocalWorkspace` 实现

| 内容 | 存储路径 | 格式 |
|------|----------|------|
| 对话上下文 | `{workdir}/sessions/{session_id}/context.jsonl` | JSONL 追加 |
| 工具结果 | `{workdir}/sessions/{session_id}/tool_result-{id}.txt` | 纯文本 |
| Base64 数据 | `{workdir}/data/{sha256_hash}.{ext}` | 原始文件 |

Base64 编码的 `DataBlock` 内容被提取为文件，替换为 URL 引用。

Agent 的 system prompt 包含 workspace 指令，告诉 agent 被 offload 的文件在哪里。

三种 workspace 后端：`LocalWorkspace`、`DockerWorkspace`、`E2BWorkspace`

---

## 6. Storage 持久化

文件：`src/agentscope/app/storage/`

### `StorageBase` 抽象类

| 方法 | 用途 |
|------|------|
| `upsert_session()` / `update_session_state()` | 持久化完整 AgentState（context, summary, tool_context, permission_context） |
| `upsert_message()` / `get_message()` / `list_messages()` | 单条消息持久化 |

### Redis 实现

`SessionRecord`（嵌入 `AgentState`）作为 JSON 字符串存储，key 为 user/session IDs，支持 TTL 过期。

---

## 7. 中间件扩展点

文件：`src/agentscope/middleware/_base.py`

| Hook | 模式 | 用途 |
|------|------|------|
| `on_compress_context` | 洋葱模式 | 包裹压缩逻辑，允许覆盖或增强 |
| `on_system_prompt` | 转换模式 | 修改 system prompt（含压缩摘要） |
| `on_reasoning` | 注入模式 | 推理前向 context 注入内容 |

### `ToolOffloadMiddleware`

具体实现：
- 长时间运行的工具调用超时后 offload 到后台任务
- 后台任务完成时，将结果作为 `HintBlock` 注入 `agent.state.context`
- 可在 session 空闲时重新触发 agent 回复

---

## 8. 记忆流动全景

```
_prepare_model_input() 组装每次 LLM 调用的完整 context：

[SystemMsg(system_prompt)]
[UserMsg(state.summary)]     ← 压缩摘要（如果有）
[...state.context]            ← 活跃对话消息
```

```
用户消息到达 (observe / reply)
  │
  ▼
消息深拷贝 → 追加到 state.context
  │
  ▼
推理-行动循环开始
  │
  ├─ compress_context()          ← 每个推理步骤前
  │    └─ 触发条件：token > trigger_ratio × context_size
  │
  ├─ 模型调用（组装后的 messages + tool schemas）
  │
  ├─ 模型输出 → _save_to_context()
  │
  ├─ 工具执行 → 可能截断/offload → 保存到 context
  │
  └─ 循环直到回复完成
  │
  ▼
SessionManager / StorageBase 持久化完整状态
```

---

## 9. 关键设计特点

| 特点 | 说明 |
|------|------|
| **无独立 Memory 类** | 记忆就是 AgentState，分布在 summary（压缩）和 context（活跃）中 |
| **Token 感知压缩** | 使用实际 token 计数（非字符计数）决定何时/如何压缩 |
| **结构化摘要** | JSON Schema 约束，而非自由文本，确保一致性和可解析性 |
| **增量压缩** | 每次压缩保留并更新已有摘要，形成链式结构 |
| **优雅降级** | 压缩本身溢出时逐条丢弃最旧消息 |
| **工具结果独立预算** | 单个工具结果有独立 token 预算（3000），与整体上下文压缩解耦 |
| **文件缓存一致性** | 压缩时清理 ToolContext 文件缓存，仅保留 context 中仍引用的文件 |
| **Offload-then-reference** | 压缩/截断内容持久化到 workspace，注入文件路径引用，agent 可用标准文件工具检索 |
