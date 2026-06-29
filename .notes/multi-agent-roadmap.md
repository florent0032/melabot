# FlAgent 多 Agent（SubAgent）渐进式开发路线图

## 一、现状分析

### 已有的基础设施

FlAgent 已经为多 Agent 预留了大量接口，但核心逻辑尚未实现：

| 组件 | 状态 | 说明 |
|---|---|---|
| `HandOff` 类 | 🔴 空壳 | `class HandOff: ...` |
| `AgentHook.on_handoff()` | 🟢 接口就绪 | 参数：from_agent, to_agent |
| `RunHooks.on_handoff()` | 🟢 接口就绪 | 同上 |
| `StreamEvent("handoff")` | 🟢 Schema 就绪 | `data: {fromAgent, toAgent, reason}` |
| `StreamEvent("agent_switch")` | 🟢 Schema 就绪 | `data: {agentId}` |
| `StreamEvent.agentId` | 🟢 字段就绪 | 每个事件可携带 agentId |
| `ChatRequest.agentProfileId` | 🟢 字段就绪 | 预留 agent 配置选择 |
| `Capabilities.multiAgent` | 🟡 = False | 前端据此显示"未实现" |
| `Capabilities.handoff` | 🟡 = False | 同上 |
| Agent 的 `_fallback_providers` | 🟢 已实现 | 模型降级链（可复用于 agent 切换） |

### 核心缺失

1. **没有 SubAgent 概念**：Agent 是扁平的，无法创建子 Agent
2. **没有编排器**：AgentRunner 只支持单 Agent 的线性循环
3. **没有上下文传递**：Agent 之间无法共享或传递消息
4. **没有结果汇聚**：无法将多个 Agent 的输出合并

---

## 二、兄弟项目的多 Agent 模式研究

### OpenAI Agents SDK — Handoff 模式

```
用户 → Triage Agent → [handoff] → Sales Agent
                                  → Support Agent
```

**核心思想**：Agent 可以声明 `handoffs` 列表，运行时 LLM 决定切换到哪个 Agent。切换时**传递完整对话历史**，新 Agent 接手后继续。

**关键 API**：
```python
triage = Agent(name="Triage", handoffs=[sales, support])
result = Runner.run(triage, "我想退货")
# LLM 决定 handoff → support，对话历史传递给 support
```

**FlAgent 适配度**：⭐⭐⭐⭐⭐（最匹配，HandOff 已预留）

### Claude Code — SubAgent 模式

```
主 Agent → spawn SubAgent(task="搜索代码") → 返回结果
         → spawn SubAgent(task="运行测试") → 返回结果
```

**核心思想**：主 Agent 把子任务委派给独立的 SubAgent，SubAgent 有自己的上下文窗口，完成后返回结果给主 Agent。**上下文隔离**是关键——SubAgent 不共享主 Agent 的对话历史。

**关键 API**：
```python
Agent(prompt="搜索所有 TODO", subagent_type="Explore")
```

**FlAgent 适配度**：⭐⭐⭐⭐（需要新增 SubAgent 工具）

### AutoGen — 对话编排模式

```
GroupChat(
    agents=[Coder, Reviewer, PM],
    speaker_selection="auto",  # LLM 选择下一个发言者
    max_round=10
)
```

**核心思想**：多个 Agent 在一个"群聊"中轮流发言，由编排器（GroupChatManager）决定下一个发言者。每个 Agent 看到完整的对话历史。

**FlAgent 适配度**：⭐⭐⭐（需要较大改造）

### CrewAI — 角色任务模式

```
Crew(
    agents=[Researcher, Writer],
    tasks=[research_task, write_task],
    process="sequential"  # 或 hierarchical
)
```

**核心思想**：Agent 有明确的角色（role）、目标（goal）、背景（backstory）。任务按顺序或层级执行，前一个任务的输出作为下一个任务的输入。

**FlAgent 适配度**：⭐⭐⭐（需要新增任务系统）

### LangGraph — 图编排模式

```
StateGraph()
    .add_node("agent1", agent1_fn)
    .add_node("agent2", agent2_fn)
    .add_edge("agent1", "agent2")
    .add_conditional_edges("agent1", routing_fn)
```

**核心思想**：Agent 是图中的节点，边定义流转逻辑。支持条件路由、循环、并行分支。状态在节点间传递。

**FlAgent 适配度**：⭐⭐（过于重型，不适合渐进式）

---

## 三、FlAgent 的渐进式路线

### 设计原则

1. **渐进式**：每个阶段独立可用，不破坏现有功能
2. **复用优先**：最大化利用已有的 Hook、Event、SSE 基础设施
3. **两种模式并存**：Handoff（传递历史）+ SubAgent（隔离上下文）
4. **向后兼容**：单 Agent 场景不受影响

