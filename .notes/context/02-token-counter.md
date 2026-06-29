# Token 估算器

## 设计理念

FlAgent 没有使用 tiktoken 等外部 tokenizer，而是实现了一个**轻量级的差异化估算器**，核心思想：中文字符和英文字符的 token 密度不同。

**文件**：`flagent/core/context/token_counter.py`

## 核心算法

```python
def _estimate_tokens(self, text: str) -> int:
    chinese_chars = sum(1 for c in text if "一" <= c <= "鿿")
    other_chars = len(text) - chinese_chars
    return int(chinese_chars * 1.0 + other_chars * 0.5)
```

**逻辑**：
- 中文字符：1 字符 ≈ 1 token（中文 token 密度高，几乎每个字都是一个 token）
- 英文/数字/标点：2 字符 ≈ 1 token（英文单词通常被拆分为 subword）

**安全系数**：最终结果 × 1.1，防止低估导致爆窗口。

```python
def get_total_tokens(self, messages, trusted_token_usage=None):
    # 如果有 LLM 返回的真实 token 用量且最后一条不是 tool，直接用
    if trusted_token_usage is not None and messages[-1].role != 'tool':
        return trusted_token_usage

    # 手动逐条计算
    total = sum(self._count_msg_tokens(msg) for msg in messages)
    return int(total * 1.1)  # 安全系数
```

## 单条消息的 token 计算

```python
def _count_msg_tokens(self, msg):
    msg_total = 0
    for block in msg.content:
        if isinstance(block, TextBlock):
            msg_total += self._estimate_tokens(block.text)
        elif isinstance(block, ToolUseBlock):
            # 工具调用：JSON 序列化后估算，× 1.2 膨胀系数
            tc_str = json.dumps({"id": block.id, "name": block.name, "input": block.input})
            msg_total += self._estimate_tokens(tc_str) * 1.2
        elif isinstance(block, ToolResultBlock):
            # 工具结果：同上
            tr_str = json.dumps(block.content)
            msg_total += self._estimate_tokens(tr_str) * 1.2
    # role 标签开销
    msg_total += 4
    return msg_total
```

**关键细节**：
- ToolUseBlock 和 ToolResultBlock 有 **1.2 倍膨胀系数**，因为 LLM 处理 JSON key/value 结构的开销比纯文本大
- 每条消息固定 +4 token 的 role 标签开销

## trusted_token_usage 机制

LLM API 返回的 `usage.total_tokens` 是最准确的 token 计数。`TokenCounter` 优先使用这个值：

```python
if trusted_token_usage is not None and messages:
    if messages[-1].role != 'tool':
        return trusted_token_usage
```

**例外**：如果最后一条是 tool 消息，说明上下文刚发生了工具调用返回，此时 trusted 值是上一步的，不包含新的 tool 结果，所以退回手动计算。

## 在系统中的使用位置

1. **ContextManager.estimate_tokens()**：每轮 LLM 调用前估算当前 conversation 的总 token
2. **Runner._maybe_compact_session()**：run 结束后估算持久化历史的 token，决定是否触发会话压缩
3. **SessionNoteTaker**：用同样的算法估算 token 增长，决定是否触发笔记提取
