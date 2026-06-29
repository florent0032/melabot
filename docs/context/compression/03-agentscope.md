# AgentScope 上下文压缩策略

## 架构概览

AgentScope 采用**结构化摘要 + 工具结果卸载**策略。压缩在 ReAct 循环的每次推理前触发。

## 压缩触发

```python
# agent/_agent.py (lines 300-491)
async def _compress_context_impl(self):
    # 估算当前 token
    kwargs = await self._prepare_model_input()
    estimated_tokens = await self.model.count_tokens(**kwargs)

    # 触发条件
    threshold = cfg.trigger_ratio * self.model.context_size  # 默认 80%
    if estimated_tokens < threshold:
        return  # 未达阈值
```

## 分割逻辑：_split_context_for_compression

```python
# agent/_agent.py (lines 1676-1777)
async def _split_context_for_compression(self, to_reserved_tokens):
    """
    线性扫描从尾部找到分割点
    """
    # Phase 1: 消息级扫描
    msg_index = len(self.state.context) - 1
    while msg_index >= 0:
        reserved_tokens = await self.model.count_tokens(
            system_msg + self.state.context[msg_index:], tools,
        )
        if reserved_tokens >= to_reserved_tokens:
            break
        msg_index -= 1

    # Phase 2: 块级扫描（边界消息内）
    # 在边界消息内找到精确分割点

    # Phase 3: 工具对完整性检查
    # 确保不拆分 tool_call/result 对

    # Phase 4: 最终分割
    msgs_to_compress = context[:msg_index] + [boundary_msg_to_compress]
    msgs_to_reserve = [boundary_msg_to_reserve] + context[msg_index+1:]
    return msgs_to_compress, msgs_to_reserve
```

## 结构化摘要生成

### SummarySchema

```python
# agent/_config.py (lines 9-53)
class SummarySchema(BaseModel):
    task_overview: str = Field(max_length=300)       # 核心请求、成功标准、约束
    current_state: str = Field(max_length=300)        # 完成的事项、创建的文件
    important_discoveries: str = Field(max_length=300) # 技术约束、决策、错误
    next_steps: str = Field(max_length=200)           # 具体行动、阻塞项
    context_to_preserve: str = Field(max_length=300)  # 用户偏好、领域细节
```

### summary_template

```python
# agent/_config.py (lines 90-109)
<system-info>Here is a summary of your previous work
# Task Overview
{task_overview}

# Current State
{current_state}

# Important Discoveries
{important_discoveries}

# Next Steps
{next_steps}

# Context to Preserve
{context_to_preserve}</system-info>
```

### 压缩提示词

```python
# agent/_config.py (lines 71-79)
compression_prompt = """
<system-hint>You have been working on the task described above but have not yet
completed it. Now write a continuation summary that will allow you to resume work
efficiently in a future context window where the conversation history will be
replaced with this summary. Your summary should be structured, concise, and
actionable.</system-hint>
"""
```

### 压缩执行

```python
# agent/_agent.py (lines 377-470)
async def _compress_context_impl(self):
    # 构建压缩消息
    msgs_system = [system_prompt]
    if self.state.summary:
        msgs_system.append(UserMsg(content=self.state.summary))

    # 溢出检测
    compression_tokens = await self.model.count_tokens(msgs_system + msgs_to_compress + compression_prompt)
    if compression_tokens > model.context_size:
        context_overflow = True

    # 调用 LLM 生成结构化输出
    res = await model.generate_structured_output(
        messages=msgs_system + msgs_to_compress + [UserMsg(compression_prompt)],
        tools=[SummarySchema.tool_schema()],
        schema=SummarySchema,
    )

    # 格式化为摘要
    self.state.summary = cfg.summary_template.format(**res.content)

    # 卸载压缩消息（可选）
    if self.offloader:
        path = await self.offloader.offload_context(session_id, msgs_to_compress)
        self.state.summary += f"\n<system-reminder>Compressed context offloaded to '{path}'</system-reminder>"

    # 更新上下文
    self.state.context = msgs_to_reserve
```

## 溢出回退

```python
# agent/_agent.py (lines 429-467)
# 如果压缩提示本身超过上下文窗口：
if context_overflow and exception:
    # 渐进移除最旧消息
    for i in range(1, len(msgs_to_compress)):
        reduced = msgs_to_compress[i:]
        if count_tokens(reduced) < trigger_ratio * context_size:
            # 重试
            res = await model.generate_structured_output(reduced, ...)
            break
```