### 总览

```
Phase 0: Handoff 基础        ← 最小改动，验证架构
Phase 1: SubAgent 工具       ← 上下文隔离的子任务委派
Phase 2: Agent 编排器        ← 多 Agent 协作编排
Phase 3: Agent Profile 系统  ← 可视化配置 Agent 角色
Phase 4: 高级编排            ← 并行、条件路由、循环
```

---

## 四、Phase 0：Handoff 基础

### 目标

实现最基础的 Agent 切换：主 Agent 在对话中决定切换到另一个 Agent，传递对话历史。

### 核心思想

**借鉴 OpenAI Agents SDK 的 Handoff 模式**。Agent 可以声明可切换的目标 Agent 列表，运行时 LLM 决定是否切换。

### 需要修改的文件

| 文件 | 修改内容 |
|---|---|
| `core/agent/handoff.py` | 实现 HandOff 数据类：target_agent, reason, transfer_context |
| `core/agent/agent.py` | 添加 `handoffs: List[Agent]` 属性，添加 `add_handoff()` 方法 |
| `core/agent/runner.py` | 在 run 循环中检测 handoff 决策，切换 Agent 并继续 |
| `core/agent/run_loop.py` | `run_single_step()` 返回 handoff 指令时特殊处理 |
| `server/streaming/runner_stream.py` | 发射 `handoff` 和 `agent_switch` SSE 事件 |
| `server/schemas/common.py` | `Capabilities.handoff = True` |

### 详细设计

#### 1. HandOff 数据类

```python
# core/agent/handoff.py
from dataclasses import dataclass
from typing import Any

@dataclass
class HandOff:
    """Agent 切换指令。"""
    target_agent: str          # 目标 Agent 名称
    reason: str = ""           # 切换原因（LLM 生成）
    transfer_context: bool = True  # 是否传递对话历史

    def to_dict(self) -> dict:
        return {
            "target_agent": self.target_agent,
            "reason": self.reason,
            "transfer_context": self.transfer_context,
        }
```

#### 2. Agent 添加 handoffs

```python
# core/agent/agent.py
class Agent:
    def __init__(self, ..., handoffs: List["Agent"] | None = None):
        self.handoffs: dict[str, Agent] = {}
        if handoffs:
            for h in handoffs:
                self.handoffs[h.name] = h

    def add_handoff(self, target: "Agent") -> None:
        self.handoffs[target.name] = target

    def get_handoff_tools(self) -> List[dict]:
        """生成 handoff 工具的 schema，注入 LLM 的 tools 列表。"""
        if not self.handoffs:
            return []
        return [{
            "type": "function",
            "function": {
                "name": "handoff_to_agent",
                "description": "将对话转交给另一个专业 Agent 处理。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "target": {
                            "type": "string",
                            "enum": list(self.handoffs.keys()),
                            "description": "目标 Agent 名称",
                        },
                        "reason": {
                            "type": "string",
                            "description": "转交原因",
                        },
                    },
                    "required": ["target"],
                },
            },
        }]
```

#### 3. Runner 检测 handoff

```python
# core/agent/run_loop.py
async def run_single_step(...):
    # ... 现有逻辑 ...

    # 检测 handoff 工具调用
    for tub in tool_parts:
        if tub.name == "handoff_to_agent":
            target = tub.input.get("target")
            reason = tub.input.get("reason", "")
            return CurrentStepResponse(
                messages=new_messages,
                event="handoff",
                handoff=HandOff(target_agent=target, reason=reason),
            )

    # ... 现有逻辑 ...
```

```python
# core/agent/runner.py
async def run(self, ...):
    while tries < agent.config.maxTurns:
        response = await run_single_step(...)

        if response.event == "handoff":
            # 触发 hook
            await fire_hooks(hooks, agent.hook, "on_handoff", hook_ctx,
                from_agent=agent.name, to_agent=response.handoff.target_agent)

            # 切换 Agent
            target_agent = agent.handoffs.get(response.handoff.target_agent)
            if target_agent:
                agent = target_agent
                # 对话历史保留在 conversation 中，继续循环
                continue

        # ... 现有逻辑 ...
```

#### 4. SSE 事件

```python
# server/streaming/runner_stream.py
if ev.type == "handoff":
    return [
        nxt("handoff", ev.data, session_id),
        nxt("status", {"phase": "handoff", "detail": f"转交给 {ev.data['toAgent']}…"}, session_id),
    ]
```

### 前端改动

