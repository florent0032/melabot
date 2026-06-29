# LangGraph 多 Agent 架构分析

## 项目概述

LangGraph 是 LangChain 开发的低层编排框架，用于构建有状态、长时间运行的 Agent。基于 **Pregel 算法**（批量同步并行模型），Actor（节点）通过读写共享 Channel 通信。核心价值：持久化执行（检查点/恢复/重放）、人机交互（中断）、短期和长期记忆。

## 整体架构

```
langgraph/libs/
├── langgraph/langgraph/
│   ├── graph/
│   │   ├── state.py          ← StateGraph 构建器 + CompiledStateGraph
│   │   ├── message.py        ← add_messages reducer, MessagesState
│   │   ├── _node.py          ← StateNode 类型别名
│   │   └── _branch.py        ← 条件边路由逻辑
│   ├── pregel/
│   │   ├── main.py           ← Pregel 运行时引擎
│   │   ├── _algo.py          ← 核心算法：prepare_next_tasks, apply_writes
│   │   ├── _loop.py          ← SyncPregelLoop, AsyncPregelLoop
│   │   ├── _runner.py        ← PregelRunner（并行任务执行）
│   │   ├── _checkpoint.py    ← 检查点创建和通道恢复
│   │   └── protocol.py       ← PregelProtocol 接口
│   ├── channels/
│   │   ├── base.py           ← BaseChannel 抽象基类
│   │   ├── last_value.py     ← LastValue（单值存储）
│   │   ├── binop.py          ← BinaryOperatorAggregate（归约器）
│   │   ├── topic.py          ← Topic（发布/订阅）
│   │   └── ephemeral_value.py ← EphemeralValue（临时值）
│   ├── func/
│   │   └── __init__.py       ← 函数式 API：entrypoint, task
│   ├── types.py              ← Command, Send, Interrupt
│   ├── runtime.py            ← Runtime 依赖注入
│   └── constants.py          ← START, END
├── prebuilt/langgraph/prebuilt/
│   ├── chat_agent_executor.py ← create_react_agent
│   └── tool_node.py          ← ToolNode
├── checkpoint/langgraph/checkpoint/
│   ├── base/                 ← BaseCheckpointSaver
│   ├── memory/               ← InMemorySaver
│   └── serde/                ← 序列化器
├── checkpoint-postgres/      ← PostgreSQL 检查点
└── checkpoint-sqlite/        ← SQLite 检查点
```

## 核心概念

### StateGraph 状态图

```python
# graph/state.py (line 130)
class StateGraph:
    """主要的构建器类"""
    # 1. 定义状态 Schema（TypedDict, Pydantic, dataclass）
    # 2. add_node() 添加节点
    # 3. add_edge() / add_conditional_edges() 连线
    # 4. compile() 编译为可执行图

# 使用示例
from typing import TypedDict, Annotated
import operator

class State(TypedDict):
    messages: Annotated[list, operator.add]  # 使用 reducer 合并并发更新
    result: str

graph = StateGraph(State)
graph.add_node("researcher", research_fn)
graph.add_node("writer", write_fn)
graph.add_edge(START, "researcher")
graph.add_edge("researcher", "writer")
graph.add_edge("writer", END)

app = graph.compile()
result = await app.ainvoke({"messages": [user_message]})
```

### Pregel 运行时

```python
# pregel/main.py (line 448)
class Pregel:
    """运行时引擎"""
    # 执行步骤：
    # Plan  → 选择被 Channel 更新触发的 Actor
    # Execute → 并行运行 Actor
    # Update → 将 Actor 输出写入 Channel
    # 重复直到没有 Actor 被调度或到达 END
```

### Channel 通道

```python
# channels/base.py (line 19)
class BaseChannel(ABC):
    """节点间通信的抽象基类"""
    checkpoint() -> Any          # 序列化当前状态
    from_checkpoint(value)       # 从检查点恢复

# 实现：
class LastValue:                 # 存储单个值，并发写入报错
    # 默认用于简单状态键

class BinaryOperatorAggregate:   # 应用二元归约器
    # 用于 Annotated[list, operator.add] 状态键
    # 允许多个并行节点写入同一键，值通过归约器合并

class Topic:                     # 发布/订阅主题
    # 多值 Channel

class EphemeralValue:            # 单写，读后清除
```