## 工具结果压缩

```python
# agent/_agent.py (lines 1805-1951)
async def _split_tool_result_for_compression(self, output, tool_result_limit=3000):
    """
    工具执行时即时压缩
    """
    # 1. 计算 token
    if tokens <= tool_result_limit:
        return output, None  # 不需要压缩

    # 2. 从尾部扫描找到分割点
    boundary_index = find_boundary(output_blocks, tool_result_limit)

    # 3. 分割文本块（按比例）
    if isinstance(boundary_block, TextBlock):
        # 计算保留比例
        reserved_ratio = remaining_budget / boundary_tokens
        split_point = int(len(text) * reserved_ratio)
        reserved_text = text[:split_point]
        offloaded_text = text[split_point:]

    # 4. 创建两个 ToolResultBlock
    reserved_block = ToolResultBlock(content=reserved_blocks)
    offloaded_block = ToolResultBlock(content=offloaded_blocks)
    return reserved_block, offloaded_block
```

## Offloader 协议

```python
# workspace/_offload_protocol.py (lines 1-45)
class Offloader(Protocol):
    async def offload_context(self, session_id: str, msgs: list[Msg]) -> str:
        """卸载压缩上下文，返回路径"""

    async def offload_tool_result(self, session_id: str, tool_result: ToolResultBlock) -> str:
        """卸载工具结果，返回路径"""

# LocalWorkspace 实现：
# offload_context → {workdir}/sessions/{session_id}/context.jsonl
# offload_tool_result → {workdir}/sessions/{session_id}/tool_result-{id}.txt
```

## 文件读取缓存清理

```python
# agent/_agent.py (lines 1779-1803)
async def _clear_unreserved_read_cache(self, msgs_to_reserve):
    # 扫描保留消息中的 Read 工具调用
    reserved_paths = set()
    for msg in msgs_to_reserve:
        for block in msg.content:
            if isinstance(block, ToolCallBlock) and block.name == "Read":
                reserved_paths.add(block.input["file_path"])

    # 清除不再引用的缓存
    self.state.tool_context.clean_file_cache(reserved_paths)
```

## 上下文组装

```python
# agent/_agent.py (lines 1973-2001)
async def _prepare_model_input(self):
    messages = [SystemMsg(content=system_prompt)]
    if self.state.summary:
        messages.append(UserMsg(content=self.state.summary))  # 摘要作为用户消息
    messages.extend(self.state.context)
    tools = await self.toolkit.get_tool_schemas(activated_groups)
    return {"messages": messages, "tools": tools}
```

## Token 估算

```python
# model/_base.py (lines 296-371)
class ChatModelBase:
    async def count_tokens(self, messages, tools):
        acc_text = ""
        # 累积所有文本内容
        # URLSource → 添加 URL 字符串
        # Base64Source → len(data) // 4
        # 最终：int(len(acc_text.encode("utf-8")) / 4 + 0.5)
        # 约 4 字节 = 1 token
```

## 配置参数

| 参数 | 默认值 | 约束 | 说明 |
|------|--------|------|------|
| trigger_ratio | 0.8 | (0, 0.9) | 触发压缩的 token 比率 |
| reserve_ratio | 0.1 | (0, 0.9) | 压缩后保留的 token 比率 |
| tool_result_limit | 3000 | — | 单个工具结果的 token 上限 |
| compression_prompt | 见上文 | — | 压缩提示词 |
| summary_template | 见上文 | — | 摘要模板 |
| summary_schema | SummarySchema | — | 结构化输出 Schema |

## 关键文件

| 文件 | 行数 | 用途 |
|------|------|------|
| `agent/_agent.py` | 300-491 | _compress_context_impl |
| `agent/_agent.py` | 1676-1777 | _split_context_for_compression |
| `agent/_agent.py` | 1805-1951 | _split_tool_result_for_compression |
| `agent/_agent.py` | 1779-1803 | _clear_unreserved_read_cache |
| `agent/_config.py` | 9-53 | SummarySchema |
| `agent/_config.py` | 56-125 | ContextConfig |
| `model/_base.py` | 296-371 | count_tokens |
| `workspace/_offload_protocol.py` | 1-45 | Offloader 协议 |
