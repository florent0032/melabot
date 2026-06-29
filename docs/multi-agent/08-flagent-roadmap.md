# FlAgent 多 Agent 开发路线图

## 当前状态总结

FlAgent 当前是一个**单 Agent 系统**：
- 单一 ReAct 循环（LLM 调用 → 工具执行 → LLM 调用 → ... → 完成）
- `HandOff` 类为空占位符
- `Capabilities` 明确声明 `multiAgent: false`, `handoff: false`, `lifecycle: false`
- Agent 不持久化——每个请求在 `agent_factory.py` 中构建
- 无 Agent 管理页面

**已实现的基础设施**：
- 12 个 LLM Provider 适配器（全部 OpenAI 兼容）
- 工具系统：11 个内置工具 + MCP 工具集成
- 会话管理：SQLite 持久化、上下文压缩、会话摘要
- 事件系统：`RunEvent` 回调（thinking, token, tool_call, tool_result, done, error）
- 前端：Chat、Providers、Usage、Advanced 面板

## Phase 1：Agent Profile 持久化与管理

**目标**：将 Agent 从"每次请求构建"变为"持久化配置实体"

### 1.1 Agent Profile 数据模型

```python
# 新增：flagent/core/agent/profile.py
class AgentProfile(BaseModel):
    id: str                    # uuid4
    name: str                  # 显示名称
    description: str | None    # 描述
    system_prompt: str         # 系统提示词
    provider_id: str | None    # 默认 provider
    model: str | None          # 默认模型
    temperature: float = 0.7
    max_tokens: int = 4096
    max_turns: int = 20
    tools: list[str] = []      # 启用的工具列表
    mcp_servers: list[str] = [] # 启用的 MCP 服务器
    metadata: dict = {}        # 扩展字段
    created_at: datetime
    updated_at: datetime
```

### 1.2 数据库表

```sql
CREATE TABLE agent_profiles (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    description  TEXT,
    system_prompt TEXT NOT NULL,
    provider_id  TEXT,
    model        TEXT,
    temperature  REAL DEFAULT 0.7,
    max_tokens   INTEGER DEFAULT 4096,
    max_turns    INTEGER DEFAULT 20,
    tools        TEXT DEFAULT '[]',       -- JSON 数组
    mcp_servers  TEXT DEFAULT '[]',       -- JSON 数组
    metadata     TEXT DEFAULT '{}',
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
```

### 1.3 Agent Profile CRUD API

```python
# 新增：flagent/server/routers/agents.py
@router.get("/api/agents")           # 列出所有 Agent Profile
@router.post("/api/agents")          # 创建
@router.get("/api/agents/{id}")      # 获取
@router.put("/api/agents/{id}")      # 更新
@router.delete("/api/agents/{id}")   # 删除
```

### 1.4 前端 Agent 管理页面

```
/dashboard/agents           → Agent 列表页
/dashboard/agents/new       → 创建 Agent
/dashboard/agents/[id]      → 编辑 Agent
```

**参考项目**：
- **AstrBot**：`@register_agent` 装饰器让插件定义 Agent
- **OpenAI SDK**：`Agent` 类的 `clone()` 方法支持快速复制

---

## Phase 2：Agent-as-Tool（Agent 即工具）

**目标**：将子 Agent 包装为工具，主 Agent 通过工具调用委托任务

### 2.1 核心设计

```python
# 新增：flagent/core/agent/agent_tool.py
class AgentTool(Tool):
    """将 Agent 包装为工具"""

    def __init__(self, profile: AgentProfile, parent_agent: Agent):
        super().__init__(
            name=f"call_{profile.name}",
            description=profile.description or f"调用 {profile.name} Agent",
            parameters={
                "task": {"type": "string", "description": "委托的任务描述"},
            },
        )
        self.profile = profile
        self.parent_agent = parent_agent

    async def execute(self, args, context):
        # 1. 从 profile 构建子 Agent
        child_agent = build_agent_from_profile(self.profile)

        # 2. 创建子 AgentRunner
        child_runner = AgentRunner(child_agent)

        # 3. 执行子任务
        result = await child_runner.run(
            message=args["task"],
            session=None,  # 子 Agent 使用独立会话
        )

        # 4. 返回结果摘要给父 Agent
        return result.final_response
```

### 2.2 工具注册

