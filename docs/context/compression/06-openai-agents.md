# OpenAI Agents SDK 上下文压缩策略

## 架构概览

OpenAI Agents SDK 采用**双列表模式 + Handoff 过滤**策略。不提供内置自动压缩，而是通过钩子和过滤器让用户实现自定义压缩。

## 双列表模式

```python
# src/agents/run.py (lines 1284-1293)
# 每次 turn 后：

# generated_items：模型面对的输入（可被 handoff 过滤）
generated_items = turn_result.pre_step_items + turn_result.new_step_items

# session_items：完整未过滤历史（用于可观测性和会话持久化）
session_items.extend(turn_session_items)
```

**关键设计**：`generated_items` 是发送给模型的内容（可能被 handoff 过滤），而 `session_items` 保留一切。

## call_model_input_filter

```python
# src/agents/run_config.py (line 291)
class RunConfig:
    call_model_input_filter: Callable[[CallModelData], MaybeAwaitable[ModelInputData]] | None = None
    """This allows you to edit the input sent to the model e.g. to stay within a token limit."""
```

```python
# src/agents/run_internal/turn_preparation.py (lines 51-85)
# 每次模型调用前立即调用
def prepare_turn_input(input_items, instructions, filter):
    if filter:
        data = CallModelData(input_items=input_items, instructions=instructions)
        result = await filter(data)
        return result.input_items, result.instructions
    return input_items, instructions
```

**使用场景**：实现 token 截断、消息压缩、上下文裁剪。

## HandoffInputFilter

```python
# src/agents/handoffs/__init__.py (lines 43-86)
@dataclass
class HandoffInputData:
    input_history: list           # Runner.run() 调用前的历史
    pre_handoff_items: list       # handoff 轮次之前生成的条目
    new_items: list               # handoff 轮次本身的条目
    run_context: RunContextWrapper
    input_items: list | None      # 下个 Agent 的模型输入（可被过滤器覆盖）

HandoffInputFilter = Callable[[HandoffInputData], HandoffInputData]
```

```python
# src/agents/run_internal/turn_resolution.py (lines 487-562)
async def execute_handoffs(handoff, run_config, ...):
    # 1. 检查 per-handoff filter → 回退到 run_config.handoff_input_filter
    # 2. 构建 HandoffInputData（完整历史）
    # 3. 如果有 filter，调用它
    # 4. filter 的 input_items 成为下个 Agent 的模型输入
    # 5. new_items 保留在会话历史中
```

## nest_handoff_history

```python
# src/agents/handoffs/history.py (lines 71-112)
def nest_handoff_history(handoff_input_data, history_mapper=None):
    """将整个先前对话转录折叠为单条助手消息"""

    # 1. 规范化输入历史，展平先前嵌套的历史
    # 2. 构建单个转录列表
    # 3. 使用 history_mapper 包装：
    #    <CONVERSATION HISTORY>
    #    ...完整转录...
    #    </CONVERSATION HISTORY>
    # 4. 过滤掉已摘要的条目（function_call, function_call_output, reasoning）
```

```python
# 决策逻辑（turn_resolution.py lines 490-495）：
should_nest = handoff.nest_handoff_history or run_config.nest_handoff_history
# per-handoff 覆盖优先于 RunConfig（默认 False）
```

## responses.compact 服务端压缩

```python
# src/agents/memory/openai_responses_compaction_session.py
class OpenAIResponsesCompactionSession:
    DEFAULT_COMPACTION_THRESHOLD = 10  # 候选条目数

    async def run_compaction(self, args):
        # 1. 选择候选（排除 user 消息和现有 compaction 条目）
        # 2. 调用 client.responses.compact()
        #    - previous_response_id 模式：基于最后响应
        #    - input 模式：基于输入列表
        #    - auto 模式：自动选择
        # 3. 替换底层会话条目为压缩输出
```

## Session Limit

```python
# src/agents/memory/session_settings.py (lines 24-33)
class SessionSettings:
    limit: int | None = None
    """Maximum number of items to retrieve. If None, retrieves all items."""

# Session 协议接受 limit 参数
async def get_items(limit: int | None = None) -> list[TResponseInputItem]
```

## RunState 上下文管理

```python
# src/agents/run_state.py (lines 183-321)
class RunState:
    _generated_items: list   # 模型输入（可能被 handoff 过滤）
    _session_items: list     # 完整未过滤历史
    _model_responses: list   # 所有模型响应
    _max_turns: int          # 最大轮次（默认 10）
    _current_turn: int       # 当前轮次
    _current_agent: Agent    # 当前 Agent
```

**恢复时**：`from_json()` 重建完整状态，包括两个列表的区分。

## 对 FlAgent 的参考价值

1. **双列表模式**：分离"模型可见"和"完整历史"，允许 handoff 过滤而不丢失信息
2. **call_model_input_filter**：每次模型调用前的自定义过滤钩子，是实现 token 截断的理想位置
3. **nest_handoff_history**：将整个历史折叠为单条消息，适合 handoff 后的上下文清理
4. **responses.compact**：服务端压缩 API，减少客户端计算负担

## 关键文件

| 文件 | 用途 |
|------|------|
| `src/agents/run.py` | 运行循环，双列表模式 |
| `src/agents/run_config.py` | call_model_input_filter |
| `src/agents/handoffs/__init__.py` | HandoffInputFilter |
| `src/agents/handoffs/history.py` | nest_handoff_history |
| `src/agents/run_internal/turn_preparation.py` | 模型输入准备 |
| `src/agents/run_internal/turn_resolution.py` | handoff 执行 |
| `src/agents/memory/openai_responses_compaction_session.py` | 服务端压缩 |
| `src/agents/run_state.py` | RunState |
