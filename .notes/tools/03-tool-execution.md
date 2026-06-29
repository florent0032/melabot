# 工具执行流程

## 执行链路概览

```
LLM Response
    ↓
extract_tool_calls() → List[ToolUseBlock]
    ↓
run_single_step() 循环处理每个 ToolUseBlock
    ↓
_handle_tool_call() 判断桥接/普通
    ↓
ToolExecutor.execute_single_tool()
    ↓
ToolRegistry.get(name) → LLMToolDef
    ↓
LLMToolDef.handler(input_params)
    ↓
ToolResultBlock → 追加到消息列表
```

## ToolUseBlock 与 ToolResultBlock

定义在 `flagent/core/configs/schemas/tool.py`：

```python
class ToolUseBlock(BaseModel):
    type: Literal["tool_use"] = "tool_use"
    id: str = ""           # LLM 生成的调用 ID
    name: str = ""         # 工具名称
    input: Dict[str, Any]  # 工具参数

class ToolResultBlock(BaseModel):
    type: Literal["tool_result"] = "tool_result"
    name: str              # 工具名称
    tool_call_id: str = "" # 对应的 ToolUseBlock.id
    content: Any = None    # 执行结果（JSON 字符串）
    is_error: bool = False # 是否出错
```

## ToolExecutor

定义在 `flagent/core/tools/tool_executor.py`，负责单个工具调用的执行和错误处理。

### execute_single_tool()

```python
async def execute_single_tool(self, tool_call: ToolUseBlock) -> ToolResultBlock:
    tool = self.agent.tool_registry.get(tool_call.name)
    input_params = tool_call.input

    # 1. 检测 _raw 参数（JSON 解析失败的 fallback）
    if "_raw" in input_params and len(input_params) == 1:
        raw = input_params["_raw"]
        return ToolResultBlock(
            name=tool_call.name,
            tool_call_id=tool_call.id,
            content=json.dumps({
                "status": "error",
                "detail": f"参数格式错误。请严格按照工具的参数 schema 重新调用。"
                          f"原始内容（前 200 字符）：{raw[:200]}"
            }),
            is_error=True,
        )

    # 2. 正常执行
    result = await tool.handler(input_params)
    return ToolResultBlock(
        name=tool_call.name,
        tool_call_id=tool_call.id,
        content=json.dumps(result, ensure_ascii=False),
        is_error=False,
    )
```

### `_raw` 参数处理——特色设计

当 LLM 返回的 tool_call 参数无法解析为 JSON 对象时，框架不会崩溃，而是将原始字符串包装为 `{"_raw": "..."}` 传入。`ToolExecutor` 检测到这种情况后，返回一个**友好的错误提示**，告诉 LLM 按 schema 重新调用。

这是一个**自愈机制**：LLM 看到错误后会修正参数格式重试，而不是整个对话崩溃。

```python
# run_loop.py 中 _handle_tool_call 的简化逻辑
if not search_activated or tub.name not in BRIDGE_TOOL_NAMES:
    return await tool_executor.execute_single_tool(tub)
```

## run_single_step() 中的工具处理

定义在 `flagent/core/agent/run_loop.py`，这是单次 LLM 调用 + 工具执行的完整流程：

### 1. Schema 准备

```python
schema_mode = getattr(options, "schema_mode", "full")
raw_schemas = agent.tool_registry.get_schema(schema_mode)

# Phase 3: 渐进式工具披露
tool_schemas = raw_schemas
if tool_search_engine is not None:
    tool_schemas, search_activated = tool_search_engine.assemble(raw_schemas)
```

### 2. LLM 调用（带重试）

```python
async def _do_llm_call():
    if stream:
        return await _stream_llm_response(agent, formatted_messages, tool_schemas, options, on_event)
    else:
        return await agent.provider.chat(formatted_messages, agent.model, tools=tool_schemas)

response = await retry_with_backoff(_do_llm_call, config=RetryConfig(max_retries=3))
```

### 3. 提取工具调用

```python
tool_parts: List[ToolUseBlock] = extract_tool_calls(response=response)
content_parts: List[InputContent] = extract_content_messages(response=response)
```

