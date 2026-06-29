# FlAgent 上下文压缩策略

## 架构概览

FlAgent 采用**两层压缩架构**：
1. **运行时压缩**：每次 LLM 调用前的四步渐进降级管线
2. **会话级压缩**：Agent 运行结束后的持久化压缩

## 运行时压缩：四步渐进降级管线

### 入口：ContextManager.process()

```python
# flagent/core/context/manager.py (lines 66-106)
async def process(self, messages, usage):
    threshold = self.run_context.context_threshold  # 默认 50,000
    soft = threshold * 0.8                          # 40,000 触发门

    est = self.estimate_tokens(messages)
    if est < soft:
        return messages  # 未达阈值，跳过

    # Step 1: 工具结果压缩
    work = await self._safe_step("tool_compress", self.message_compressor.compress, messages)
    if self.estimate_tokens(work) < threshold:
        return work

    # Step 2: 中间摘要
    work = await self._safe_step("middle_summary", self.middle_summary.compress, work)
    if self.estimate_tokens(work) < threshold:
        return work

    # Step 3: 按轮次截断
    work = self.truncator.truncate_by_turns(work, keep_turns=6)
    if self.estimate_tokens(work) < threshold:
        return work

    # Step 4: 消息折半
    work = self.truncator.truncate_by_messages(work, max_messages=max(2, len(work)//2))
    return work
```

### Step 1：工具结果压缩（MessageCompressor）

```python
# flagent/core/context/compressor.py (lines 151-224)
class MessageCompressor:
    _PROTECT_RECENT_TOOL_RESULTS = 3  # 保护最近 3 个
    _DROPPED_PLACEHOLDER = "[工具结果已省略以节省上下文]"
```

**LLM 提示词**（lines 47-67）：
```
你是一个工具调用结果压缩器。对每个工具结果，判断：
- CASE 1 (keep): 与当前问题接近，关键的，会被再次使用
- CASE 2 (compress): 可能需要但太长/太噪（网页、API、文件、搜索结果）
- CASE 3 (drop): 现在不需要，极不可能以后需要，或纯噪声

输出格式：{"<tool_call_id>": {"case": "<1|2|3>", "content": "<压缩文本>"}}
```

**执行流程**：
1. 收集所有工具结果（`_collect_tool_results`）
2. 如果总数 <= 3，直接返回（保护最近 3 个）
3. 候选 = 除最近 3 个外的所有结果
4. 将完整对话渲染为文本快照
5. 将候选序列化为 JSON
6. 调用 LLM 获取压缩决策
7. 就地修改候选块：
   - case 1：保持原样
   - case 2：替换为 LLM 压缩内容
   - case 3：替换为占位符文本

**关键安全属性**：CASE 3 不删除 ToolResultBlock，只替换内容。这保持了 tool_use/tool_result 配对结构。

### Step 2：中间摘要（MiddleSummaryCompressor）

```python
# flagent/core/context/compressor.py (lines 227-309)
class MiddleSummaryCompressor:
    def __init__(self, agent, context, tail_keep_turns=4):
        ...
```

**LLM 提示词**（lines 70-87）：
```
请将以下对话历史的中间部分总结为结构化摘要：
[任务进展] — 做了什么，获得了什么结果
[关键信息] — 重要事实、约束、结论
[待办] — 未完成项、阻塞项
```

**执行流程**：
1. 分离系统消息
2. 将剩余消息转换为轮次（每轮以 assistant 消息结束）
3. 如果总轮次 <= 5（1 head + 4 tail），直接返回
4. 分割：head_turns = turns[:1]，tail_turns = turns[-4:]，middle_turns = turns[1:-4]
5. 渲染中间消息为文本
6. 调用 LLM 生成摘要
7. 创建 SystemMessage：`"[中间历史摘要]\n" + summary`
8. 重组：system + head + [summary] + tail
9. 运行 fix_tool_pairs

### Step 3：按轮次截断（ContextTruncator.truncate_by_turns）

```python
# flagent/core/context/truncator.py (lines 86-122)
def truncate_by_turns(self, messages, keep_turns=4):
    # 1. 分离系统消息
    # 2. 将剩余消息分组为轮次
    # 3. 只保留最后 keep_turns 个轮次
    # 4. 展平回消息列表
    # 5. ensure_user_after_system（确保系统消息后跟用户消息）
    # 6. fix_tool_pairs
```

### Step 4：消息折半（ContextTruncator.truncate_by_messages）

