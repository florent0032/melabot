# LangGraph HITL 实现分析

## 架构概览

LangGraph 实现了**图级中断/恢复**模式：在任意节点暂停，检查点持久化，`Command(resume=...)` 恢复。

## interrupt() 函数

```python
# libs/langgraph/langgraph/types.py (lines 811-934)
def interrupt(value: Any) -> Any:
    """
    在图节点内调用时：
    1. 检查 scratchpad 是否有 resume 值
    2. 如果有 → 返回 resume 值（节点从头重新执行）
    3. 如果没有 → 抛出 GraphInterrupt
    """
    # 检查点是必需的
    # 多个 interrupt() 调用按顺序匹配 resume 值
```

### 使用模式

```python
def human_review_node(state):
    # 暂停，将草稿发送给用户
    feedback = interrupt({
        "draft": state["draft"],
        "message": "请审核此草稿"
    })
    # feedback 是用户通过 Command(resume=...) 传入的值
    return {"feedback": feedback}
```

## Interrupt 数据类

```python
# libs/langgraph/langgraph/types.py (lines 533-588)
@final
@dataclass(init=False, slots=True)
class Interrupt:
    value: Any    # 关联的值（发送给客户端）
    id: str       # 中断 ID（用于定向恢复）
    # id 通过 xxh3_128_hexdigest 从检查点命名空间派生
```

## Command(resume=...)

```python
# libs/langgraph/langgraph/types.py (lines 758-808)
@dataclass
class Command:
    graph: str | None = None
    update: Any | None = None
    resume: dict[str, Any] | Any | None = None  # resume 值
    goto: Send | Sequence[Send | N] | N = ()

    # resume 可以是：
    # - 单个值：恢复下一个 interrupt
    # - 映射：{interrupt_id: resume_value} 定向恢复
```

### 使用模式

```python
# 初始调用
result = graph.invoke({"input": "..."})
# result.interrupts 包含 Interrupt 对象

# 恢复
result = graph.invoke(Command(resume="用户反馈"), config)
# interrupt() 函数返回 "用户反馈"
```

## GraphInterrupt 异常

```python
# libs/langgraph/langgraph/errors.py (lines 102-107)
class GraphInterrupt(GraphBubbleUp):
    """子图中断时抛出，被根图抑制"""
    def __init__(self, interrupts: Sequence[Interrupt] = ()):
        super().__init__(interrupts)

    # GraphBubbleUp 子类：向上传播通过子图
    # 被根图的 runner 捕获
```

## 检查点启用 HITL

```python
# compile() 时指定中断点：
graph = StateGraph(State)
graph.add_node("agent", agent_fn)
graph.add_node("tools", tool_node)

# 在 tools 节点前中断（工具执行前暂停）
app = graph.compile(
    interrupt_before=["tools"],
    checkpointer=SqliteSaver.from_conn_string("checkpoints.db"),
)

# 或在 tools 节点后中断（工具执行后暂停）
app = graph.compile(interrupt_after=["tools"])

# 或在所有节点前中断
app = graph.compile(interrupt_before="*")
```

### should_interrupt()

```python
# libs/langgraph/langgraph/pregel/_algo.py (lines 155-185)
def should_interrupt(channels, tasks, interrupt_nodes):
    # 检查是否有 channel 自上次中断后被更新
    # 过滤任务与 interrupt_nodes 列表匹配
    # 返回应中断的任务列表
```

## StateSnapshot 中的中断

```python
# libs/langgraph/langgraph/types.py (lines 643-661)
class StateSnapshot(NamedTuple):
    values: dict[str, Any]
    next: tuple[str, ...]
    config: RunnableConfig
    metadata: CheckpointMetadata | None
    created_at: str | None
    parent_config: RunnableConfig | None
    tasks: tuple[PregelTask, ...]
    interrupts: tuple[Interrupt, ...]  # 待处理中断

# GraphOutput (invoke/ainvoke 返回值)
class GraphOutput:
    interrupts: tuple[Interrupt, ...]
```

## 回调

```python
# libs/langgraph/langgraph/callbacks.py
class GraphInterruptEvent:  # line 43
    """执行暂停时发出"""
    run_id, status, checkpoint_id, checkpoint_ns, interrupts

class GraphResumeEvent:  # line 62
    """执行恢复时发出"""

class GraphCallbackHandler:  # line 87
    def on_interrupt(self, event): ...
    def on_resume(self, event): ...
```

## prebuilt HITL 类型（已弃用）

```python
# libs/prebuilt/langgraph/prebuilt/interrupt.py
# 已移至 langchain.agents.interrupt

class HumanInterruptConfig(TypedDict):
    allow_ignore: bool
    allow_respond: bool
    allow_edit: bool
    allow_accept: bool

class ActionRequest(TypedDict):
    action: str
    args: dict

class HumanInterrupt(TypedDict):
    action_request: ActionRequest
    config: HumanInterruptConfig
    description: str

class HumanResponse(TypedDict):
    type: Literal["accept", "ignore", "response", "edit"]
    args: Any
```

## create_react_agent 中断支持

```python
# libs/prebuilt/langgraph/prebuilt/chat_agent_executor.py (lines 302-303)
agent = create_react_agent(
    model, tools,
    interrupt_before=["tools"],  # 工具执行前中断
    checkpointer=MemorySaver(),
)
```

## 对 FlAgent 的参考价值

1. **interrupt() 原语**：在任意执行点暂停，比工具级审批更通用
2. **Command(resume=)**：类型安全的恢复值传递
3. **检查点基础**：中断状态自动持久化，支持跨会话恢复
4. **interrupt_before/after**：声明式中断点配置
5. **HumanInterruptConfig**：标准化的用户交互配置（allow_ignore, allow_respond, allow_edit, allow_accept）

## 关键文件

| 文件 | 行数 | 用途 |
|------|------|------|
| `libs/langgraph/langgraph/types.py` | 533-934 | Interrupt, Command, interrupt() |
| `libs/langgraph/langgraph/errors.py` | 102-107 | GraphInterrupt |
| `libs/langgraph/langgraph/graph/state.py` | 1170-1171 | interrupt_before/after |
| `libs/langgraph/langgraph/pregel/_algo.py` | 155-185 | should_interrupt() |
| `libs/langgraph/langgraph/callbacks.py` | 43-106 | 回调事件 |
| `libs/prebuilt/langgraph/prebuilt/interrupt.py` | 1-87 | HumanInterrupt 类型 |
| `libs/prebuilt/langgraph/prebuilt/chat_agent_executor.py` | 302-303 | create_react_agent 中断 |
