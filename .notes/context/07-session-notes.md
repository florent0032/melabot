# SessionNoteTaker — 后台会话笔记

## 设计来源

参考 Claude Code 的 SessionMemory 设计：在对话过程中**异步**提取结构化笔记，不阻塞主对话流。

**文件**：`flagent/core/memory/session_note.py`

## 核心特性

1. **后台异步**：使用 `asyncio.create_task()` 在后台运行，不阻塞主对话
2. **条件触发**：基于 token 增长量和工具调用次数触发，不是每轮都提取
3. **增量更新**：每次提取只更新有新信息的部分，保留已有内容
4. **持久化**：笔记保存为 Markdown 文件，可被后续 run 加载

## 笔记模板

```markdown
# 会话笔记

## 当前状态
{current_state}

## 任务描述
{task_spec}

## 涉及文件
{files}

## 工作流程
{workflow}

## 错误和修正
{errors}

## 学到的知识
{learnings}

## 关键结果
{key_results}

## 工作日志
{worklog}
```

## 触发条件

```python
DEFAULT_MIN_TOKENS_TO_INIT = 20000           # 首次提取所需最小 token 数
DEFAULT_MIN_TOKENS_BETWEEN_UPDATE = 1000     # 两次提取间最小 token 增长
DEFAULT_MIN_TOOL_CALLS_BETWEEN_UPDATE = 2    # 两次提取间最小工具调用数
```

### 首次提取

```python
if not self._initialized:
    return self._total_tokens_seen >= self._min_tokens_to_init  # 20000
```

**理由**：对话刚开始时信息太少，提取意义不大。等到 20K token 后，有足够的上下文值得提取。

### 后续更新

```python
return (
    self._tokens_since_last_update >= self._min_tokens_between_update  # 1000
    and self._tool_calls_since_last_update >= self._min_tool_calls_between_update  # 2
)
```

**双条件**：token 增长超过 1000 **且** 工具调用超过 2 次。两个条件都满足才触发，避免：
- 只看 token：纯文本对话频繁触发
- 只看工具调用：无工具的对话永不触发

## 提取流程

```python
async def _do_extract(self, messages):
    # 1. 加载已有笔记
    self._current_note = self._load_note()  # 从 .data/session_notes/{session_id}.md

    # 2. 准备最近消息文本（截断到 8000 字符）
    recent_text = _messages_to_text(messages[-20:])

    # 3. 构建 prompt：当前笔记 + 最近消息
    prompt = _EXTRACT_PROMPT.format(
        current_note=self._current_note or "(无)",
        recent_messages=recent_text,
    )

    # 4. 调用 LLM 提取
    response = await self._llm_call([{"role": "user", "content": prompt}], "")

    # 5. 解析 JSON 响应
    updates = self._parse_response(response)

    # 6. 应用更新并保存
    if updates:
        self._apply_updates(updates)
        self._save_note()  # 写入 .data/session_notes/{session_id}.md

    # 7. 重置计数器
    self._initialized = True
    self._tokens_since_last_update = 0
    self._tool_calls_since_last_update = 0
```

## 提取 Prompt

```python
_EXTRACT_PROMPT = """你是一个会话笔记提取器。根据以下对话内容，更新会话笔记。

当前笔记：
{current_note}

最近的对话消息：
{recent_messages}

请用 JSON 格式更新笔记的每个部分。只更新有新信息的部分，保留已有内容。
格式：
{
  "current_state": "...",
  "task_spec": "...",
  "files": "...",
  "workflow": "...",
  "errors": "...",
  "learnings": "...",
  "key_results": "...",
  "worklog": "..."
}
"""
```

**关键**：prompt 明确要求"只更新有新信息的部分，保留已有内容"，实现增量更新。

## 在 Runner 中的集成

```python
# runner.py 的 run() 方法中

# 1. 初始化
session_note_taker = SessionNoteTaker(
    session_id=resolved_session_id,
    llm_call=agent._selector_llm,
)

# 2. 历史消息计入
session_note_taker.on_messages(history_messages + [userMessage])

# 3. 每轮循环结束后
while tries < agent.config.maxTurns:
    currentStepResponse = await run_single_step(...)

    # 通知 SessionNoteTaker
    if session_note_taker:
        session_note_taker.add_usage(currentStepResponse.usage.total_tokens)
        session_note_taker.add_tool_calls(currentStepResponse.tool_use_count)
        await session_note_taker.try_extract(conversation)  # 满足条件则后台提取
```

## Token 统计的双重来源

```python
# 方式 1：文本估算（用于历史消息加载时）
def on_messages(self, messages):
    for msg in messages:
        tokens = _estimate_tokens(content)
        self._total_tokens_seen += tokens

# 方式 2：LLM 返回的真实用量（更准确）
def add_usage(self, token_count):
    self._total_tokens_seen += token_count
    self._tokens_since_last_update += token_count
```

**优先使用方式 2**：LLM API 返回的 `usage.total_tokens` 比文本估算准确得多。方式 1 只用于加载历史消息时（没有 LLM 返回值）。

## 笔记文件的存储

```
.data/
└── session_notes/
    ├── abc123.md    # session_id=abc123 的笔记
    ├── def456.md    # session_id=def456 的笔记
    └── ...
```

每个会话一个 Markdown 文件，内容即为模板填充后的结构化笔记。

## 与会话压缩的协作

SessionNoteTaker 提取的笔记可以作为会话压缩时的**高质量摘要源**：

1. SessionNoteTaker 在对话过程中持续维护结构化笔记
2. 会话压缩时，如果有笔记文件，可以参考它生成更好的摘要
3. 笔记中的【任务描述】【关键结果】等字段直接对应摘要 prompt 的维度

这种设计让压缩质量更高，因为笔记是在对话过程中逐步积累的，而不是压缩时一次性提取的。
