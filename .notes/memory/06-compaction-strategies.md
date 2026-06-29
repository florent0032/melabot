# 会话压缩策略详解

## 三种压缩模式

`SQLiteSessionStore.compact()` 支持三种模式：

**文件**：`flagent/core/memory/session_db.py`

### 1. summarize — LLM 摘要压缩

```python
if mode == "summarize":
    active = await self.load()              # 加载 active=1 的消息
    old_messages = active[:-preserve_last_n]  # 旧消息（需要压缩）
    keep_messages = active[-preserve_last_n:]  # 新消息（保留）

    # LLM 生成摘要
    summary_text = await summarizer(old_messages)

    # 追加摘要
    await self.append_summary(summary_text)

    # 旧消息软删
    await self.deactivate_before(keep_last_n=preserve_last_n + 1)
```

**效果**：
- 旧消息 → 1 条摘要（SystemMessage，item_type="summary"）
- 新消息 → 原样保留
- 旧消息不删除，只是 active=0

**摘要格式**：
```python
async def append_summary(self, content):
    summary_msg = SystemMessage(content=[TextBlock(text="[历史对话摘要]\n" + content)])
    await self.insert(summary_msg, item_type_override="summary")
```

存为 SystemMessage 的好处：`load()` 回来就是标准 Pydantic 消息，能直接拼入 conversation。

### 2. rolling_window — 滚动窗口

```python
elif mode == "rolling_window":
    conn.execute("""
        DELETE FROM messages WHERE session_id = ?
        AND id NOT IN (
            SELECT id FROM messages WHERE session_id = ?
            ORDER BY id DESC LIMIT ?
        )
    """, (self.session_id, self.session_id, preserve_last_n))
```

**效果**：硬删，只保留最近 N 条消息。简单粗暴，适合不需要历史审计的场景。

### 3. truncate — 截断

与 `rolling_window` 实现相同，都是硬删保留最近 N 条。

## LLM 摘要器

**文件**：`flagent/core/memory/summarizer.py`

### 构造过程

```python
def make_llm_summarizer(agent):
    async def _summarize(old_messages):
        history_text = render_messages_for_summary(old_messages)
        prompt = SESSION_SUMMARY_PROMPT.format(history_text=history_text)
        resp = await agent.provider.chat(openai_messages, agent.model, tools=None)
        return resp.content
    return _summarize
```

**设计**：session_db 不依赖任何 LLM provider。摘要逻辑由调方通过 `summarizer` 回调注入。

### 摘要 Prompt

```python
SESSION_SUMMARY_PROMPT = """你是一个「对话历史摘要器」。

请按以下结构输出（用简洁中文）：

【任务概述】当前用户在做什么、目标是什么。
【当前状态】已完成的步骤、已得到的结果/文件/数据。
【关键发现】重要事实、约束、踩过的坑及结论。
【待办/下一步】尚未完成的事、阻塞点。
【需保留的上下文】用户偏好、专有名词、之前的承诺等不能丢的信息。

待摘要的历史对话如下：
---
{history_text}
---
"""
```

**五个维度**确保摘要的完整性和可续接性。

### 消息渲染

```python
def render_messages_for_summary(messages):
    lines = []
    for m in messages:
        role = m.role.upper()
        parts = []
        for block in m.content:
            if isinstance(block, TextBlock):
                parts.append(block.text)
            elif isinstance(block, ToolResultBlock):
                parts.append(f"[工具结果 {block.name}]: {block.content}")
        for tc in getattr(m, "tool_calls", []) or []:
            if isinstance(tc, ToolUseBlock):
                parts.append(f"[调用工具 {tc.name} 参数={tc.input}]")
        lines.append(f"[{role}] " + " ".join(parts))
    return "\n".join(lines)
```

## 触发时机

```python
# runner.py
async def _maybe_compact_session(self, session, agent, context, preserve_last_n, on_event):
    active = await session.load()
    if len(active) <= preserve_last_n:
        return  # 消息太少

    est = TokenCounter().get_total_tokens(active)
    threshold = context.context_threshold  # 默认 50000
    if est < threshold:
        return  # 未达阈值

    # 触发压缩
    await emit(on_event, RunEvent("compacting", {"estTokens": est}, phase="compacting"))
    await session.compact(
        strategy={"mode": "summarize", "preserve_last_n": preserve_last_n},
        summarizer=make_llm_summarizer(agent),
    )
```

**条件**：
1. 消息数 > preserve_last_n（默认 20）
2. 估算 token >= context_threshold（默认 50000）

## 软删 vs 硬删

| | summarize | rolling_window / truncate |
|---|---|---|
| **旧消息处理** | 软删（active=0） | 硬删（DELETE） |
| **审计** | 保留完整历史 | 丢失旧消息 |
| **恢复** | `load(include_inactive=True)` | 不可恢复 |
| **空间** | 不释放 | 释放 |
| **推荐场景** | 生产环境 | 测试/临时会话 |

## load() 的排序逻辑

```python
SELECT data FROM messages
WHERE session_id = ? AND active = 1
ORDER BY
    CASE WHEN item_type = 'summary' THEN 0 ELSE 1 END,  -- summary 排最前
    id ASC                                                 -- 其余按时间
```

**效果**：summary 消息总是排在最前面，因为它代表被压缩的历史。LLM 看到的顺序是：`[summary] [最近消息1] [最近消息2] ...`

## load_for_prompt() — 专用加载

```python
async def load_for_prompt(self, recent_k=20, include_summary=True):
    recent_items = await self.get_recent(recent_k)
    if not include_summary:
        return recent_items
    summaries = await self.get_by_type("summary", limit=1)
    return summaries + recent_items
```

**用途**：专门为 Agent 拼 prompt 设计。取最后一条摘要 + 最近 K 条消息，避免加载全部历史。
