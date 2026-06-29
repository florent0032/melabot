# OpenAI Agents SDK HITL 实现分析

## 架构概览

OpenAI Agents SDK 实现了**工具级审批 + RunState 暂停/恢复**模式。

## needs_approval 机制

```python
# src/agents/tool.py (line 328-335)
class FunctionTool:
    needs_approval: bool | Callable[[RunContextWrapper, dict, str], Awaitable[bool]] = False
    # True  — 始终中断
    # False — 从不中断
    # Callable — 动态每调用决策：(run_context, tool_params, call_id) -> bool
```

### 其他工具类型

```python
# ShellTool (line 1109): needs_approval: bool | ShellApprovalFunction = False
# ApplyPatchTool (line 1157): needs_approval: bool | ApplyPatchApprovalFunction = False
# CustomTool (line 1182): needs_approval: bool | CustomToolApprovalFunction = False
# function_tool 装饰器 (line 1738): needs_approval 参数
```

## ToolApprovalItem

```python
# src/agents/items.py (lines 501-629)
class ToolApprovalItem:
    raw_item: ResponseFunctionToolCall | McpCall | ...
    tool_name: str
    tool_namespace: str | None
    tool_origin: ToolOriginType
    tool_lookup_key: str
    type: Literal["tool_approval_item"]

    # 属性：
    name: str
    qualified_name: str
    arguments: str
    call_id: str

    # 可哈希（对象身份），用于 Set 跟踪
```

## 执行流程

### 工具审批检查

```python
# src/agents/run_internal/tool_execution.py (line 1625)
async def _maybe_execute_tool_approval(tool_call, context):
    # 评估 needs_approval（bool 或 callable）
    needs = await evaluate_needs_approval_setting(tool.needs_approval, context, params, call_id)

    if needs and approval_status is None:
        # 创建 ToolApprovalItem
        item = ToolApprovalItem(...)
        return FunctionToolResult(approval_item=item, output=None)  # 不执行

    if approval_status is False:
        # 拒绝
        return FunctionToolResult(output=rejection_message)

    if approval_status is True:
        return None  # 批准，正常执行
```

### Run 循环中断

```python
# src/agents/run_internal/run_steps.py (lines 169-174)
@dataclass
class NextStepInterruption:
    interruptions: list[ToolApprovalItem]

# SingleStepResult.next_step 可能是：
# NextStepHandoff | NextStepFinalOutput | NextStepRunAgain | NextStepInterruption
```

## RunState 暂停/恢复

```python
# src/agents/run_state.py (line 183)
class RunState:
    _current_step: NextStepInterruption | None  # 待处理中断

    def get_interruptions(self) -> list[ToolApprovalItem]:  # line 322
        """返回待批准的 ToolApprovalItem 列表"""

    def approve(self, always_approve=False):  # line 331
        """记录批准"""

    def reject(self, always_reject=False, rejection_message=None):  # line 337
        """记录拒绝"""

    def to_json(self) -> str:  # line 656
        """序列化整个状态（包括审批、模型响应、当前步骤）"""

    def from_json(cls, json_str) -> RunState:  # line 1061
        """反序列化恢复"""
```

## 审批记录存储

```python
# src/agents/run_context.py
class _ApprovalRecord:
    approved: bool | list[str]      # True = 永久批准，或 call_id 列表
    rejected: bool | list[str]      # True = 永久拒绝，或 call_id 列表
    rejection_messages: dict[str, str]  # 每个 call_id 的拒绝消息
    sticky_rejection_message: str | None

class RunContextWrapper:
    def approve_tool(self, always_approve=False): ...   # line 355
    def reject_tool(self, always_reject=False, msg=None): ...  # line 363
    def get_approval_status(self, tool_name, call_id) -> bool | None: ...
```

## 恢复路径

```python
# src/agents/run_internal/tool_execution.py (line 2091)
async def execute_approved_tools(interruptions, context, tool_map):
    for item in interruptions:
        status = context.get_approval_status(item.tool_name, item.call_id)
        if status is False:
            # 拒绝 → 追加错误输出
        elif status is True:
            # 批准 → 执行工具
            result = await execute_function_tool_calls(...)
```

## 使用示例

```python
# examples/agent_patterns/human_in_the_loop.py
agent = Agent(
    name="Assistant",
    tools=[
        get_weather,           # 无需审批
        function_tool(
            get_secret,
            needs_approval=True,  # 始终需要审批
        ),
    ],
)

result = await Runner.run(agent, input)
if interruptions := result.interruptions:
    # 显示给用户
    for item in interruptions:
        print(f"Tool {item.name} needs approval")
        result.run_state.approve()  # 或 .reject()

# 恢复
result = await Runner.run(agent, input, run_state=result.run_state)
```

## 关键文件

| 文件 | 行数 | 用途 |
|------|------|------|
| `src/agents/tool.py` | 328-335 | needs_approval 定义 |
| `src/agents/items.py` | 501-629 | ToolApprovalItem |
| `src/agents/run_state.py` | 183-1096 | RunState 暂停/恢复 |
| `src/agents/run_context.py` | 30-363 | 审批记录存储 |
| `src/agents/run_internal/tool_execution.py` | 1625 | 审批检查 |
| `src/agents/run_internal/tool_execution.py` | 2091 | 恢复执行 |
| `src/agents/run_internal/run_steps.py` | 169-174 | NextStepInterruption |
| `src/agents/util/_approvals.py` | 13-32 | 评估 needs_approval |
