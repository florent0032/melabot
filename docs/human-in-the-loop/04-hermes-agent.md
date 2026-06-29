# Hermes-Agent HITL 实现分析

## 架构概览

Hermes-Agent 实现了**多层 HITL 防御**：危险命令审批、clarify 用户输入收集、工具调用护栏、子 Agent 自动审批。

## 危险命令审批系统（tools/approval.py）

### 分层检测

```python
# tools/approval.py
# 第 1 层：硬性阻止（无条件，即使 --yolo 也不能绕过）
HARDLINE_PATTERNS = [
    r'rm\s+-[^\s]*r[^\s]*f.*\s+/',   # rm -rf /
    r'mkfs\.',                         # mkfs
    r'dd\s+.*of=/dev/',               # dd 到块设备
    r':(){ :\|:& };:',                # fork bomb
    r'kill\s+-1\s+1',                 # kill -1 1
    r'shutdown', r'reboot',
]

# 第 2 层：危险命令检测（~47 个正则模式）
DANGEROUS_PATTERNS = [
    r'chmod\s+777',                   # 递归权限
    r'curl.*\|\s*(ba)?sh',           # curl | sh
    r'git\s+reset\s+--hard',         # 硬重置
    r'git\s+push\s+.*--force',       # 强制推送
    r'DROP\s+TABLE', r'DELETE\s+FROM', r'TRUNCATE',  # SQL
    r'sudo\s+',                       # sudo
    # ... 更多模式
]
```

### 审批模式

```python
# tools/approval.py (lines 903-906)
# "manual" — 交互式用户提示（默认）
# "smart"  — 辅助 LLM 风险评估，低风险自动批准
# "off"    — 绕过所有审批
```

### 审批流程

```python
# tools/approval.py (line 1213)
async def check_all_command_guards(command, session_key):
    # 1. 硬性检查 → 无条件阻止
    if detect_hardline_command(command):
        return BLOCKED

    # 2. sudo stdin 守卫
    if has_sudo_stdin(command) and not SUDO_PASSWORD:
        return BLOCKED

    # 3. YOLO/模式绕过
    if YOLO_MODE or mode == "off":
        return ALLOWED

    # 4. 会话/永久审批检查
    if command in session_approved or command in permanent_approved:
        return ALLOWED

    # 5. 智能审批（LLM 风险评估）
    if mode == "smart":
        risk = await _smart_approve(command)
        if risk == "low":
            return ALLOWED

    # 6. 交互式审批
    return await prompt_dangerous_approval(command)
```

### CLI 审批提示

```python
# tools/approval.py (lines 762-874)
def prompt_dangerous_approval(command):
    # 显示命令和风险说明
    # 选项：[o]nce / [s]ession / [a]lways / deny
    # 超时：60 秒（默认）
    # 使用守护线程 + input() 提示
```

### Gateway 阻塞审批

```python
# tools/approval.py (lines 1112-1210)
async def _await_gateway_decision(session_key, entry):
    # 使用 _ApprovalEntry + threading.Event
    # Agent 线程阻塞直到用户通过 /approve 或 /deny 响应
    # 等待期间发送心跳防止不活跃看门狗杀死 Agent
```

### YOLO 模式

```python
# tools/approval.py (line 29)
HERMES_YOLO_MODE = os.environ.get("HERMES_YOLO_MODE")  # 模块导入时冻结
# 防止 prompt-injection 升级

# 每会话 YOLO
enable_session_yolo(session_key)  # line 653
```

## Clarify 工具（用户输入收集）

```python
# tools/clarify_tool.py
# Agent 可以向用户提问

# 模式：
# 1. 多选（最多 4 个预定义选项 + "Other"）
# 2. 开放式（无选项时）

# Gateway 阻塞原语：
# tools/clarify_gateway.py
# _ClarifyEntry + threading.Event
# wait_for_response() 阻塞 Agent 线程
# 超时：600 秒（10 分钟，默认）

# 子 Agent 禁止使用：
"clarify" in DELEGATE_BLOCKED_TOOLS  # line 47 of delegate_tool.py
```

## 工具调用护栏（agent/tool_guardrails.py）

```python
# agent/tool_guardrails.py
class ToolCallGuardrailController:
    """检测卡住的工具调用循环"""

    def before_call(self, tool_name, args) -> ToolGuardrailDecision:
        # 精确失败检测：相同工具 + 相同参数重复
        # 同工具失败：相同工具，不同参数
        # 无进展检测：幂等工具调用但无文件变化

    # 决策：allow, warn, block, halt
    # hard_stop_enabled=False 时只警告不阻止
```

## 子 Agent 审批

```python
# tools/delegate_tool.py (lines 56-111)
# 子 Agent 在 ThreadPoolExecutor 中运行
# CLI 的交互审批回调存储在 threading.local() 中
# Worker 线程不继承父线程的回调

# 两个回调：
_subagent_auto_deny()    # 默认：返回 "deny"
_subagent_auto_approve() # 可选：返回 "once"

# 配置：delegation.subagent_auto_approve (bool, 默认 False)
```

## 中断机制

```python
# tools/interrupt.py
# 线程范围的中断信号

set_interrupt(active, thread_id)  # 设置/清除中断
is_interrupted()                   # 检查当前线程是否被中断

# 集成：
# agent/conversation_loop.py: 每次 API 调用前检查
# agent/tool_executor.py: 并发工具调度前检查
# delegate_tool.py: interrupt_subagent() 递归传播到子 Agent
```

## 分层防御总结

```
1. 硬性阻止（HARDLINE_PATTERNS）— 无条件，不可绕过
2. sudo stdin 守卫 — 无条件
3. YOLO/模式绕过 — 可选
4. 会话/永久审批检查 — 已批准的模式直接通过
5. 智能审批（LLM 风险评估）— mode=smart 时
6. 交互式审批 — CLI 或 Gateway
7. Cron 模式 — 默认 deny
8. 容器绕过 — Docker/sandbox 环境跳过
```

## 关键文件

| 文件 | 行数 | 用途 |
|------|------|------|
| `tools/approval.py` | 1677 | 核心审批逻辑 |
| `tools/clarify_tool.py` | 131 | 用户输入收集 |
| `tools/clarify_gateway.py` | 261 | Gateway 阻塞原语 |
| `agent/tool_guardrails.py` | 394 | 工具调用循环检测 |
| `tools/interrupt.py` | 81 | 线程中断信号 |
| `tools/delegate_tool.py` | 111 | 子 Agent 审批 |
| `tools/terminal_tool.py` | 1998 | 终端工具审批集成 |