```python
# flagent/core/context/truncator.py (lines 127-141)
def truncate_by_messages(self, messages, max_messages=20):
    # 1. 如果 len <= max_messages，直接返回
    # 2. 分离系统消息
    # 3. 取最后 max_messages 条非系统消息
    # 4. ensure_user_after_system
    # 5. fix_tool_pairs
```

## 工具对修复：fix_tool_pairs

```python
# flagent/core/context/truncator.py (lines 34-63)
def fix_tool_pairs(self, messages):
    """
    单遍状态机，确保 tool_use/tool_result 配对：
    - 有 tool_use 但无 tool_result → 丢弃
    - 有 tool_result 但无 tool_use（孤儿）→ 丢弃
    - 配对的 call+results → 始终保留
    """
    fixed = []
    pending_call = None
    pending_results = []

    for msg in messages:
        if is_tool_result(msg):
            if pending_call:
                pending_results.append(msg)
            # else: 丢弃孤儿
            continue

        if is_tool_call(msg):
            flush(pending_call, pending_results)  # 仅两者都非空时写入
            pending_call = msg
            continue

        # 普通消息
        flush(pending_call, pending_results)
        fixed.append(msg)

    flush(pending_call, pending_results)  # 最终 flush
    return fixed
```

## Token 估算

```python
# flagent/core/context/token_counter.py (lines 78-90)
def _estimate_tokens(self, text):
    chinese_chars = count_chinese(text)  # 一-鿿
    other_chars = len(text) - chinese_chars
    return int(chinese_chars * 1.0 + other_chars * 0.5)
    # 中文：1 token/字
    # 其他：0.5 token/字（2 字符 = 1 token）

# 安全乘数
total = int(total * 1.1)  # 10% 安全边际
# 工具调用/结果：额外 1.2x 乘数
```

## 会话级压缩

```python
# flagent/core/memory/session_db.py (lines 641-724)
def compact(self, strategy="summarize", preserve_last_n=20, summarizer=None):
    if strategy == "summarize":
        # 1. 加载所有 active 消息
        # 2. 分割：old_messages = active[:-preserve_last_n]
        # 3. 调用 summarizer(old_messages) 生成摘要
        # 4. 插入为 item_type="summary" 的 SystemMessage
        # 5. 软删除旧消息（active=0）

    elif strategy in ("rolling_window", "truncate"):
        # 硬删除除最近 preserve_last_n 条外的所有消息
```

### 摘要提示词

```python
# flagent/core/memory/summarizer.py (lines 13-33)
SESSION_SUMMARY_PROMPT = """
请将以下对话历史总结为结构化摘要：
[任务概述] — 用户在做什么，目标是什么
[当前状态] — 完成了哪些步骤，获得了什么
[关键发现] — 重要事实、约束、结论
[待办/下一步] — 未完成项、阻塞项
[需保留的上下文] — 用户偏好、专有名词、承诺

要求：
1. 只输出摘要，不要解释
2. 保留关键事实、决策、中间结果
3. 不要编造不在历史中的信息
"""
```

## 配置参数

| 参数 | 默认值 | 位置 | 说明 |
|------|--------|------|------|
| context_threshold | 50,000 | RunContextWrapper | 硬 token 阈值 |
| SOFT_RATIO | 0.8 | ContextManager | 触发门 = threshold * 0.8 |
| FALLBACK_KEEP_TURNS | 6 | ContextManager | 截断回退保留轮次 |
| tail_keep_turns | 4 | MiddleSummaryCompressor | 中间摘要保留尾部轮数 |
| _PROTECT_RECENT_TOOL_RESULTS | 3 | MessageCompressor | 保护最近工具结果数 |
| auto_compact | True | AgentRunner | 是否自动会话压缩 |
| compact_preserve_last_n | 20 | AgentRunner | 会话压缩保留消息数 |

## 关键文件

| 文件 | 行数 | 用途 |
|------|------|------|
| `flagent/core/context/manager.py` | 119 | 渐进降级管线编排 |
| `flagent/core/context/compressor.py` | 310 | 工具结果压缩 + 中间摘要 |
| `flagent/core/context/truncator.py` | 141 | 截断策略 + fix_tool_pairs |
| `flagent/core/context/token_counter.py` | 94 | Token 估算 |
| `flagent/core/memory/summarizer.py` | 91 | 会话级摘要提示词 |
| `flagent/core/memory/session_db.py` | 830 | SQLiteSessionStore compact() |
| `flagent/core/agent/runner.py` | 382 | 运行时调用 + 会话压缩调用 |
