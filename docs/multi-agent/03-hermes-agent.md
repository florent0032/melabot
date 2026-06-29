# Hermes-Agent 多 Agent 架构分析

## 项目概述

Hermes-Agent 是 Nous Research 开发的自我改进 AI Agent 平台。Python 单仓库（~12k LOC 核心循环，~17k 测试），提供 CLI、多平台消息网关、插件系统、技能系统、72+ 工具、Kanban 多 Agent 编排等功能。

## 整体架构

```
hermes-agent/
├── run_agent.py         ← AIAgent 类，核心对话循环
├── cli.py               ← CLI 编排器
├── model_tools.py       ← 工具编排层
├── agent/
│   ├── agent_init.py    ← Agent 初始化（60+ 参数）
│   ├── conversation_loop.py  ← 对话循环
│   ├── context_compressor.py ← 上下文压缩
│   ├── memory_manager.py     ← 记忆管理
│   ├── tool_executor.py      ← 工具执行器
│   ├── iteration_budget.py   ← 迭代预算
│   └── tool_guardrails.py    ← 工具调用护栏
├── tools/               ← 72+ 工具（自注册）
│   ├── delegate_tool.py ← 子 Agent 委托
│   ├── kanban_tools.py  ← Kanban 任务板
│   └── mixture_of_agents_tool.py  ← 混合 Agent
├── gateway/             ← 多平台网关
├── plugins/             ← 插件系统
├── skills/              ← 技能系统
└── hermes_cli/
    ├── kanban_db.py     ← Kanban SQLite 数据库
    └── plugins.py       ← 插件管理器
```

## Agent 定义

```python
# agent/agent_init.py (line 136)
class AIAgent:
    def __init__(
        self,
        base_url, api_key, provider, api_mode,  # LLM 端点
        model,                                    # 模型标识
        max_iterations=90,                        # 工具调用迭代上限（与子 Agent 共享）
        enabled_toolsets, disabled_toolsets,       # 工具集控制
        session_id, platform, user_id, chat_id,   # 会话/平台标识
        credential_pool,                          # 轮换凭证池
        iteration_budget,                         # 迭代预算
        fallback_model,                           # 回退模型链
        # 60+ 个回调参数...
    )

    def chat(self, message: str) -> str:
        """简单接口 - 返回最终响应字符串"""

    def run_conversation(self, user_message, system_message=None,
                         conversation_history=None, task_id=None) -> dict:
        """完整接口 - 返回 {final_response, messages}"""
```

## 多 Agent 编排：三种机制

### 机制一：delegate_task 委托

这是主要的多 Agent 模式。

```python
# tools/delegate_tool.py (line 1934)
# 当 LLM 调用 delegate_task 时的执行流程：

async def delegate_task(goals, role, toolsets, ...):
    # 1. 验证嵌套深度
    if depth >= max_spawn_depth:
        return "已达到最大嵌套深度"

    # 2. 构建子 Agent
    child = _build_child_agent(parent, goals, toolsets, role)

    # 3. 执行
    if single_task:
        result = await child.run_conversation(goal)
    else:
        # 批量模式：ThreadPoolExecutor 并发执行
        with ThreadPoolExecutor(max_workers=max_concurrent_children) as pool:
            futures = [pool.submit(run_single_child, g) for g in goals]
            results = [f.result() for f in futures]

    # 4. 父 Agent 只看到委托调用和摘要结果
    return summarize_results(results)
```

#### 子 Agent 隔离

```python
# delegate_tool.py (line 870)
def _build_child_agent(parent, goal, toolsets, role):
    child = AIAgent(
        # 全新实例，隔离的上下文
        session_id=f"{parent.session_id}_child_{uuid4()}",
        # 限制的工具集：父工具集 ∩ 请求工具集 - 阻止列表
        enabled_toolsets=intersection(parent.toolsets, requested) - DELEGATE_BLOCKED_TOOLS,
        # 专注的系统提示词
        system_prompt=_build_child_system_prompt(parent, goal),
        # 独立的迭代预算（默认 50）
        iteration_budget=IterationBudget(max_iterations=50),
        # 跟踪嵌套深度
        _delegate_depth=parent._delegate_depth + 1,
    )
    # 阻止列表：delegate_task, clarify, memory, send_message, execute_code
    return child
```

