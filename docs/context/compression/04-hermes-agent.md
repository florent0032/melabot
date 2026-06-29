# Hermes-Agent 上下文压缩策略

## 架构概览

Hermes-Agent 采用**三阶段压缩 + 会话分割**策略，是最复杂的压缩实现之一。

## 阈值计算

```python
# agent/context_compressor.py (lines 625-628)
threshold_tokens = max(
    int(context_length * threshold_percent),  # 默认 0.50
    MINIMUM_CONTEXT_LENGTH,                    # 64,000
)
# 示例：200K 上下文 → max(100K, 64K) = 100K

tail_token_budget = int(threshold_tokens * summary_target_ratio)  # 默认 0.20
# 示例：100K * 0.20 = 20K token 保护在尾部

max_summary_tokens = min(int(context_length * 0.05), 12_000)
# 摘要输出上限：5% 上下文窗口，绝对上限 12,000 token
```

## 压缩编排

```python
# agent/conversation_compression.py (lines 271-614)
async def compress_context(self, agent, messages):
    # 1. 获取压缩锁（原子，DB 支撑）
    if not try_acquire_compression_lock(session_id):
        return messages  # 其他路径正在压缩

    try:
        # 2. 通知记忆提供者
        agent._memory_manager.on_pre_compress(messages)

        # 3. 执行压缩
        compressed = agent.context_compressor.compress(messages)

        # 4. 会话分割
        end_session(old_id, "compression")
        new_id = create_session(parent=old_id)

        # 5. 通知引擎和记忆提供者
        on_session_start(boundary_reason="compression")
        on_session_switch(reason="compression")

    finally:
        release_lock(old_id)
```

## Stage 1：裁剪旧工具结果

```python
# agent/context_compressor.py (lines 754-920)
def _prune_old_tool_results(self, messages, protect_tail_count, protect_tail_tokens):
    """
    三遍裁剪，无 LLM 调用
    """
    # Pass 1: MD5 去重
    # 相同内容哈希 → 旧的替换为 "[Duplicate tool output]"

    # Pass 2: 摘要化旧工具结果
    # 字符串 > 200 → 1 行摘要
    #   例如："[terminal] ran 'npm test' -> exit 0, 47 lines output"
    #   例如："[read_file] read config.py from line 1 (1,200 chars)"
    # 图片 → "[screenshot removed to save context]"

    # Pass 3: 截断大工具调用参数
    # 参数 > 500 字符 → JSON 内字符串 > 200 被缩短
    # 保持 JSON 有效性，避免 provider 400 错误
```

### 摘要化函数

```python
# agent/context_compressor.py (lines 400-519)
def _summarize_tool_result(self, tool_name, content):
    """
    生成 1 行摘要：
    - "[terminal] ran 'npm test' -> exit 0, 47 lines output"
    - "[read_file] read config.py from line 1 (1,200 chars)"
    - "[web_search] searched 'python async' -> 5 results"
    """
```

## Stage 2：保护 Head + Tail

### Head 保护

```python
# agent/context_compressor.py (lines 1641-1659)
def _protect_head_size(self, messages):
    head_count = 0
    if messages[0].role == "system":
        head_count += 1  # 系统提示
    head_count += self.protect_first_n  # 默认 3 条非系统消息
    return head_count

# 在压缩输出中，head 消息原样保留
# 系统提示追加压缩通知：
# "[Note: Some earlier conversation turns have been compacted...]"
```

### Tail 保护

```python
# agent/context_compressor.py (lines 1745-1806)
def _find_tail_cut_by_tokens(self, messages, head_end, token_budget):
    # 默认预算：tail_token_budget（20K token）
    # 硬下限：至少 3 条消息
    # 软上限：token_budget * 1.5（避免在超大消息内切割）

    # 从尾部向后累积 token
    for i in range(len(messages)-1, head_end, -1):
        tokens = content_len // 4 + 10
        accumulated += tokens
        if accumulated > soft_ceiling and count >= min_tail:
            break

    # 边界对齐（不拆分 tool_call/result 组）
    boundary = _align_boundary_backward(boundary)

    # 确保最新用户消息在 tail 中
    _ensure_last_user_message_in_tail(boundary)
    return boundary
```

## Stage 3：LLM 结构化摘要

### 首次摘要

