# AgentScope HITL 实现分析

## 架构概览

AgentScope 实现了**完整的 HITL 系统**，包括五级权限引擎、工具调用状态机、用户确认事件、外部执行事件。

## 权限引擎（PermissionEngine）

### 五种权限模式

```python
# permission/_types.py (lines 18-103)
class PermissionMode(Enum):
    DEFAULT = "default"        # 默认，询问用户
    EXPLORE = "explore"        # 只读模式
    ACCEPT_EDITS = "accept_edits"  # 接受编辑
    BYPASS = "bypass"          # 绕过所有权限
    DONT_ASK = "dont_ask"     # 不询问（自动拒绝）
```

### 四种行为结果

```python
class PermissionBehavior(Enum):
    ALLOW = "allow"           # 允许执行
    DENY = "deny"             # 拒绝执行
    ASK = "ask"               # 询问用户
    PASSTHROUGH = "passthrough"  # 工具委托给引擎决策
```

### PermissionDecision

```python
# permission/_decision.py (lines 10-68)
class PermissionDecision:
    behavior: PermissionBehavior
    message: str
    decision_reason: str
    updated_input: dict | None       # 用户修改后的输入
    suggested_rules: list[PermissionRule]  # 建议的规则
    bypass_immune: bool = False      # True 时即使 BYPASS 模式也必须询问
```

### PermissionEngine 决策流程

```python
# permission/_engine.py (lines 16-694)
class PermissionEngine:
    def check_permission(self, tool, input) -> PermissionDecision:
        # 按模式分发
        if mode == DEFAULT:   return _check_default(tool, input)
        if mode == EXPLORE:   return _check_explore(tool, input)
        if mode == ACCEPT_EDITS: return _check_accept_edits(tool, input)
        if mode == BYPASS:    return _check_bypass(tool, input)
        if mode == DONT_ASK:  return _check_dont_ask(tool, input)

    def _check_default(self, tool, input):
        # 1. 检查拒绝规则 → DENY
        # 2. 检查询问规则 → ASK
        # 3. 调用 tool.check_permissions()
        #    - 安全 ASK → bypass_immune=True（必须询问）
        # 4. 检查允许规则 → ALLOW
        # 5. 默认 → ASK
```

## 工具调用状态机

```python
# message/_block.py (lines 95-103)
class ToolCallState(StrEnum):
    PENDING = "pending"       # 初始状态
    ASKING = "asking"         # 等待用户确认
    ALLOWED = "allowed"       # 用户已批准
    SUBMITTED = "submitted"   # 外部工具已提交
    FINISHED = "finished"     # 完成
```

### 状态转换图

```
pending
  ├── permission DENY ──────────────────────► finished
  ├── permission ASK ──────────────────────► asking
  │       ├── user denied ─────────────────► finished
  │       └── user approved ───────────────► allowed
  └── permission ALLOW ────────────────────► allowed

allowed
  ├── local tool ── (execute) ─────────────► finished
  └── external tool ───────────────────────► submitted

submitted
  └── ExternalExecutionResultEvent ────────► finished
```

### 状态转换实现

```python
# agent/_agent.py
# PENDING → ASKING: line 1371-1374, 当 decision.behavior 是 ASK 或 PASSTHROUGH
# PENDING → ALLOWED: line 1397-1399, 当 decision.behavior 是 ALLOW
# ASKING → ALLOWED: line 993-994, 当 UserConfirmResultEvent.confirmed=True
# ASKING → FINISHED: line 1010-1019, 当 UserConfirmResultEvent.confirmed=False
# ALLOWED → SUBMITTED: line 1413-1415, 当 is_external_tool=True
# ALLOWED → FINISHED: line 1495-1498, 本地工具执行完成后
# PENDING → FINISHED: line 1384-1391, 当 permission 是 DENY
```

## 用户确认事件

### RequireUserConfirmEvent

```python
# event/_event.py (lines 339-349)
class RequireUserConfirmEvent:
    type: EventType.REQUIRE_USER_CONFIRM
    reply_id: str
    tool_calls: list[ToolCallBlock]  # 待确认的工具调用
    # ToolCallBlock 携带 suggested_rules（权限引擎的建议规则）
```

### UserConfirmResultEvent

```python
# event/_event.py (lines 365-389)
class ConfirmResult:
    confirmed: bool                          # 批准/拒绝
    tool_call: ToolCallBlock                 # 用户可修改 name/input
    rules: list[PermissionRule] | None       # 接受的规则

class UserConfirmResultEvent:
    type: EventType.USER_CONFIRM_RESULT
    reply_id: str
    confirm_results: list[ConfirmResult]
```

## Agent 暂停/恢复机制

### 暂停

```python
# agent/_agent.py (lines 644-667)
async def _reply_impl(self, ...):
    # 执行工具调用批次后
    for event in tool_events:
        if isinstance(event, RequireUserConfirmEvent):
            break_execution = True
            yield AssistantMsg("Waiting for tool calls to be confirmed...")
            return  # 终止回复流
```

### 恢复

```python
# agent/_agent.py (lines 949-1048)
async def _handle_incoming_event(self, event):
    if isinstance(event, UserConfirmResultEvent):
        for result in event.confirm_results:
            if result.confirmed:
                # 更新工具调用状态 → ALLOWED
                # 应用用户修改的 tool name/input
                # 添加接受的规则到权限引擎
            else:
                # 更新工具调用状态 → FINISHED（拒绝）
```

## 外部执行事件

```python
# event/_event.py (lines 352-362, 392-402)
class RequireExternalExecutionEvent:
    type: EventType.REQUIRE_EXTERNAL_EXECUTION
    tool_calls: list[ToolCallBlock]  # is_external_tool=True 的工具

class ExternalExecutionResultEvent:
    type: EventType.EXTERNAL_EXECUTION_RESULT
    execution_results: list[ToolResultBlock]
```

## App 层 HITL 支持

```python
# app/_schema/_chat.py (lines 10-29)
class ChatRequest:
    input: Msg | list[Msg] | UserConfirmResultEvent | ExternalExecutionResultEvent | None
    # HITL 续传事件通过同一个 HTTP 端点进入

# app/_service/_chat.py (lines 192-219)
async def stream_chat(self, ...):
    # Case B：续传
    if isinstance(input_msg, UserConfirmResultEvent):
        reply_msg = storage.get_message(reply_id)
        reply_msg.append_event(input_msg)  # 更新工具调用状态
        # 继续流式输出
```

## 关键文件

| 文件 | 行数 | 用途 |
|------|------|------|
| `permission/_types.py` | 18-103 | PermissionMode, PermissionBehavior |
| `permission/_engine.py` | 16-694 | PermissionEngine 决策逻辑 |
| `permission/_decision.py` | 10-68 | PermissionDecision (bypass_immune) |
| `permission/_rule.py` | 8-37 | PermissionRule |
| `message/_block.py` | 95-149 | ToolCallState 状态机 |
| `event/_event.py` | 339-402 | HITL 事件类型 |
| `agent/_agent.py` | 1269-1518 | _execute_tool_call 状态转换 |
| `agent/_agent.py` | 542-686 | _reply_impl 暂停逻辑 |
| `agent/_agent.py` | 949-1048 | _handle_incoming_event 恢复 |
| `app/_service/_chat.py` | 76-238 | ChatService HITL 续传 |