```python
# 修改：flagent/server/streaming/agent_factory.py
def build_agent(req, provider_id, model):
    agent = Agent(...)

    # 将 Agent Profile 列表转为 AgentTool
    for profile in agent_profiles:
        if profile.id in enabled_agent_ids:
            tool = AgentTool(profile, parent_agent=agent)
            agent.tools.append(tool)

    return agent
```

### 2.3 ChatRequest 扩展

```python
# 修改：flagent/server/schemas/chat.py
class ChatRequest(BaseModel):
    ...
    agent_profile_id: str | None = None       # 使用哪个 Agent Profile
    enabled_sub_agents: list[str] | None = None  # 启用哪些子 Agent
```

**参考项目**：
- **AstrBot**：`HandoffTool` 完全匹配此模式
- **OpenAI SDK**：`Agent.as_tool()` 将 Agent 转换为 FunctionTool
- **Claude Code**：`AgentTool` 生成子 Agent 执行任务

---

## Phase 3：Handoff（控制权转移）

**目标**：实现 Agent 间的控制权转移，主 Agent 将对话交给专业 Agent

### 3.1 HandOff 实现

```python
# 修改：flagent/core/agent/handoff.py
class HandOff:
    """控制权转移"""

    def __init__(self, target_profile: AgentProfile):
        self.target_profile = target_profile

    async def execute(self, current_context, user_message):
        # 1. 构建目标 Agent
        target_agent = build_agent_from_profile(self.target_profile)

        # 2. 创建新 Runner，传入当前会话历史
        runner = AgentRunner(target_agent)

        # 3. 目标 Agent 接管对话
        result = await runner.run(
            message=user_message,
            session=current_context.session,  # 共享会话
        )

        return result
```

### 3.2 Handoff 工具注册

```python
# 在 AgentProfile 中增加 handoffs 字段
class AgentProfile(BaseModel):
    ...
    handoffs: list[str] = []  # 可转移到的 Agent Profile ID 列表

# Agent 构建时自动注册 handoff 工具
for handoff_id in profile.handoffs:
    target = get_profile(handoff_id)
    agent.tools.append(HandoffTool(target))
```

### 3.3 前端支持

```typescript
// 新增事件类型
interface StreamEvent {
    ...
    handoff?: {
        from_agent: string;
        to_agent: string;
        reason: string;
    };
}
```

**参考项目**：
- **OpenAI SDK**：`Handoff` 数据类 + `handoff()` 工厂函数
- **AstrBot**：`HandoffTool` 模式（Agent-as-Tool 而非控制权转移）

---

## Phase 4：生命周期 Hooks 与事件总线

**目标**：实现 Agent 生命周期钩子和跨 Agent 事件通知

### 4.1 生命周期 Hooks

```python
# 修改：flagent/core/agent/hook.py
class AgentHook:
    async def on_agent_start(self, agent, context): ...
    async def on_agent_end(self, agent, result): ...
    async def on_tool_call(self, agent, tool_name, args): ...
    async def on_tool_result(self, agent, tool_name, result): ...
    async def on_handoff(self, from_agent, to_agent): ...
    async def on_llm_start(self, agent, messages): ...
    async def on_llm_end(self, agent, response): ...
```

### 4.2 事件总线

```python
# 新增：flagent/core/events/bus.py
class EventBus:
    """异步事件总线"""
    _handlers: dict[str, list[Callable]]

    def on(self, event_type: str, handler: Callable): ...
    async def emit(self, event_type: str, data: dict): ...
```

### 4.3 事件类型

```python
class EventType(Enum):
    AGENT_START = "agent_start"
    AGENT_END = "agent_end"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    HANDOFF = "handoff"
    SUB_AGENT_SPAWN = "sub_agent_spawn"
    SUB_AGENT_COMPLETE = "sub_agent_complete"
    LLM_CALL = "llm_call"
    ERROR = "error"
```

**参考项目**：
- **AstrBot**：16 种 EventType，装饰器注册
- **AgentScope**：洋葱模型中间件（on_reply, on_reasoning, on_acting）
- **OpenAI SDK**：RunHooks + AgentHooks 两级钩子

---

## Phase 5：多 Agent 编排

**目标**：支持复杂的多 Agent 工作流

### 5.1 编排模式

#### 并行执行（Fan-out）

```python
async def parallel_execute(agents: list[Agent], task: str):
    """多个 Agent 并行处理同一任务"""
    tasks = [AgentRunner(a).run(task) for a in agents]
    results = await asyncio.gather(*tasks)
    return results
```