- `message-bubble.tsx`：渲染 handoff 事件为"转交给 XX Agent"的提示卡片
- `chat-view.tsx`：`useChat` hook 处理 `handoff` 事件类型
- `status-indicator.tsx`：新增 `handoff` 状态动画

---

## 五、Phase 1：SubAgent 工具

### 目标

主 Agent 可以将子任务委派给独立的 SubAgent，SubAgent 有自己的上下文，完成后返回结果。

### 核心思想

**借鉴 Claude Code 的 SubAgent 模式**。SubAgent 是一个独立的 Agent 实例，有自己的 system prompt、工具集和上下文窗口。主 Agent 通过一个特殊的 `delegate_to_agent` 工具调用 SubAgent。

### 需要修改的文件

| 文件 | 修改内容 |
|---|---|
| `core/agent/agent.py` | 新增 `SubAgent` 类或 `create_subagent()` 方法 |
| `core/tools/subagent_tool.py` | **新增**：SubAgentTool，封装子任务委派 |
| `core/agent/runner.py` | 支持嵌套 run（SubAgent 的 run 嵌套在主 Agent 的工具执行中） |
| `server/streaming/agent_factory.py` | `build_agent()` 支持创建 SubAgent |
| `server/schemas/chat.py` | ChatRequest 新增 `subAgents` 配置 |
| `server/schemas/common.py` | `Capabilities.multiAgent = True` |

### 详细设计

#### 1. SubAgentTool

```python
# core/tools/subagent_tool.py
class SubAgentTool(Tool):
    """将子任务委派给独立的 SubAgent 执行。"""

    def __init__(self, agent_factory, on_event=None):
        self._agent_factory = agent_factory  # 创建 SubAgent 的工厂函数
        self._on_event = on_event

    @property
    def name(self) -> str:
        return "delegate_to_agent"

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "agent_name": {
                    "type": "string",
                    "description": "要委派的 Agent 名称",
                },
                "task": {
                    "type": "string",
                    "description": "要委派的具体任务描述",
                },
                "context": {
                    "type": "string",
                    "description": "传递给 SubAgent 的额外上下文信息",
                },
            },
            "required": ["agent_name", "task"],
        }

    async def execute(self, params):
        agent_name = params["agent_name"]
        task = params["task"]
        context = params.get("context", "")

        # 1. 创建 SubAgent（独立的 Agent 实例）
        sub_agent = await self._agent_factory(agent_name)

        # 2. 构建 SubAgent 的 prompt
        sub_prompt = f"{task}"
        if context:
            sub_prompt = f"## 上下文\n{context}\n\n## 任务\n{task}"

        # 3. 独立运行 SubAgent（有自己的上下文窗口）
        runner = AgentRunner()
        sub_ctx = RunContextWrapper(context={})
        result = await runner.run(
            prompt=sub_prompt,
            agent=sub_agent,
            context=sub_ctx,
            stream=False,  # SubAgent 不流式输出
        )

        # 4. 返回结果给主 Agent
        final_output = ""
        for msg in reversed(result.messages):
            if msg.role == "assistant":
                for block in msg.content:
                    if hasattr(block, "text"):
                        final_output = block.text
                        break
                if final_output:
                    break

        return {
            "agent": agent_name,
            "task": task,
            "result": final_output,
            "token_usage": {
                "input": result.tokenUsage.input_tokens,
                "output": result.tokenUsage.output_tokens,
            },
        }
```

#### 2. Agent 创建 SubAgent

```python
# core/agent/agent.py
class Agent:
    def create_subagent(
        self,
        name: str,
        instruction: str,
        tools: List[Tool] | None = None,
        model: str | None = None,
    ) -> "Agent":
        """创建一个子 Agent，共享 provider 但有独立的配置。"""
        return Agent(
            name=name,
            provider=self.provider,  # 共享 provider
            model=model or self.model,
            instruction=instruction,
            tools=tools,
            config=AgentConfig(
                maxTurns=10,  # SubAgent 默认更少的轮次
                maxTokens=3000,
            ),
        )
```

#### 3. SSE 事件扩展

SubAgent 执行期间，主 Agent 的 SSE 流中插入 SubAgent 的进度事件：

```python
# 新增事件类型
"subagent_start",   # data: {agentName, task}
"subagent_end",     # data: {agentName, result, tokenUsage}
```

### 前端改动

- 新增 `subagent-card.tsx`：显示 SubAgent 的执行状态和结果
- `message-bubble.tsx`：渲染 `delegate_to_agent` 工具调用为可展开的 SubAgent 卡片

---

## 六、Phase 2：Agent 编排器

### 目标

