# ContextTruncator — 截断与 tool 链修复

## 定位

当压缩器都无法将 token 降到阈值以下时，`ContextTruncator` 作为最后的兜底手段，通过截断消息来强制控制大小。

**文件**：`flagent/core/context/truncator.py`

## 核心功能

### 1. fix_tool_pairs() — tool 链修复

**这是整个上下文管理系统中最关键的辅助函数**。

OpenAI API 要求 tool_use 和 tool_result 严格配对。如果压缩/截断破坏了这个配对，API 会报错。

```python
def fix_tool_pairs(self, messages):
    fixed = []
    pending_call = None
    pending_results = []

    def flush():
        """只有完整的 call+result 对才保留"""
        nonlocal pending_call, pending_results
        if pending_call and pending_results:
            fixed.append(pending_call)
            fixed.extend(pending_results)
        # 孤立的 call 或 result 被丢弃
        pending_call = None
        pending_results = []

    for msg in messages:
        if is_tool_result(msg):
            if pending_call:
                pending_results.append(msg)
            continue  # 没有对应 call 的 result 被丢弃

        if is_tool_call(msg):
            flush()  # 先处理之前的 call
            pending_call = msg
            continue

        # 普通消息
        flush()
        fixed.append(msg)

    flush()  # 处理最后的 call
    return fixed
```

**场景示例**：

```
原始消息：
[assistant: tool_use(read_file, id=1)]
[tool: tool_result(id=1, content="很长的文件内容")]
[assistant: tool_use(grep_file, id=2)]      ← 压缩器删了对应的 result
[assistant: "最终回复"]

fix_tool_pairs 后：
[assistant: "最终回复"]                       ← 孤立的 tool_use(2) 被移除
```

### 2. truncate_by_turns() — 按轮截断

```python
def truncate_by_turns(self, messages, keep_turns=4):
    # 1. 分离 system 消息
    system_msgs, rest = self._split_system(messages)

    # 2. 将 rest 按 assistant 消息切分为"轮"
    turns = []
    current_turn = []
    for msg in rest:
        current_turn.append(msg)
        if msg.role == "assistant":
            turns.append(current_turn)
            current_turn = []
    if current_turn:
        turns.append(current_turn)

    # 3. 只保留最近 N 轮
    turns = turns[-keep_turns:]
    truncated = [m for turn in turns for m in turn]

    # 4. 确保 system 后面是 user
    result = self.ensure_user_after_system(system_msgs, truncated, messages)

    # 5. 修复 tool 链
    return self.fix_tool_pairs(result)
```

**"轮"的定义**：以 assistant 消息为界。一轮 = [user] + [assistant] + [tool...]。

### 3. truncate_by_messages() — 按条数截断

```python
def truncate_by_messages(self, messages, max_messages=20):
    if len(messages) <= max_messages:
        return messages

    system_msgs, rest = self._split_system(messages)
    truncated = rest[-max_messages:]  # 保留最后 N 条

    result = self.ensure_user_after_system(system_msgs, truncated, messages)
    return self.fix_tool_pairs(result)
```

比按轮截断更粗暴，但在极端情况下更有效。

### 4. ensure_user_after_system() — 确保 user 开头

```python
def ensure_user_after_system(self, system_msgs, truncated, original):
    if truncated and truncated[0].role == "user":
        return system_msgs + truncated

    # 截断后第一条不是 user，从原始消息中找第一个 user 插入
    first_user = next((m for m in original if m.role == "user"), None)
    if not first_user:
        return system_msgs + truncated

    return system_msgs + [first_user] + truncated
```

**原因**：OpenAI API 要求 system 之后必须是 user 消息。截断可能导致 system 后面直接跟 assistant。

---

## 在 ContextManager 中的使用

```python
# Step 3: 截断兜底
work = self.truncator.truncate_by_turns(work, keep_turns=6)
if self.estimate_tokens(work) >= threshold:
    # 还超 → 对半砍
    half = max(2, len(work) // 2)
    work = self.truncator.truncate_by_messages(work, max_messages=half)
```

**两级截断**：
1. 先按轮截断（保留最近 6 轮，语义更完整）
2. 如果还超，按条数对半砍（更暴力但有效）

## 与压缩器的区别

| | 压缩器 | 截断器 |
|---|---|---|
| **方式** | 用 LLM 保留语义 | 直接删除消息 |
| **开销** | 需要额外 LLM 调用 | 零开销 |
| **质量** | 高（保留关键信息） | 低（可能丢重要信息） |
| **位置** | Step 1-2 | Step 3（兜底） |
| **tool 链** | 压缩后调用 fix | 截断后调用 fix |