### 节点（Actor）

```python
# 节点签名：State -> Partial<State>
async def researcher(state: State) -> dict:
    result = await call_llm(state["messages"])
    return {"messages": [result]}  # 部分状态更新

# 节点可以请求注入参数
async def researcher(state, config, runtime, writer):
    # config: 运行配置
    # runtime: Runtime 上下文、存储、心跳
    # writer: 流式写入器
    ...
```

### 边（Edges）

```python
# 无条件边
graph.add_edge("A", "B")

# 条件边
graph.add_conditional_edges(
    "router",
    lambda state: "writer" if state["needs_writing"] else "END",
)

# 扇入（多起点）
graph.add_edge(["A", "B"], "merger")  # A 和 B 都完成后才到 merger
```

## 多 Agent 编排

### 模式一：子图嵌套

```python
# 一个 StateGraph 可以作为另一个 StateGraph 的节点
sub_graph = StateGraph(SubState)
sub_graph.add_node("worker", worker_fn)
sub_graph.add_edge(START, "worker")
sub_graph.add_edge("worker", END)

main_graph = StateGraph(MainState)
main_graph.add_node("sub_agent", sub_graph.compile())  # 子图作为节点
main_graph.add_edge(START, "sub_agent")
main_graph.add_edge("sub_agent", END)
```

### 模式二：条件路由

```python
# 路由函数返回节点名或 Send 对象
def router(state):
    if state["task_type"] == "code":
        return "coding_agent"
    elif state["task_type"] == "research":
        return "research_agent"
    else:
        return END

graph.add_conditional_edges("classifier", router)
```

### 模式三：Map-Reduce (Send)

```python
from langgraph.types import Send

# Send 在条件边中实现 fan-out 并行
def assign_workers(state):
    return [
        Send("worker", {"task": task})
        for task in state["tasks"]
    ]

graph.add_conditional_edges("dispatcher", assign_workers)
# 多个 worker 并行执行，结果通过 reducer 合并
```

### 模式四：函数式 API

```python
# func/__init__.py
from langgraph.func import entrypoint, task

@task
async def research(query: str) -> str:
    return await call_llm(f"Research: {query}")

@task
async def write(topic: str) -> str:
    return await call_llm(f"Write about: {topic}")

@entrypoint(checkpointer=MemorySaver())
async def workflow(input: dict):
    # task 返回 Future，支持并行
    r1 = research(input["query1"])
    r2 = research(input["query2"])
    # 并行执行，等待结果
    results = await asyncio.gather(r1, r2)
    return await write("\n".join(results))
```

## 检查点持久化

```python
# checkpoint/base/__init__.py
class BaseCheckpointSaver:
    """检查点保存器"""
    put(config, checkpoint, metadata)    # 保存检查点
    get(config) -> Checkpoint            # 获取检查点
    list(config) -> Iterator             # 列出检查点历史

# 实现：
InMemorySaver      # 内存（开发）
PostgresSaver      # PostgreSQL（生产）
SqliteSaver        # SQLite

# 使用：
app = graph.compile(checkpointer=SqliteSaver.from_conn_string("checkpoints.db"))
```

### 检查点功能

1. **持久化执行**：Agent 崩溃后从最后检查点恢复
2. **人机交互**：`interrupt()` 暂停 → 用户输入 → `Command(resume=...)` 继续
3. **时间旅行调试**：回溯到任意检查点查看状态
4. **流式中间状态**：流式输出图的中间状态

## 中断与恢复

```python
# types.py (line 811)
def interrupt(value: Any) -> Any:
    """暂停执行，将值发送给客户端"""
    # 需要 checkpointer
    # 客户端通过 Command(resume=...) 恢复

# types.py (line 758)
class Command:
    update: dict | None      # 状态变更
    resume: Any | None       # 从中断恢复
    goto: str | Send | None  # 导航到指定节点
    graph: str | None        # 目标图（PARENT 逃出子图）
```

