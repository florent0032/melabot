# 长期记忆在上下文中的注入

## 定位

长期记忆不属于上下文压缩系统，但它直接影响上下文大小——每条注入的记忆都消耗 token。

**文件**：`flagent/core/memory/retriever.py`

## 注入流程

```python
# agent.py
async def get_system_prompt(self):
    base = self.base_system_prompt
    memory_block = await self._load_memory_block()  # 加载长期记忆
    skills_block = self._load_skills_block()         # 加载技能元数据
    parts = [base]
    if memory_block:
        parts.append(memory_block)
    if skills_block:
        parts.append(skills_block)
    return "\n\n".join(parts)
```

记忆被注入到 system prompt 中，格式为 `<long-term-memory>` XML 块。

## 格式化

```python
def format_memories(memories):
    lines = []
    tokens_used = 0.0

    for m in memories:
        mtype = m.get("type", "fact")        # fact/preference/profile/episodic
        content = m.get("content", "").strip()
        importance = m.get("importance", 3)   # 1-5

        # 截断过长内容
        if len(content) > 200:
            content = content[:200] + "…"

        line = f"- [{mtype}] {content} (importance: {importance})"

        # token 预算控制
        if tokens_used + _estimate_tokens(line) > 500:
            break

        lines.append(line)

    return "\n".join(lines)
```

**输出示例**：
```
- [fact] 用户的母语是中文 (importance: 5)
- [preference] 偏好简洁的代码风格 (importance: 3)
- [profile] 后端开发者，主要用 Python (importance: 4)
```

## 注入后的效果

```xml
<long-term-memory>
以下是关于用户的长期记忆，请在回答时参考：
- [fact] 用户的母语是中文 (importance: 5)
- [preference] 偏好简洁的代码风格 (importance: 3)
- [profile] 后端开发者，主要用 Python (importance: 4)
</long-term-memory>
```

LLM 在回答时会参考这些记忆，实现个性化回复。

## Token 预算控制

```python
_MAX_MEMORY_TOKENS = 500      # 记忆总 token 上限
_MAX_CONTENT_LEN = 200        # 单条记忆内容截断长度
_MAX_SELECTED = 5             # LLM 选择的最大记忆条数
```

**即使用户存储了 100 条记忆，注入时最多消耗 500 token**。这是硬性上限，防止记忆撑爆上下文。

## Phase 3: LLM 相关性选择

当记忆超过 5 条时，用 LLM 选择最相关的：

```python
async def select_relevant_memories(memories, current_query, llm_call, model, max_selected=5):
    if len(memories) <= max_selected:
        return memories  # 少于 5 条，全部返回

    # 构建记忆清单
    manifest = "\n".join(f"{m['id']} | {m['type']} | {m['content'][:100]}" for m in memories)

    # 让 LLM 选择
    prompt = f"当前用户消息：{current_query}\n\n可选记忆：\n{manifest}\n\n选出最相关的{max_selected}条，输出 JSON 数组。"
    response = await llm_call([{"role": "user", "content": prompt}], model)
    selected_ids = json.loads(response)["selected"]

    return [m for m in memories if m["id"] in selected_ids]
```

**回退策略**：LLM 调用失败时，按 `importance` 排序取前 N 条。

## 与上下文管理的交互

长期记忆在上下文管理中的位置：

```
[system prompt]          ← 基础指令
<long-term-memory>       ← 长期记忆（最多 500 token）
[skills metadata]        ← 技能元数据
[中间历史摘要]            ← 压缩后的中间历史
[最近 N 轮对话]          ← 未压缩的近期对话
[user message]           ← 当前用户消息
```

记忆始终在 system prompt 中，不会被轮内压缩器处理（压缩器只作用于 user/assistant/tool 消息）。

但如果会话压缩（Session Compaction）触发，system prompt 会被重建，记忆会重新查询和注入。
