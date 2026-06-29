# AstrBot HITL 实现分析

## 结论：无 HITL 实现

AstrBot 没有 HITL 审批/确认机制。工具在 LLM 决定调用后立即执行。唯一的"门控"是静态角色权限检查。

## 相关机制（非 HITL）

### 1. 静态角色权限检查

```python
# astrbot/core/tools/computer_tools/util.py (lines 29-43)
def check_admin_permission(event, provider_settings):
    if provider_settings.computer_use_require_admin:
        if event.role != "admin":
            return "权限不足：需要管理员权限"
    return None

# 用于：shell 执行、Python 执行、文件上传/下载、CUA 截图/鼠标/键盘、浏览器工具
# 这是静态配置检查，不是运行时审批流
```

### 2. 用户中断（硬中止）

```python
# astrbot/core/agent/runners/tool_loop_agent_runner.py
class ToolLoopAgentRunner:
    _aborted: bool = False          # line 277
    _abort_signal: asyncio.Event    # line 278

    def request_stop(self):         # line 1345
        self._abort_signal.set()

    async def _iter_tool_executor_results(self, ...):  # line 1405
        # 竞争：工具执行 vs 中止信号
        done, _ = await asyncio.wait(
            [tool_task, abort_task],
            return_when=asyncio.FIRST_COMPLETED
        )
        if abort_task in done:
            raise _ToolExecutionInterrupted

# 用户中断是完全中止 Agent，不是审批单个工具调用
```

### 3. Agent Hooks（通知型）

```python
# astrbot/core/agent/hooks.py (lines 11-30)
class BaseAgentRunHooks:
    async def on_agent_begin(self, context): ...
    async def on_tool_start(self, tool, args): ...  # 仅通知，不能拦截
    async def on_tool_end(self, tool, result): ...
    async def on_agent_done(self, context): ...

    # on_tool_start 不能阻塞或修改工具执行
    # 它只接收 tool 和 args 用于观察
```

### 4. 插件事件系统

```python
# astrbot/core/star/star_handler.py (lines 219-241)
class EventType(Enum):
    OnAstrBotLoadedEvent = 1
    OnUsingLLMToolEvent = 7      # 工具调用前
    OnLLMToolRespondEvent = 8    # 工具调用后
    # 无 OnToolApprovalEvent 或 OnUserConfirmEvent
```

## 关键文件

| 文件 | 用途 |
|------|------|
| `astrbot/core/tools/computer_tools/util.py` | 静态角色权限检查 |
| `astrbot/core/agent/runners/tool_loop_agent_runner.py` | 用户中断机制 |
| `astrbot/core/agent/hooks.py` | 通知型钩子 |
| `astrbot/core/star/star_handler.py` | 插件事件类型 |
| `astrbot/dashboard/routes/live_chat.py` | WebSocket 中断 |
