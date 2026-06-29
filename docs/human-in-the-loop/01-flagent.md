# FlAgent HITL 实现分析

## 结论：零 HITL 实现

FlAgent 当前没有任何 Human-in-the-Loop 机制。工具执行是无条件的，Agent 运行是单次通过的。

## 现有相关代码（均未用于 HITL）

### AgentHook（已定义但未调用）

```python
# flagent/core/agent/hook.py
class AgentHook:
    async def on_agent_start(self, context): ...   # line 9
    async def on_tool_call(self, context): ...      # line 15
    async def on_tool_end(self, context): ...       # line 21
    async def on_agent_end(self, context): ...      # line 27

    # 问题：
    # 1. 这些钩子只接收 context，返回 None
    # 2. 不能阻塞或延迟工具执行
    # 3. 不能返回批准/拒绝决策
    # 4. 不能注入用户反馈
    # 5. 从未在 runner 或 run_loop 中被调用
```

### RunEvent（无 HITL 事件类型）

```python
# flagent/core/agent/events.py (lines 18-29)
RunEventType = Literal[
    "thinking", "token", "tool_call", "tool_result",
    "reconnecting", "persisting", "compacting",
    "usage", "done", "error"
]
# 缺失：awaiting_approval, paused, interrupted, user_input_required
```

### ToolExecutor（无审批门控）

```python
# flagent/core/tools/tool_executor.py (lines 23-33)
async def execute_single_tool(tool_call, registry):
    tool = registry.get(tool_call.name)
    result = await tool.handler(tool_call.arguments)  # 直接执行，无检查
    return result
```

### SSE 协议（单向）

```python
# flagent/server/schemas/chat.py (lines 26-39)
StreamEventType = Literal[
    "start", "thinking", "token", "tool_call", "tool_result",
    "usage", "done", "error", "handoff", "agent_switch"
]
# 无双向通道：客户端只能接收事件，不能向运行中的 Agent 发送反馈
```

## 路线图中的 HITL 相关规划

### Phase 6.2：权限系统

```python
# docs/multi-agent/08-flagent-roadmap.md (lines 355-367)
# 参考 AgentScope 五级权限模式
class PermissionEngine:
    def check_tool_permission(self, tool, args, context) -> PermissionDecision:
        ...
```

### Phase 6.4：检查点与恢复

```python
# docs/multi-agent/08-flagent-roadmap.md (lines 382-391)
# 参考 LangGraph 和 OpenAI SDK RunState
# "支持人机交互审批"
```

## 对 FlAgent 的实施建议

### 最小可行 HITL：工具审批

```python
# 1. 扩展 Tool 基类
class Tool:
    ...
    needs_approval: bool | Callable = False  # 新增

# 2. 扩展 RunEvent
RunEventType = Literal[..., "awaiting_approval", "user_decision"]

# 3. 修改 ToolExecutor
async def execute_single_tool(tool_call, registry, on_approval=None):
    tool = registry.get(tool_call.name)
    if tool.needs_approval:
        decision = await on_approval(tool_call)  # 暂停等待用户
        if not decision.approved:
            return ToolResult(content="用户拒绝了此操作")
    return await tool.handler(tool_call.arguments)

# 4. 双向 SSE
# 客户端 → 服务器：POST /api/chat/{sessionId}/decision
# 服务器 → 客户端：SSE event type="awaiting_approval"
```
