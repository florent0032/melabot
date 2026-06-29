# 会话压缩（Session Compaction）

## 与轮内压缩的区别

| | 轮内压缩（ContextManager） | 会话压缩（Session Compaction） |
|---|---|---|
| **时机** | 每轮 LLM 调用前 | run 结束后 |
| **作用范围** | 当前 run 的 conversation | 持久化到 SQLite 的历史消息 |
| **目的** | 保证本轮不爆 token | 减少历史体积，下次 run 加载更少 |
| **持久化** | 不持久化（临时处理） | 直接修改 SQLite 中的消息 |

## 触发条件

在 `AgentRunner.run()` 的最后：

```python
async def _maybe_compact_session(self, session, agent, context, preserve_last_n, on_event):
    # 1. 加载持久化的历史消息
    active = await session.load()
    if len(active) <= preserve_last_n:
        return  # 消息太少，不压缩

    # 2. 估算 token
    est = TokenCounter().get_total_tokens(active)
    threshold = context.context_threshold  # 默认 50000
    if est < threshold:
        return  # 未达阈值

    # 3. 触发压缩
    await emit(on_event, RunEvent("compacting", {"estTokens": est}, phase="compacting"))
    await session.compact(
        strategy={"mode": "summarize", "preserve_last_n": preserve_last_n},
        summarizer=make_llm_summarizer(agent),
    )
```

## LLM 摘要器

`make_llm_summarizer(agent)` 构造一个回调函数，注入给 `session.compact()`：

```python
def make_llm_summarizer(agent):
    async def _summarize(old_messages):
        # 1. 渲染消息为可读文本
        history_text = render_messages_for_summary(old_messages)

        # 2. 构建结构化摘要 prompt
        prompt = SESSION_SUMMARY_PROMPT.format(history_text=history_text)

        # 3. 调用 LLM 生成摘要
        resp = await agent.provider.chat(openai_messages, agent.model, tools=None)
        return resp.content

    return _summarize
```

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

## compact() 的实现

`BaseSession` 的子类 `SQLiteSessionStore` 实现 `compact()`：

```python
async def compact(self, strategy, summarizer):
    preserve_last_n = strategy.get("preserve_last_n", 20)

    # 1. 加载所有消息
    all_messages = await self.load()

    # 2. 分离：旧消息（需要压缩） + 新消息（保留）
    old_messages = all_messages[:-preserve_last_n]
    keep_messages = all_messages[-preserve_last_n:]

    # 3. 用 LLM 生成摘要
    summary_text = await summarizer(old_messages)

    # 4. 构造摘要消息
    summary_msg = SystemMessage(content=[TextBlock(text="[历史摘要]\n" + summary_text)])

    # 5. 替换：清空旧消息，写入摘要 + 保留的消息
    await self.clear()
    await self.insert_batch([summary_msg] + keep_messages)
```

**效果**：原来可能有 100 条消息，压缩后变成 1 条摘要 + 20 条最近消息。

## preserve_last_n 的选择

默认 `preserve_last_n=20`（由 `compact_preserve_last_n` 参数控制）。

**权衡**：
- 太少（如 5）：丢失太多近期上下文，LLM 需要重新理解
- 太多（如 50）：压缩效果差，历史仍然很长
- 20 是经验值：大约覆盖最近 10 轮对话
