# AstrBot 上下文压缩策略

## 架构概览

AstrBot 采用**两阶段压缩**：先按轮次硬截断，再基于 token 的智能压缩（可选 LLM 摘要）。

## ContextManager.process()

```python
# astrbot/core/agent/context/manager.py (lines 45-81)
async def process(self, messages, trusted_token_usage=0):
    # Phase 1: 按轮次截断
    if config.enforce_max_turns != -1:
        messages = truncator.truncate_by_turns(messages, keep_most_recent_turns, drop_turns)

    # Phase 2: token 压缩
    if config.max_context_tokens > 0:
        total_tokens = token_counter.count_tokens(messages, trusted_token_usage)
        if compressor.should_compress(messages, total_tokens, max_context_tokens):
            messages = await _run_compression(messages)

    return messages
```

### 压缩器选择（三级优先级）

```python
# manager.py (lines 31-43)
1. config.custom_compressor  → 最高优先级
2. config.llm_compress_provider → LLMSummaryCompressor
3. 否则 → TruncateByTurnsCompressor
```

## TruncateByTurnsCompressor

```python
# astrbot/core/agent/context/compressor.py (lines 60-101)
class TruncateByTurnsCompressor:
    compression_threshold = 0.82  # 使用率 > 82% 时触发

    def should_compress(self, messages, current_tokens, max_tokens):
        return current_tokens / max_tokens > 0.82

    def __call__(self, messages):
        return truncator.truncate_by_dropping_oldest_turns(messages, drop_turns=self.truncate_turns)
```

## LLMSummaryCompressor

```python
# astrbot/core/agent/context/compressor.py (lines 115-310)
class LLMSummaryCompressor:
    keep_recent_ratio = 0.15  # 保留 15% token 作为最近上下文（钳制到 [0.0, 0.3]）
    compression_threshold = 0.82

    TASK_CONTINUATION_INSTRUCTION = """
    如果任务正在进行中，请以最新结果和具体下一步结束摘要。
    """
```

### 摘要流程

```python
def __call__(self, messages):
    # 1. 分割为轮次
    rounds = split_into_rounds(messages)

    # 2. 按 token 比例分割 old/recent
    old_rounds, recent_rounds = _split_recent_rounds_by_token_ratio(rounds)

    # 3. 保护最新用户轮次
    if last_message_is_user and old_rounds:
        recent_rounds.insert(0, old_rounds.pop())

    # 4. 准备摘要上下文
    summary_contexts = flatten(old_rounds)
    summary_contexts.append(assistant("Acknowledged."))
    summary_contexts.append(user(f"<extra_instruction>{instruction_text}</extra_instruction>"))

    # 5. 调用 LLM
    summary = provider.text_chat(summary_contexts)

    # 6. 构建结果
    result = system_messages
    result.append(user(f"Our previous history conversation summary: {summary}"))
    result.append(assistant("Acknowledged the summary of our previous conversation history."))
    result.extend(flatten(recent_rounds))
    return result
```

### 摘要提示词

```python
# compressor.py (lines 148-156)
instruction_text = """
1. 覆盖所有核心主题和结论
2. 总结工具使用和洞察
3. 列出阅读的材料/文件（路径和范围）
4. 说明用户目标和当前进展
5. 使用用户的语言
"""
```

## ContextTruncator

```python
# astrbot/core/agent/context/truncator.py
class ContextTruncator:

    def fix_messages(self, messages):
        """确保 OpenAI 规范的 tool-call/tool-response 配对有效性"""
        # 跟踪 pending 链：(assistant_with_tool_calls, [tool_responses])
        # 只有 assistant + 至少一个 tool response 都存在时才写入
        # 孤立的 tool 消息被静默丢弃

    def truncate_by_turns(self, messages, keep_most_recent_turns, drop_turns=1):
        """保留最近 N 轮，丢弃最旧的"""
        # 计算 num_to_keep = keep_most_recent_turns - drop_turns + 1
        # 保留最后 num_to_keep * 2 条非系统消息
        # ensure_user_message + fix_messages

    def truncate_by_dropping_oldest_turns(self, messages, drop_turns=1):
        """丢弃最旧的 N 轮"""
        # 非系统消息[drop_turns * 2:]
        # ensure_user_message + fix_messages

    def truncate_by_halving(self, messages):
        """折半截断"""
        # 保留后半部分非系统消息
        # ensure_user_message + fix_messages

    def _ensure_user_message(self, system_msgs, truncated, original):
        """确保截断后系统消息后跟用户消息"""
        # 某些 API（如智谱）要求 system 后必须跟 user
```

## Token 估算

```python
# astrbot/core/agent/context/token_counter.py (lines 38-78)
class EstimateTokenCounter:
    IMAGE_TOKEN_ESTIMATE = 765
    AUDIO_TOKEN_ESTIMATE = 500

    def count_tokens(self, messages, trusted_token_usage=0):
        # 如果 trusted_token_usage > 0，直接返回（API 报告的实际值）
        if trusted_token_usage > 0:
            return trusted_token_usage

        # 否则启发式估算
        for msg in messages:
            # TextPart → _estimate_tokens(text)
            # ThinkPart → _estimate_tokens(think)
            # ImageURLPart → +765
            # AudioURLPart → +500
            # tool_calls → 序列化为 JSON 后估算

    def _estimate_tokens(self, text):
        chinese = count_range(text, '一', '鿿')
        other = len(text) - chinese
        return int(chinese * 0.6 + other * 0.3)
```

## 工具结果溢出处理

```python
# astrbot/core/agent/runners/tool_loop_agent_runner.py
TOOL_RESULT_MAX_ESTIMATED_TOKENS = 27,500
TOOL_RESULT_PREVIEW_MAX_ESTIMATED_TOKENS = 7,000

def _materialize_large_tool_result(self, result):
    # 如果估算 token > 27,500：
    #   将完整结果写入 tool_result_overflow_dir
    #   替换为预览 + 通知 LLM 使用 read 工具

def _truncate_tool_result_preview(self, content):
    # 二分搜索式折半，直到预览 < 7,000 token
```

## 安全网机制

```python
# manager.py (lines 112-119)
async def _run_compression(self, messages):
    compressed = await self.compressor(messages)
    # 双重检查：如果压缩后仍超限
    if self.token_counter.count_tokens(compressed) > max_context_tokens:
        compressed = self.truncator.truncate_by_halving(compressed)
    return compressed
```

## 配置参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| max_context_tokens | 0（禁用） | 最大上下文 token |
| enforce_max_turns | -1（禁用） | 最大轮次硬限制 |
| truncate_turns | 1 | 每次截断丢弃的轮数 |
| llm_compress_keep_recent_ratio | 0.15 | LLM 压缩保留最近比例 |
| compression_threshold | 0.82 | 触发压缩的使用率阈值 |

## 关键文件

| 文件 | 用途 |
|------|------|
| `astrbot/core/agent/context/manager.py` | 压缩编排 |
| `astrbot/core/agent/context/compressor.py` | TruncateByTurnsCompressor + LLMSummaryCompressor |
| `astrbot/core/agent/context/truncator.py` | 截断策略 + fix_messages |
| `astrbot/core/agent/context/token_counter.py` | Token 估算 |
| `astrbot/core/agent/context/config.py` | 配置 |
| `astrbot/core/agent/runners/tool_loop_agent_runner.py` | 工具结果溢出处理 |