```python
# 使用示例
async def human_review(state):
    # 暂停，等待人类审核
    feedback = interrupt({
        "draft": state["draft"],
        "message": "请审核此草稿"
    })
    return {"feedback": feedback}

# 客户端
result = await app.ainvoke(input)
if result interrupts:
    # 显示给用户
    feedback = get_user_feedback(result.value)
    # 恢复执行
    result = await app.ainvoke(Command(resume=feedback))
```

## Runtime 依赖注入

```python
# runtime.py (line 125)
class Runtime(Generic[ContextT]):
    context: ContextT              # 运行时上下文（不可变）
    store: BaseStore | None        # 持久化键值存储
    stream_writer: Callable        # 流式写入器
    heartbeat: Callable            # 心跳（长时间运行保活）
    previous: Any                  # 线程的上一个返回值
    execution_info: ExecutionInfo  # 执行信息

# 节点声明需要什么，框架注入
async def my_node(state, runtime: Runtime[MyContext]):
    user_id = runtime.context.user_id
    memory = await runtime.store.get(("users", user_id), "prefs")
    ...
```

## prebuilt 组件

```python
# prebuilt/chat_agent_executor.py
from langgraph.prebuilt import create_react_agent

# 一行创建 ReAct Agent
agent = create_react_agent(
    model=ChatOpenAI(model="gpt-4"),
    tools=[search, calculate],
    checkpointer=MemorySaver(),
)

result = await agent.ainvoke({"messages": [HumanMessage("...")]})
```

```python
# prebuilt/tool_node.py
class ToolNode:
    """执行 LLM 工具调用的节点"""
    # 自动从消息中提取 tool_calls
    # 执行工具并返回 ToolMessage

def tools_condition(state):
    """条件路由：有工具调用 → ToolNode，否则 → END"""
```

## 设计模式

### Pregel / 批量同步并行
图在离散的超步骤中运行。每步：计划（哪些 Actor 触发）→ 执行（全部并行）→ 更新 Channel。提供确定性、可复现的执行和自然并行性。

### Builder 模式
`StateGraph` 是流畅构建器，`add_node()` → `add_edge()` → `compile()` 产生不可变可执行图。

### Actor-Channel 模型
节点是 Actor，Channel 是类型化通信缓冲区。解耦生产者和消费者，支持归约器模式。

### 归约器 / BinaryOperatorAggregate
`Annotated[type, reducer]` 状态键由 `BinaryOperatorAggregate` Channel 支持，允许多个并行节点写入同一键。

### 检查点 / 备忘录模式
整个图状态可通过 Channel 的 `checkpoint()` / `from_checkpoint()` 序列化，支持持久化执行、暂停/恢复、时间旅行。

### Map-Reduce via Send
`Send` 对象在条件边中将工作扇出到节点的多个并行实例，通过注解状态键上的归约器扇入。

### 依赖注入
节点通过参数名声明需要什么（`config`、`runtime`、`writer`、`store`），框架检查函数签名并注入。

## 对 FlAgent 的参考价值

1. **StateGraph 编排模型**：FlAgent 可以引入类似的状态图编排，用节点和边定义多 Agent 工作流，替代当前的单 Agent ReAct 循环。
2. **检查点持久化**：FlAgent 当前使用 SQLite 存储会话消息，可以引入检查点机制支持 Agent 执行的暂停/恢复和崩溃恢复。
3. **条件路由**：`add_conditional_edges` 让 LLM 根据任务类型动态选择 Agent，实现智能路由。
4. **Map-Reduce (Send)**：fan-out 并行执行多个子任务，fan-in 合并结果，适合批量处理场景。
5. **interrupt() 人机交互**：暂停 Agent 执行等待用户输入，是 Web UI 中人机协作的关键能力。
6. **Runtime 依赖注入**：节点声明式请求依赖，框架自动注入，比当前 Agent 工厂模式更灵活。
7. **create_react_agent 预构建组件**：一行代码创建 ReAct Agent，降低多 Agent 开发门槛。