支持多 Agent 按预定义的工作流协作，包括顺序执行、结果传递、最终汇聚。

### 核心思想

**借鉴 CrewAI 的任务编排模式**。定义一个 Orchestrator（编排器），它持有多个 Agent 和任务列表，按顺序或条件执行。

### 需要修改的文件

| 文件 | 修改内容 |
|---|---|
| `core/agent/orchestrator.py` | **新增**：Orchestrator 编排器 |
| `core/agent/workflow.py` | **新增**：Workflow 任务流定义 |
| `server/routers/chat.py` | 支持编排模式的 chat 请求 |
| `server/streaming/runner_stream.py` | 支持编排模式的 SSE 流 |
| `server/schemas/chat.py` | 新增 `OrchestrationRequest` |

### 详细设计

#### 1. Workflow 定义

```python
# core/agent/workflow.py
@dataclass
class WorkflowStep:
    agent_name: str           # 执行的 Agent
    task_template: str        # 任务模板（可用 {prev_result} 引用上一步结果）
    tools: List[str] | None = None  # 限定可用工具
    max_turns: int = 10

@dataclass
class Workflow:
    name: str
    steps: List[WorkflowStep]
    description: str = ""
```

#### 2. Orchestrator

```python
# core/agent/orchestrator.py
class Orchestrator:
    def __init__(self, workflow: Workflow, agent_factory, on_event=None):
        self.workflow = workflow
        self.agent_factory = agent_factory
        self._on_event = on_event

    async def run(self, initial_input: str) -> OrchestratorResult:
        prev_result = initial_input
        all_results = []

        for i, step in enumerate(self.workflow.steps):
            # 1. 创建 Agent
            agent = await self.agent_factory(step.agent_name)

            # 2. 构建任务（替换模板变量）
            task = step.task_template.format(
                prev_result=prev_result,
                input=initial_input,
            )

            # 3. 执行
            runner = AgentRunner()
            result = await runner.run(
                prompt=task,
                agent=agent,
                context=RunContextWrapper(context={}),
            )

            # 4. 提取结果
            prev_result = self._extract_output(result)
            all_results.append({
                "step": i,
                "agent": step.agent_name,
                "result": prev_result,
            })

        return OrchestratorResult(
            final_output=prev_result,
            steps=all_results,
        )
```

#### 3. SSE 流

编排模式下，SSE 流包含多个 Agent 的事件，每个事件携带 `agentId`：

```
event: status
data: {"phase": "orchestrating", "detail": "Step 1/3: 研究中...", "agentId": "researcher"}

event: text_delta
data: {"text": "...", "agentId": "researcher"}

event: status
data: {"phase": "orchestrating", "detail": "Step 2/3: 写作中...", "agentId": "writer"}

event: text_delta
data: {"text": "...", "agentId": "writer"}
```

---

## 七、Phase 3：Agent Profile 系统

### 目标

用户可以在 Dashboard 中配置不同的 Agent 角色（Profile），每个 Profile 包含独立的 system prompt、工具集、模型选择。

### 需要修改的文件

| 文件 | 修改内容 |
|---|---|
| `server/schemas/advanced.py` | 新增 `AgentProfileDTO` |
| `server/services/agent_profile_service.py` | **新增**：Agent Profile CRUD |
| `server/routers/agents.py` | **新增**：Agent Profile API 路由 |
| `.config/agent_profiles.json` | **新增**：Profile 配置文件 |
| `dashboard/.../components/advanced/panels.tsx` | 新增 Agents 面板 |
| `dashboard/.../lib/types.ts` | 新增 `AgentProfile` 类型 |
| `dashboard/.../lib/api.ts` | 新增 Agent Profile API |

### Agent Profile 结构

```json
{
    "id": "researcher",
    "name": "研究员",
    "description": "擅长深度研究和信息收集",
    "systemPrompt": "你是一个专业的研究员...",
    "model": "glm-4-flash",
    "provider": "zhipu",
    "tools": ["read_file", "grep_file", "kb_search", "delegate_to_agent"],
    "toolsets": ["File System", "Knowledge Base"],
    "handoffs": ["writer", "coder"],
    "maxTurns": 15,
    "temperature": 0.3,
    "icon": "🔍"
}
```

### ChatRequest 扩展

```python
class ChatRequest(BaseModel):
    # ... 现有字段 ...
    agentProfileId: Optional[str] = None  # 已预留，现在启用
```

---

## 八、Phase 4：高级编排

### 目标

支持更复杂的多 Agent 编排模式：并行执行、条件路由、循环、人工审批。

### 模式

#### 并行执行

