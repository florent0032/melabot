# LangGraph 上下文压缩策略

## 架构概览

LangGraph **不提供内置上下文压缩**。它通过 Channel 快照管理状态，通过扩展点（pre_model_hook、外部节点）支持用户实现压缩。

## Channel 状态累积

```python
# libs/langgraph/langgraph/graph/message.py (lines 61-244)
def add_messages(left, right):
    """消息归约器：默认追加，相同 ID 更新"""
    # 默认行为：追加
    # 相同 ID：替换（upsert）
    # RemoveMessage：按 ID 删除
    # REMOVE_ALL_MESSAGES：清除所有，只保留之后的消息
    # 缺失 ID：自动分配 UUID
```

```python
# MessagesState (line 372-373)
class MessagesState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    # 使用 add_messages 作为归约器
    # 消息在每个图步骤后累积
```

## 无内置压缩

LangGraph 的 `add_messages` 归约器是纯追加的。框架层面没有截断、摘要或 token 计数。

**上下文管理委托给用户代码**，通过两个机制：

### 1. pre_model_hook

```python
# libs/prebuilt/langgraph/prebuilt/chat_agent_executor.py (lines 396-424)
# create_react_agent 的可选钩子

# 钩子在 LLM 节点前运行
# 可以返回：
#   {"messages": [RemoveMessage(REMOVE_ALL_MESSAGES), ...]}  → 替换消息列表
#   {"llm_input_messages": [...]}  → 提供独立的 LLM 输入（不修改状态）
```

### 2. SummarizationNode（LangMem）

```python
# LangMem 提供的可插拔节点
from langmem.short_term.summarization import SummarizationNode

# 集成到 LangGraph 图中：
graph = StateGraph(State)
graph.add_node("summarize", SummarizationNode(
    model=ChatOpenAI(),
    max_tokens_before_summary=10000,
    input_messages_key="messages",
    output_messages_key="summarized_messages",
))
```

### 3. RemoveMessage

```python
from langgraph.graph.message import RemoveMessage, REMOVE_ALL_MESSAGES

# 按 ID 删除单条消息
graph.add_node("cleanup", lambda state: {
    "messages": [RemoveMessage(id=msg.id) for msg in state["messages"][:-5]]
})

# 清除所有消息
graph.add_node("reset", lambda state: {
    "messages": [RemoveMessage(id=REMOVE_ALL_MESSAGES)]
})
```

## remaining_steps 限制

```python
# libs/prebuilt/langgraph/prebuilt/chat_agent_executor.py (line 62)
class AgentState(TypedDict):
    messages: Annotated[Sequence[BaseMessage], add_messages]
    remaining_steps: RemainingSteps

# 当 remaining_steps < 2 且有工具调用时：
# 返回 "Sorry, need more steps" 而非再次 LLM 调用
# 这是一种隐式的上下文管理（防止无限循环）
```

## Checkpoint 状态快照

```python
# 每个图步骤边界，完整状态通过 Channel 快照保存
# 这不是压缩，而是持久化
# 允许：
#   - 崩溃恢复
#   - 暂停/恢复（interrupt/Command）
#   - 时间旅行调试

# 检查点大小 = 完整状态大小（无压缩）
```

## 对 FlAgent 的参考价值

1. **pre_model_hook 模式**：在 LLM 调用前的钩子中实现压缩，不修改持久状态
2. **SummarizationNode**：可插拔的摘要节点，FlAgent 可以实现类似的模块化压缩组件
3. **RemoveMessage**：消息级删除能力，比轮次级截断更细粒度
4. **remaining_steps**：隐式的循环限制，防止上下文无限增长
5. **Channel 归约器**：`add_messages` 的 upsert 语义允许消息级别的精确控制

## 关键文件

| 文件 | 用途 |
|------|------|
| `libs/langgraph/langgraph/graph/message.py` | add_messages 归约器 |
| `libs/langgraph/langgraph/graph/state.py` | StateGraph 构建器 |
| `libs/langgraph/langgraph/channels/binop.py` | BinaryOperatorAggregate |
| `libs/prebuilt/langgraph/prebuilt/chat_agent_executor.py` | create_react_agent |
| `libs/langmem/src/langmem/short_term/summarization.py` | SummarizationNode |