#### 顺序链（Pipeline）

```python
async def chain_execute(agents: list[Agent], initial_input: str):
    """Agent 链式执行，前一个的输出是后一个的输入"""
    current = initial_input
    for agent in agents:
        result = await AgentRunner(agent).run(current)
        current = result.final_response
    return current
```

#### 路由器（Conditional）

```python
async def route_execute(router: Agent, agents: dict[str, Agent], task: str):
    """路由器 Agent 决定将任务交给哪个专业 Agent"""
    routing = await AgentRunner(router).run(
        f"决定以下任务应该交给哪个 Agent 处理：{task}\n可选：{list(agents.keys())}"
    )
    target = parse_routing_result(routing)
    return await AgentRunner(agents[target]).run(task)
```

### 5.2 编排 API

```python
# 新增：flagent/server/routers/workflows.py
@router.post("/api/workflows")
async def create_workflow(config: WorkflowConfig):
    """创建多 Agent 工作流"""

@router.post("/api/workflows/{id}/run")
async def run_workflow(id: str, input: str):
    """执行工作流"""
```

**参考项目**：
- **LangGraph**：StateGraph + 条件路由 + Send fan-out
- **Hermes-Agent**：delegate_task + ThreadPoolExecutor 并发
- **Claude Code**：Swarm 团队 + Coordinator 模式

---

## Phase 6：高级特性

### 6.1 记忆系统增强

```python
# 参考 LangMem 三层记忆：
# 1. 长期语义记忆：向量化存储 + 语义搜索
# 2. 短期记忆：消息摘要（已有基础）
# 3. 提示词优化：自我改进（长期目标）

# 新增：flagent/core/memory/vector_store.py
class VectorStore:
    """向量存储用于语义记忆搜索"""
    async def add(self, text, metadata): ...
    async def search(self, query, top_k=5): ...
```

### 6.2 权限系统

```python
# 参考 AgentScope 五级权限：
# DEFAULT / EXPLORE / ACCEPT_EDITS / BYPASS / DONT_ASK

# 参考 OpenAI SDK Guardrails：
# InputGuardrail / OutputGuardrail / ToolInputGuardrail

# 新增：flagent/core/permissions/engine.py
class PermissionEngine:
    def check_tool_permission(self, tool, args, context) -> PermissionDecision: ...
```

### 6.3 追踪与可观测性

```python
# 参考 OpenAI SDK 追踪系统：
# trace() / agent_span() / function_span() / tool_span()

# 新增：flagent/core/tracing/
class Tracer:
    def start_trace(self, name): ...
    def start_span(self, name, parent): ...
    def end_span(self, span): ...
```

### 6.4 检查点与恢复

```python
# 参考 LangGraph 检查点系统：
# 在每个 Agent 步骤边界保存状态快照
# 支持崩溃恢复和暂停/恢复

# 参考 OpenAI SDK RunState：
# 可序列化的运行状态，支持人机交互审批
```

---

## 实施优先级

| Phase | 优先级 | 预计工作量 | 依赖 | 参考来源 |
|-------|--------|-----------|------|---------|
| **1. Agent Profile** | 🔴 高 | 1-2 周 | 无 | OpenAI SDK, AstrBot |
| **2. Agent-as-Tool** | 🔴 高 | 1-2 周 | Phase 1 | AstrBot HandoffTool |
| **3. Handoff** | 🟡 中 | 1-2 周 | Phase 2 | OpenAI SDK Handoff |
| **4. Hooks + EventBus** | 🟡 中 | 1 周 | Phase 1 | AstrBot, AgentScope |
| **5. 多 Agent 编排** | 🟡 中 | 2-3 周 | Phase 2, 3 | LangGraph, Hermes |
| **6. 高级特性** | 🟢 低 | 持续 | Phase 4, 5 | LangMem, OpenAI SDK |

## 最小可行路径

**Phase 1 → Phase 2** 是最小可行路径：
1. Phase 1 让 Agent 可配置、可持久化
2. Phase 2 让主 Agent 可以调用子 Agent

这两个 Phase 完成后，FlAgent 就具备了基本的多 Agent 能力，用户可以：
- 创建多个专业 Agent（代码助手、研究员、翻译等）
- 主 Agent 根据任务自动选择合适的子 Agent
- 子 Agent 返回结果给主 Agent 综合

后续 Phase 可以根据实际需求逐步推进。
