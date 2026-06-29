# 增量持久化策略

## 核心思想

FlAgent 采用**增量写入**策略：每产生一批新消息就立刻落库，而不是等 run 结束后一次性写入。

**文件**：`flagent/core/agent/runner.py`

## 为什么增量写入？

| 策略 | 优点 | 缺点 |
|---|---|---|
| 批量写入 | 简单，一次事务 | 崩溃丢失全部消息 |
| **增量写入** | **崩溃只丢当前步** | 实现稍复杂 |

Agent 的一次 run 可能包含多轮工具调用（10+ 轮），每轮都可能产生 assistant + tool 消息。如果 run 中途崩溃，增量写入确保已经落库的消息不会丢失。

## Runner 中的持久化时机

```python
async def run(self, prompt, agent, context, session, ...):
    # 时机 1：用户消息先落库（崩溃也不丢这一条）
    await self.persist_messages(session, [userMessage])

    while tries < agent.config.maxTurns:
        currentStepResponse = await run_single_step(...)

        # 时机 2：每步新产生的 assistant/tool 消息立刻落库
        if session is not None and currentStepResponse.messages:
            await emit(on_event, RunEvent("persisting", {"count": len(currentStepResponse.messages)}))
        await self.persist_messages(session, currentStepResponse.messages)

        if currentStepResponse.event != "normal":
            break

    # 时机 3：run 结束后更新会话元数据（token 用量）
    await session_manager.touch_usage(session_id, input_tokens, output_tokens, total_tokens)
```

### 三个持久化时机

| 时机 | 写入内容 | 目的 |
|---|---|---|
| run 开始 | 用户消息 | 崩溃也不丢用户输入 |
| 每步结束 | assistant + tool 消息 | 增量保存对话进展 |
| run 结束 | token 用量 | 更新会话元数据 |

## persist_messages()

```python
async def persist_messages(self, session, messages):
    if session is None or not messages:
        return
    await session.insert_batch(messages)
```

调用 `SQLiteSessionStore.insert_batch()`，内部使用 `executemany` 批量插入：

```python
async def insert_batch(self, items):
    processed_items = [await self.on_before_add(item) for item in items]

    rows = []
    for item in processed_items:
        rows.append((
            self.session_id,
            self._extract_role(item),
            self._extract_item_type(item),
            *self._extract_tool_fields(item),
            self._serialize(item),
        ))

    conn.executemany(
        "INSERT INTO messages (session_id, role, item_type, tool_call_id, tool_name, data) VALUES (?, ?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()
```

## SQLite 的 WAL 模式

```python
conn.execute("PRAGMA journal_mode=WAL")
conn.execute("PRAGMA synchronous=NORMAL")
```

- **WAL（Write-Ahead Logging）**：写入不阻塞读取，适合增量写入场景
- **synchronous=NORMAL**：性能和安全的平衡点

## 会话笔记的持久化

SessionNoteTaker 的笔记保存为 Markdown 文件：

```python
def _save_note(self):
    self._note_dir.mkdir(parents=True, exist_ok=True)
    self._note_path.write_text(self._current_note, encoding="utf-8")
```

路径：`.data/session_notes/{session_id}.md`

## 会话压缩后的持久化

```python
async def compact(self, strategy, summarizer):
    if mode == "summarize":
        # 1. 生成摘要
        summary_text = await summarizer(old_messages)
        # 2. 追加摘要（写入 messages 表，item_type="summary"）
        await self.append_summary(summary_text)
        # 3. 旧消息软删（active=0，不删除数据）
        await self.deactivate_before(keep_last_n=preserve_last_n + 1)
```

**关键**：压缩不删除数据，只是把旧消息的 `active` 标记为 0。`load()` 默认只返回 `active=1` 的消息，但 `load(include_inactive=True)` 可以查看完整历史。

## 数据恢复

如果 run 中途崩溃：

1. **用户消息**：已在时机 1 持久化
2. **已产生的 assistant/tool 消息**：已在时机 2 持久化
3. **当前步未完成的消息**：丢失（但这是不可避免的）

下次 run 时，`session.load()` 会加载所有已持久化的消息，Agent 从上次中断的地方继续。

## 与流式输出的配合

增量写入也支持流式场景：

```python
# runner_stream.py
async def stream_agent_run(...):
    # AgentRunner.run() 在后台 asyncio.Task 中运行
    task = asyncio.create_task(runner.run(..., on_event=on_event))

    # 主协程从 Queue 中读取事件，推送给前端
    while True:
        event = await queue.get()
        yield StreamEvent(...)  # SSE
```

增量持久化确保即使流式连接断开，已经产生的消息仍然保存在数据库中。