#### 角色系统

```python
# delegate_tool.py (line 312-326)
# 两种角色：
#   leaf（默认）：不能再委托，delegate_task 工具被移除
#   orchestrator：保留 delegate_task，可以生成自己的 worker

# 编排器开关（line 432-446）
# delegation.orchestrator_enabled = False 时，role="orchestrator" 被强制改为 "leaf"
```

#### 进度回调

```python
# delegate_tool.py (line 683)
class DelegateEvent(Enum):
    TASK_SPAWNED = "task_spawned"
    TASK_PROGRESS = "task_progress"
    TASK_COMPLETED = "task_completed"
    TASK_FAILED = "task_failed"
    TASK_THINKING = "task_thinking"
    TASK_TOOL_STARTED = "task_tool_started"
    TASK_TOOL_COMPLETED = "task_tool_completed"

def _build_child_progress_callback(parent_display):
    # 将子 Agent 的工具调用事件传递给父 Agent 的显示层
    return lambda event: parent_display.emit(event)
```

### 机制二：Kanban 任务板

结构化的多 Agent 任务协调系统。

```python
# tools/kanban_tools.py
# 工作流：
# 1. 调度器从 kanban.db 读取任务
# 2. 为每个任务生成一个 Worker AIAgent
# 3. Worker 通过 Kanban 工具报告进度和状态

# Worker 工具：
kanban_show()           # 查看当前任务详情
kanban_heartbeat(note)  # 心跳 + 进度注释
kanban_complete(summary)# 标记完成
kanban_block(reason)    # 标记阻塞
kanban_comment(text)    # 添加评论

# 编排器工具：
kanban_list()           # 列出所有任务
kanban_unblock(task_id) # 解除阻塞
```

#### Worker 隔离

```python
# kanban_tools.py (line 132-150)
def _enforce_worker_task_ownership(task_id):
    """Worker 只能操作自己的任务，防止跨租户破坏"""
    current_task = os.environ.get("HERMES_KANBAN_TASK")
    if task_id != current_task:
        raise PermissionError("Worker 只能操作自己的任务")
```

### 机制三：混合 Agent (MoA)

基于研究论文 (arXiv:2406.04692v1) 的多模型协作模式。

```python
# tools/mixture_of_agents_tool.py (lines 64-73)
# 架构：
# 1. 参考模型（并行生成多样响应）：
#    - claude-opus-4.6
#    - gemini-2.5-pro
#    - gpt-5.4-pro
#    - deepseek-v3.2
# 2. 聚合模型：
#    - claude-opus-4.6 综合所有参考响应

# 用于"需要极强推理的极难问题"
```

## 工具系统

### 自注册模式

```python
# tools/terminal.py（模块级自注册）
registry.register(
    name="terminal",
    toolset="terminal",
    schema={...},           # OpenAI function-calling 格式
    handler=terminal_tool,  # 处理函数
    check_fn=check_terminal_requirements,
    requires_env=[...],
    is_async=False,
)
# 整个 tools/ 目录有 72 个 registry.register() 调用
```

### 工具发现

```python
# tools/registry.py (line 57)
def discover_builtin_tools():
    """使用 AST 解析找到包含 registry.register() 调用的模块，然后导入它们"""
    for module_path in tools_dir.glob("*.py"):
        tree = ast.parse(module_path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and is_registry_register(node):
                importlib.import_module(f"tools.{module_path.stem}")
```

### 工具执行器

