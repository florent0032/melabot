# ContextManager — 渐进式降级管线

## 设计哲学

**"能不压就不压"**：只有当 token 超过阈值的 80% 时才开始压缩，且每一步压缩后检查是否已达标，达标就立即停止。

**文件**：`flagent/core/context/manager.py`

## 降级管线

```
conversation 进入
    │
    ▼
估算 token < 0.8 × threshold ?
    ├── 是 → 原样返回（不压）
    └── 否 ↓
Step 1: 工具结果压缩（MessageCompressor）
    │
    ▼
估算 token < threshold ?
    ├── 是 → 返回
    └── 否 ↓
Step 2: 中间摘要（MiddleSummaryCompressor）
    │
    ▼
估算 token < threshold ?
    ├── 是 → 返回
    └── 否 ↓
Step 3: 按轮截断（ContextTruncator）
    │
    ▼
还超？→ 对半砍消息数
```

## 主入口 process()

```python
async def process(self, messages, usage=TokenUsage()):
    threshold = self.run_context.context_threshold  # 默认 50000
    soft = threshold * 0.8  # 软阈值

    est = self.estimate_tokens(messages)
    if est < soft:
        return messages  # 不压

    work = messages

    # Step 1: 工具结果压缩
    work = await self._safe_step("工具结果压缩", self.message_compressor.compress, work)
    if self.estimate_tokens(work) < threshold:
        return work

    # Step 2: 中间摘要
    work = await self._safe_step("中间摘要", self.middle_summary.compress, work)
    if self.estimate_tokens(work) < threshold:
        return work

    # Step 3: 截断兜底
    work = self.truncator.truncate_by_turns(work, keep_turns=6)
    if self.estimate_tokens(work) >= threshold:
        half = max(2, len(work) // 2)
        work = self.truncator.truncate_by_messages(work, max_messages=half)

    return work
```

## 安全执行 _safe_step()

```python
async def _safe_step(self, name, fn, messages):
    try:
        result = await fn(messages)
        result = self.truncator.fix_tool_pairs(result)  # 保证 tool 链完整
        return result
    except Exception as e:
        logger.warning("[{}] 压缩出错，跳过：{}", name, e)
        return messages  # 出错则原样返回
```

**关键原则**：压缩永远不能拖垮主流程。任何压缩步骤失败都静默跳过，返回原始消息。

## 每步之后的 tool 链修复

`fix_tool_pairs()` 保证压缩后的消息列表中 tool_use/tool_result 配对不被破坏：

```python
def fix_tool_pairs(self, messages):
    fixed = []
    pending_call = None
    pending_results = []

    def flush():
        if pending_call and pending_results:
            fixed.append(pending_call)
            fixed.extend(pending_results)
        # 孤立的 call 或 result 被丢弃

    for msg in messages:
        if is_tool_result(msg):
            if pending_call:
                pending_results.append(msg)
            continue
        if is_tool_call(msg):
            flush()
            pending_call = msg
            continue
        flush()
        fixed.append(msg)

    flush()
    return fixed
```

**场景**：如果压缩步骤删除了一个 tool_result 但保留了对应的 tool_use，OpenAI API 会报错。`fix_tool_pairs` 会把孤立的 tool_use 也移除。

## 阈值配置

在 `RunContextWrapper` 中：

```python
@dataclass
class RunContextWrapper:
    context_threshold: int = 50000  # 默认 50K token
```

可以通过 `ChatRequest.contextLength` 从前端传入自定义值。

## 压缩用量追踪

```python
def get_usage(self):
    return merge_usages([
        self.usage_accumulated,
        self.message_compressor.get_usage(),
        self.middle_summary.get_usage(),
    ])
```

压缩过程中调用 LLM 产生的额外 token 用量会被追踪，最终合并到 run 的总用量中。