```python
# agent/context_compressor.py (lines 1217-1515)
def _generate_summary(self, content_to_summarize):
    prompt = f"""
    You are a summarization agent creating a context checkpoint.

    ## Active Task
    {last_user_input}  # 逐字保留

    ## Goal
    ## Constraints & Preferences
    ## Completed Actions  # 编号列表（工具、目标、结果）
    ## Active State       # 工作目录、分支、修改的文件
    ## In Progress
    ## Blocked
    ## Key Decisions
    ## Resolved Questions
    ## Pending User Asks
    ## Relevant Files
    ## Remaining Work     # 作为上下文，非指令
    ## Critical Context   # 具体值、错误消息、配置

    Target: ~{summary_budget} tokens
    """

    summary = call_llm(task="compression", prompt=prompt)
    self._previous_summary = summary
    return summary
```

### 迭代更新

```python
# 当 _previous_summary 存在时，使用增量更新格式：
prompt = f"""
PREVIOUS SUMMARY:
{self._previous_summary}

NEW TURNS TO INCORPORATE:
{content_to_summarize}

Update the summary using this exact structure.
PRESERVE all existing information that is still relevant.
ADD new completed actions to the numbered list (continue numbering).
Move items from "In Progress" to "Completed Actions" when done.
Move answered questions to "Resolved Questions".
Update "Active State" to reflect current state.
"""
```

### 从恢复的谱系中重建

```python
# agent/context_compressor.py (lines 1893-1911)
# 在 compress() 中，搜索保护的 head 区域是否有现有 handoff 摘要
# 如果找到，rehydrate _previous_summary 并缩小 turns_to_summarize
```

## 会话分割

```python
# agent/conversation_compression.py (lines 501-536)
# 压缩完成后：
# 1. end_session(old_id, "compression")
# 2. new_id = f"{timestamp}_{uuid6}"
# 3. create_session(new_id, parent=old_id)
# 4. title = get_next_title_in_lineage(new_id)  # 自动编号
# 5. 重置 flush cursor = 0
```

## 抗抖动

```python
# agent/context_compressor.py (lines 728-748)
def should_compress(self):
    # 跟踪 _ineffective_compression_count
    # 如果最近 2 次压缩每次都节省 < 10%，跳过
    # 避免无限压缩循环
```

## 压缩锁

```python
# agent/conversation_compression.py (lines 331-418)
# 原子 per-session 锁，DB 支撑
# holder = f"{pid}:{tid}:{agent_instance}:{nonce}"
# 如果锁子系统不可用（版本偏差），failsafe open
# 如果其他路径持有锁，跳过压缩
```

## Token 估算

```python
# agent/model_metadata.py (lines 1782-1822)
def estimate_messages_tokens_rough(messages):
    total_chars = sum(_estimate_message_chars(msg) for msg in messages)
    image_tokens = sum(_count_image_tokens(msg, 1500) for msg in messages)
    return ((total_chars + 3) // 4) + image_tokens

# 压缩器内部：
# content_len // _CHARS_PER_TOKEN + 10 per message
# 图片：_IMAGE_CHAR_EQUIVALENT = 1600 * 4 = 6400 chars
```

## 配置参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| threshold_percent | 0.50 | 触发压缩的上下文窗口比例 |
| protect_first_n | 3 | 保护前 N 条非系统消息 |
| protect_last_n | 20 | 保护后 N 条消息 |
| summary_target_ratio | 0.20 | 尾部 token 预算比例 |
| abort_on_summary_failure | True | 摘要失败时中止 |
| MINIMUM_CONTEXT_LENGTH | 64,000 | 最小上下文长度 |

## 关键文件

| 文件 | 行数 | 用途 |
|------|------|------|
| `agent/context_compressor.py` | 522-2078 | ContextCompressor 核心类 |
| `agent/context_compressor.py` | 754-920 | _prune_old_tool_results |
| `agent/context_compressor.py` | 1217-1515 | _generate_summary |
| `agent/context_compressor.py` | 1641-1806 | head/tail 保护 |
| `agent/conversation_compression.py` | 271-614 | compress_context 编排 |
| `agent/conversation_compression.py` | 501-536 | 会话分割 |
| `agent/context_engine.py` | 1-227 | ContextEngine 抽象基类 |
| `agent/model_metadata.py` | 1782-1822 | Token 估算 |