```python
# agent/tool_executor.py (line 180)
async def execute_tool_calls_concurrent(tool_calls):
    """并发执行工具调用"""
    with ThreadPoolExecutor(max_workers=8) as pool:
        # 1. 解析所有工具调用，检查阻止规则
        # 2. 为破坏性操作创建检查点快照
        # 3. 提交 worker，传播 ContextVars
        # 4. 5 秒超时轮询，检查用户中断
        # 5. 按原始顺序收集结果
```

### 工具调用护栏

```python
# agent/tool_guardrails.py
class ToolCallGuardrailController:
    def check(self, tool_name, args, history) -> Decision:
        # 精确失败检测：相同工具 + 相同参数（警告 2 次，阻止 5 次）
        # 同工具失败：相同工具，不同参数（警告 3 次，停止 8 次）
        # 无进展检测：幂等工具调用但无文件变化（警告 2 次，阻止 5 次）

        # 决策类型：allow, warn, block, halt
```

## 记忆系统

### 三层系统提示词

```python
# agent/system_prompt.py (line 61)
def build_system_prompt_parts():
    # 稳定层：身份、工具指导、技能提示、环境提示（可缓存）
    stable = [identity, tool_guidance, skills_prompt, env_hints]

    # 上下文层：上下文文件（AGENTS.md, .cursorrules）和调用者提供的 system_message
    context = [context_files, system_message]

    # 易变层：记忆快照、用户画像、外部记忆提供者、时间戳
    volatile = [memory_snapshot, user_profile, external_memory, timestamp]

    return stable, context, volatile
```

### 上下文压缩

```python
# agent/context_compressor.py
class ContextCompressor:
    """自动上下文窗口压缩"""
    # 使用辅助（便宜/快速）模型总结中间轮次
    # 保护头部和尾部上下文
    # 结构化摘要模板："活跃任务"、"待解决问题"、"剩余工作"
    # Token 预算尾部保护（非固定消息数）
    # 工具输出裁剪（在 LLM 总结之前）
    # 迭代式摘要更新
```

## 迭代预算

```python
# agent/iteration_budget.py (line 17)
class IterationBudget:
    """线程安全的消耗/退还计数器"""
    # 每个 Agent（父或子）都有自己的预算
    # execute_code 迭代会被退还（不消耗预算）
    # 与子 Agent 共享预算上限
```

## 配置

```yaml
# ~/.hermes/config.yaml
model:
  provider: openrouter
  model: anthropic/claude-opus-4.6
  context_length: 200000

delegation:
  max_iterations: 90
  max_concurrent_children: 3
  max_spawn_depth: 1           # 1 = 扁平（父→子，子不能再委托）
  child_timeout_seconds: 300
  orchestrator_enabled: true
  subagent_auto_approve: false

toolsets: [web, terminal, file, browser, skills]

memory:
  provider: built-in  # 或 mem0, supermemory, hindsight

curator:
  enabled: true
  review_interval_days: 7
```

## 对 FlAgent 的参考价值

1. **delegate_task 委托模式**：最实用的多 Agent 实现——子 Agent 作为独立实例运行，父 Agent 只看到结果摘要。FlAgent 可以将此模式实现为一个特殊的内置工具。
2. **迭代预算系统**：`IterationBudget` 消耗/退还计数器防止 Agent 无限循环，`execute_code` 的退还机制很实用。
3. **工具调用护栏**：检测工具调用循环（精确重复、同工具重复、无进展），分级决策（allow/warn/block/halt），是生产级 Agent 必需的。
4. **自注册工具**：AST 扫描 + 模块级 `registry.register()` 消除了中心化工具列表，工具定义与实现共存。
5. **三层系统提示词**：稳定/上下文/易变三层分离，稳定层可缓存（降低成本），易变层每次更新。
6. **Kanban 任务板**：SQLite 支撑的结构化任务协调，适合长时间运行的多 Agent 工作流。
7. **MoA 混合 Agent**：多模型并行生成 + 聚合，用于高难度推理任务，可作为 FlAgent 的高级功能。