```python
# 多个 Agent 同时执行，结果汇聚
results = await asyncio.gather(
    agent_factory("researcher").run("研究 A"),
    agent_factory("researcher").run("研究 B"),
    agent_factory("analyst").run("分析 C"),
)
```

#### 条件路由

```python
# 根据上一步结果选择下一个 Agent
if "代码" in prev_result:
    next_agent = "coder"
elif "文档" in prev_result:
    next_agent = "writer"
else:
    next_agent = "reviewer"
```

#### 人工审批

```python
# 在关键步骤暂停，等待用户确认
if step.requires_approval:
    yield StreamEvent("approval_required", {"step": i, "proposal": prev_result})
    # 等待前端 approval 事件
```

---

## 九、渐进式修改清单

### Phase 0（预计 2-3 天）

```
修改：
  core/agent/handoff.py          ← 从空壳实现为数据类
  core/agent/agent.py            ← 添加 handoffs 属性 + get_handoff_tools()
  core/agent/run_loop.py         ← 检测 handoff 工具调用
  core/agent/runner.py           ← handoff 时切换 Agent
  core/agent/__init__.py         ← 导出新类
  server/streaming/runner_stream.py ← 发射 handoff SSE 事件
  server/schemas/common.py       ← Capabilities.handoff = True

新增：无
前端：
  components/chat/message-bubble.tsx  ← 渲染 handoff 卡片
  hooks/use-chat.ts                   ← 处理 handoff 事件
```

### Phase 1（预计 3-5 天）

```
修改：
  core/agent/agent.py            ← 添加 create_subagent()
  core/agent/runner.py           ← 支持嵌套 run
  server/streaming/agent_factory.py ← 支持创建 SubAgent
  server/streaming/runner_stream.py ← 发射 subagent 事件
  server/schemas/chat.py         ← 新增 subagent 相关事件类型
  server/schemas/common.py       ← Capabilities.multiAgent = True

新增：
  core/tools/subagent_tool.py    ← SubAgentTool

前端：
  components/chat/subagent-card.tsx  ← SubAgent 执行卡片
```

### Phase 2（预计 5-7 天）

```
修改：
  server/routers/chat.py         ← 支持编排模式
  server/streaming/runner_stream.py ← 编排模式 SSE 流
  server/schemas/chat.py         ← OrchestrationRequest

新增：
  core/agent/orchestrator.py     ← 编排器
  core/agent/workflow.py         ← 工作流定义

前端：
  components/chat/workflow-progress.tsx ← 工作流进度条
```

### Phase 3（预计 3-5 天）

```
修改：
  server/schemas/advanced.py     ← AgentProfileDTO
  dashboard/.../components/advanced/panels.tsx ← Agents 面板

新增：
  server/services/agent_profile_service.py
  server/routers/agents.py
  .config/agent_profiles.json
```

### Phase 4（预计 5-7 天）

```
修改：
  core/agent/orchestrator.py     ← 并行、条件路由、循环
  server/streaming/runner_stream.py ← 人工审批事件

新增：
  core/agent/parallel_runner.py  ← 并行执行器
```

---

## 十、核心设计思想总结

### 1. 两种 Agent 切换模式并存

| 模式 | 上下文 | 适用场景 |
|---|---|---|
| **Handoff** | 传递完整历史 | 同一任务的不同专业阶段（如分诊→专家） |
| **SubAgent** | 独立上下文 | 子任务委派（如搜索、测试、代码审查） |

### 2. Agent-as-Tool vs Agent-as-Peer

- **Agent-as-Tool**（Phase 1）：SubAgent 是主 Agent 的工具，主 Agent 等待结果
- **Agent-as-Peer**（Phase 0/2）：Agent 之间是对等的，通过 handoff 切换或编排器协调

### 3. 事件驱动的可观测性

所有多 Agent 行为都通过已有的 Hook + Event + SSE 管道暴露：

```
Agent 切换 → on_handoff hook → handoff SSE 事件 → 前端卡片
SubAgent 启动 → on_agent_start hook → subagent_start SSE → 前端进度
编排进度 → status SSE → 前端进度条
```

### 4. 渐进式破坏最小

- Phase 0 只修改 `handoff.py`（空壳→实现）和 `runner.py`（添加 handoff 检测）
- Phase 1 新增一个工具文件，修改 runner 支持嵌套
- 单 Agent 场景完全不受影响（handoffs 为空时不触发任何新逻辑）

### 5. 复用已有的 LLM 调用链

SubAgent 和编排器都复用 `AgentRunner.run()` → `run_single_step()` → `provider.chat()` 的完整链路，包括重试、错误分类、工具执行、上下文压缩。不需要重新实现 LLM 调用逻辑。