### 4. 逐个执行工具

```python
if TOOL_CALL:
    tool_results: List[ToolResultBlock] = []
    for tub in tool_parts:
        # emit tool_call 事件
        await emit(on_event, RunEvent("tool_call", {"id": tub.id, "name": tub.name, "input": tub.input}))

        # 触发 on_tool_start hook
        await fire_hooks(hooks, agent.hook, "on_tool_start", hook_ctx, tool_name=tub.name, tool_input=tub.input)

        # 执行工具（桥接 or 普通）
        block = await _handle_tool_call(tub, tool_executor, tool_search_engine, search_activated)

        tool_results.append(block)

        # emit tool_result 事件
        await emit(on_event, RunEvent("tool_result", {"id": tub.id, "name": block.name, "content": block.content}))

        # 触发 on_tool_end hook
        await fire_hooks(hooks, agent.hook, "on_tool_end", hook_ctx, tool_name=tub.name, tool_result=block.content)

    # 构建工具消息，追加到对话
    toolMessage = await construct_tool_message(tool_results)
    new_messages.append(toolMessage)
```

### 5. 返回 CurrentStepResponse

```python
@dataclass
class CurrentStepResponse:
    messages: List[LLMMessage]     # 新产生的消息（assistant + tool）
    event: str                     # "normal" | "quit" | "error"
    usage: TokenUsage              # token 用量
    tool_calls: List[ToolCallRecord]  # 工具调用记录
    tool_use_count: int            # 当前步工具调用数量
```

- `event="normal"`：有工具调用，需要继续循环
- `event="quit"`：无工具调用，LLM 直接回复文本，循环结束
- `event="error"`：执行出错

## 桥接工具拦截

`_handle_tool_call()` 是桥接工具的分发中心：

```python
async def _handle_tool_call(tub, tool_executor, engine, search_activated):
    # 非桥接工具 → 正常执行
    if not search_activated or tub.name not in BRIDGE_TOOL_NAMES:
        return await tool_executor.execute_single_tool(tub)

    # tool_search → BM25/LLM 搜索
    if tub.name == "tool_search":
        result_json = await engine.dispatch_tool_search(tub.input)
        return ToolResultBlock(name=tub.name, tool_call_id=tub.id, content=result_json)

    # tool_describe → 返回目标工具的完整 schema
    if tub.name == "tool_describe":
        result_json = engine.dispatch_tool_describe(tub.input)
        return ToolResultBlock(name=tub.name, tool_call_id=tub.id, content=result_json)

    # tool_call → 解析参数并转发给真实工具
    if tub.name == "tool_call":
        real_name, real_args, err = engine.dispatch_tool_call(tub.input)
        if err:
            return ToolResultBlock(name=tub.name, tool_call_id=tub.id, content=json.dumps({"error": err}), is_error=True)
        real_tub = ToolUseBlock(id=tub.id, name=real_name, input=real_args)
        return await tool_executor.execute_single_tool(real_tub)  # 转发
```

## 事件流

工具执行过程中产生两个事件：

```python
RunEvent("tool_call", {"id": tub.id, "name": tub.name, "input": tub.input}, phase="tool_calling")
RunEvent("tool_result", {"id": tub.id, "name": block.name, "content": block.content, "isError": block.is_error})
```

这些事件通过 `OnEvent` 回调传递给 Server 层，被转换为 SSE 推送给前端。前端据此显示"正在调用 XX 工具..."的状态指示器和工具调用/结果卡片。

## 错误处理策略

| 场景 | 处理方式 |
|---|---|
| 工具不存在 | `ToolRegistry.execute()` 返回 `{"error": "Unknown tool: X"}` |
| `_raw` 参数 | 返回错误提示，让 LLM 重试 |
| 执行异常 | `try/except` 捕获，包装为 `is_error=True` 的 ToolResultBlock |
| JSON 序列化失败 | `ensure_ascii=False` 保证中文正常 |
| 桥接工具解析失败 | 返回错误信息，不转发 |

关键原则：**工具错误永远不会中断对话循环**。错误被包装为 ToolResultBlock 返回给 LLM，LLM 可以根据错误信息调整策略重试。
