# 压缩器详解

FlAgent 提供两个语义保持压缩器，都在 `flagent/core/context/compressor.py` 中。

---

## 1. MessageCompressor — 工具结果压缩

### 为什么优先压缩工具结果？

在 Agent 场景中，**工具结果是 token 消耗的大头**：
- 一次 `read_file` 可能返回数千行代码
- 一次 `kb_search` 可能返回几十条搜索结果
- 一次 `execute_shell` 可能返回大量命令输出

这些结果在后续对话中往往不再需要完整内容，压缩收益最高。

### 三级决策模型

让 LLM 对每个工具结果做出决策：

| Case | 行为 | 说明 |
|---|---|---|
| **Case 1** | 完全保留 | 距离当前问题近、关键、未来还会用 |
| **Case 2** | 压缩保留 | 未来可能用到但太长/太杂，提取关键信息 |
| **Case 3** | 丢弃 | 当前不需要、未来极大概率不用 |

### Prompt 设计

```python
TOOL_RESULT_COMPRESSION_PROMPT = """你是一个「工具调用结果压缩器」。

# 压缩等级
- CASE 1 完全保留：距离当前问题近、关键、未来还会用。content 填 ""。
- CASE 2 压缩保留：未来可能用到但太长/太杂。提取关键信息、去噪去重。
- CASE 3 丢弃：当前不需要、未来极大概率不用。content 填 ""。

# 输出格式（严格 JSON）
{
  "<tool_call_id>": {"case": "<1|2|3>", "content": "<string>"}
}
"""
```

**关键**：prompt 强调"只能输出 JSON"，避免 LLM 返回解释性文本。

### 保护最近 N 条

```python
_PROTECT_RECENT_TOOL_RESULTS = 3

# 候选 = 除最近 3 条以外的所有工具结果
candidates = all_results[:-self.protect_recent]
```

**设计理由**：最近的工具结果最可能被后续对话引用，不应压缩。

### 执行流程

```python
async def compress(self, messages):
    # 1. 收集所有工具结果
    all_results = self._collect_tool_results(messages)
    if len(all_results) <= 3:
        return messages  # 没有可压的旧结果

    # 2. 分离候选和保护
    candidates = all_results[:-3]

    # 3. 构建 LLM 输入：当前对话快照 + 候选工具结果
    snapshot = _render_messages(messages)
    candidate_dump = json.dumps([{"tool_call_id": b.tool_call_id, "name": b.name, "content": b.content} for b in candidates])

    # 4. 调用 LLM 决策
    raw = await self._call_llm(TOOL_RESULT_COMPRESSION_PROMPT, f"当前对话\n{snapshot}\n\n待决策\n{candidate_dump}")
    decisions = json.loads(_extract_json(raw))

    # 5. 应用决策（in-place 修改候选 block 的 content）
    for tool_call_id, info in decisions.items():
        case = int(info.get("case", 1))
        if case == 2:
            block.content = info.get("content", "") or "[工具结果已省略以节省上下文]"
        elif case == 3:
            block.content = "[工具结果已省略以节省上下文]"

    return messages
```

**重要**：Case 3 丢弃时，**不删除 block**，而是将 content 置为占位文本。这样 tool_use/tool_result 的配对关系保持不变，OpenAI API 不会报错。

---

## 2. MiddleSummaryCompressor — 中间摘要

### 设计来源

参考 Hermes Agent 的 `TrajectoryCompressor`：**护头护尾，摘要中间**。

### 分段策略

```
消息列表：
[system] [user₁] [assistant₁] [tool₁] ... [userₙ] [assistantₙ] [toolₙ] [userₙ₊₁]
    │         │                                              │
    │         ├── 头（第 1 轮：任务定义）                      ├── 尾（最近 4 轮：当前焦点）
    │                                                            │
    └────────────────────── 中间部分 ─────────────────────────────┘
                              ↓
                         LLM 摘要压缩
```

```python
class MiddleSummaryCompressor:
    def __init__(self, agent, context, tail_keep_turns=4):
        self.tail_keep_turns = tail_keep_turns

    async def compress(self, messages):
        system_msgs, rest = self._split_system(messages)
        turns = self._to_turns(rest)

        # 头 1 轮 + 尾 4 轮，中间才有可压的
        if len(turns) <= 1 + self.tail_keep_turns:
            return messages

        head_turns = turns[:1]          # 第 1 轮（任务定义）
        tail_turns = turns[-4:]         # 最近 4 轮（当前焦点）
        middle_turns = turns[1:-4]      # 中间所有轮次

        # 用 LLM 压缩中间部分
        history_text = _render_messages([m for t in middle_turns for m in t])
        summary = await self._call_llm(MIDDLE_SUMMARY_PROMPT.format(history_text=history_text), "请输出摘要。")

        # 组装：system + 头 + 摘要 + 尾
        summary_msg = SystemMessage(content=[TextBlock(text="[中间历史摘要]\n" + summary)])
        return system_msgs + head_msgs + [summary_msg] + tail_msgs
```

### 摘要 Prompt

```python
MIDDLE_SUMMARY_PROMPT = """你是一个「对话历史摘要器」。

要求：
1. 只输出摘要本身，不要解释。
2. 保留关键事实、已做的决定、产生的中间结果、未完成的任务。
3. 不要编造历史中不存在的信息。

按以下结构输出：
【任务进展】已经做了什么、得到什么结果。
【关键信息】重要事实、约束、结论。
【待办】尚未完成、阻塞点。

待摘要的中间对话：
---
{history_text}
---
"""
```

**结构化输出**：要求 LLM 按【任务进展】【关键信息】【待办】三个维度输出，确保摘要稳定、可续接。

### 为什么用 SystemMessage 包裹摘要？

```python
summary_msg = SystemMessage(content=[TextBlock(text="[中间历史摘要]\n" + summary)])
```

摘要以 SystemMessage 的形式插入，这样 LLM 会把它当作背景知识而非用户对话，避免混淆对话角色。

---

## 两个压缩器的协作顺序

```python
# ContextManager.process() 中
work = await self._safe_step("工具结果压缩", self.message_compressor.compress, work)
# 如果还超：
work = await self._safe_step("中间摘要", self.middle_summary.compress, work)
```

**先压缩工具结果，再做中间摘要**。原因：
1. 工具结果压缩是**精确操作**（只改特定 block），不改变消息结构
2. 中间摘要是**粗粒度操作**（整段替换），改变消息数量
3. 先做精确操作可以减少中间摘要需要处理的消息量
