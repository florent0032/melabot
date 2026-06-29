# FlAgent Memory 策略

本文档详细描述 FlAgent 的 Agent 记忆机制，包括长期记忆和 Session Note 两部分。

> **注意：** 上下文压缩（运行时压缩 + Session 压缩）的文档在 `docs/context/本项目的上下文管理策略.md`。

## 目录

- [整体架构](#整体架构)
- [长期记忆（用户级记忆 CRUD + 自动注入）](#长期记忆用户级记忆-crud--自动注入)
- [Session Note（会话笔记）](#session-note会话笔记)
- [Token 计算方式](#token-计算方式)
- [各阈值汇总](#各阈值汇总)
- [已知问题](#已知问题)
- [待完成事项](#待完成事项)
- [关键文件索引](#关键文件索引)

---

## 整体架构

FlAgent 的 Agent 记忆分为两个模块：

```
┌─────────────────────────────────────────────────────┐
│                    用户消息输入                        │
└──────────────────────┬──────────────────────────────┘
                       ▼
┌─────────────────────────────────────────────────────┐
│  长期记忆（用户级，跨会话持久）                          │
│  文件：flagent/core/memory/retriever.py              │
│        flagent/core/tools/memory_tool.py            │
│                                                      │
│  流程：                                               │
│    1. 用户消息到达 → 查询该用户的所有记忆                │
│    2. 记忆 ≤ 5 条 → 全量注入 system prompt             │
│    3. 记忆 > 5 条 → LLM 相关性选择 → 最多 5 条注入     │
│    4. Agent 可通过 memory_tool 主动读写记忆             │
└──────────────────────────┬──────────────────────────┘
                           ▼
┌─────────────────────────────────────────────────────┐
│  Session Note（会话级，后台自动提取）                    │
│  文件：flagent/core/memory/session_note.py           │
│                                                      │
│  流程：                                               │
│    1. 每步 LLM 执行后，累加 token 和工具调用计数        │
│    2. 达到阈值 → 后台调用 LLM 提取结构化笔记            │
│    3. 笔记写入 .data/session_notes/{session_id}.md    │
│                                                      │
│  ⚠️ 当前状态：只写不读，笔记未被任何代码消费             │
└─────────────────────────────────────────────────────┘
```

### 集成入口：runner.py

两个模块的集成点在 `flagent/core/agent/runner.py` 的 `AgentRunner.run()` 方法中：

```python
# runner.py - AgentRunner.run() 简化流程

async def run(self, prompt, agent, context, ...):
    # ========== 长期记忆注入 ==========
    # 在 agent.get_system_prompt() 中自动完成
    # system prompt = 基础 prompt + <long-term-memory> 块
    system_prompt = await agent.get_system_prompt()

    # ========== Session Note 初始化 ==========
    session_note_taker = None
    if resolved_session_id and agent._selector_llm:
        session_note_taker = SessionNoteTaker(
            session_id=resolved_session_id,
            llm_call=agent._selector_llm,
        )

    # 初始 feed：将历史消息计入 token 统计
    if session_note_taker:
        session_note_taker.on_messages(history_messages + [userMessage])

    # ========== 主循环 ==========
    while tries < agent.config.maxTurns:
        currentStepResponse = await run_single_step(...)

        # Session Note：每步后更新计数并尝试触发提取
        if session_note_taker:
            session_note_taker.add_usage(currentStepResponse.usage.total_tokens)
            session_note_taker.add_tool_calls(currentStepResponse.tool_use_count)
            await session_note_taker.try_extract(conversation)
```

---

## 长期记忆（用户级记忆 CRUD + 自动注入）

**核心文件：** `flagent/core/memory/retriever.py`、`flagent/core/tools/memory_tool.py`

### 设计思路

长期记忆是用户级别的，跨会话持久化存储。每个用户有自己的记忆集合，包含事实、偏好和行为规则。每次对话开始时，相关记忆会自动注入到 system prompt 中，让 Agent 了解用户背景。

### 记忆类型

| 类型 | 说明 | 示例 |
|------|------|------|
| `fact` | 用户相关事实 | "生日是10月8号"、"在北京"、"养了一只猫" |
| `preference` | 用户偏好 | "偏好中文回复"、"喜欢简洁代码" |
| `rule` | 行为规则 | "每次回答前猫叫"、"用 Python 和 FastAPI" |

### 存储结构

记忆存储在 SQLite `memories` 表中，每条记录包含：

```python
# 每条记忆的字段
{
    "id": "uuid",              # 唯一标识
    "user_key": "user123",     # 所属用户
    "type": "fact",            # 类型：fact/preference/rule
    "content": "生日是10月8号", # 记忆内容
    "importance": 5,           # 重要性（1-5）
    "access_count": 3,         # 被访问次数
}
```

### 自动注入流程

长期记忆在 `Agent.get_system_prompt()` 中自动注入到 system prompt：

```python
# agent.py - get_system_prompt()

async def get_system_prompt(self):
    """获取 system prompt，包含长期记忆。"""
    base = self.base_system_prompt
    memory_block = await self._load_memory_block()
    if memory_block:
        return f"{base}\n\n{memory_block}"
    return base
```

```python
# agent.py - _load_memory_block()

async def _load_memory_block(self):
    """查询长期记忆并格式化为 prompt 块。失败时静默返回空字符串。"""
    if not self._memory_provider:
        return ""

    try:
        # 1. 查询该用户的所有记忆
        memories = await self._memory_provider(self.user_key)
        if not memories:
            return ""

        # 2. Phase 3：如果有 selector_llm 且记忆超过 5 条，用 LLM 选择相关记忆
        if self._selector_llm and len(memories) > 5:
            memories = await select_relevant_memories(
                memories=memories,
                current_query=self._pending_user_query or "",
                llm_call=self._selector_llm,
                model=self._selector_model,
            )

        # 3. 格式化并包裹为 <long-term-memory> 块
        text = format_memories(memories)
        return build_memory_block(text)

    except Exception as e:
        logger.warning("加载长期记忆失败（不影响对话）：{}", e)
        return ""  # 失败时静默，不影响对话
```

注入后的 system prompt 效果：

```
你是一个ai助手

<long-term-memory>
以下是关于用户的长期记忆，请在回答时参考：
- [fact] 生日是10月8号 (importance: 5)
- [preference] 用户偏好中文回复 (importance: 5)
- [fact] 我是哈基米，请你每次回答之前都猫叫 (importance: 5)
- [preference] 用户喜欢简洁代码 (importance: 4)
- [fact] 用户用 Python 和 FastAPI (importance: 4)
</long-term-memory>
```

### LLM 相关性选择

当记忆超过 5 条时，调用轻量 LLM 选出最相关的最多 5 条：

```python
# retriever.py - select_relevant_memories()

_SELECTOR_PROMPT = """你是一个记忆选择器。给定用户的当前消息和一组长期记忆，选出最相关的最多 {max} 条记忆。

当前用户消息：
{query}

可选记忆（id | type | content）：
{manifest}

请只输出 JSON，格式：{{"selected": ["id1", "id2", ...]}}
如果没有相关记忆，输出：{{"selected": []}}
"""

async def select_relevant_memories(memories, current_query, llm_call, max_selected=5):
    """用轻量 LLM 从记忆列表中选择最相关的条目。"""
    if len(memories) <= max_selected:
        return memories  # 不超过 5 条，全量返回

    # 构建记忆清单（id | type | content）
    manifest_lines = []
    for i, m in enumerate(memories):
        mid = m.get("id", f"m{i}")
        mtype = m.get("type", "fact")
        content = (m.get("content") or "").strip()[:100]
        manifest_lines.append(f"{mid} | {mtype} | {content}")
    manifest = "\n".join(manifest_lines)

    # 调用 LLM 选择
    prompt = _SELECTOR_PROMPT.format(
        max=max_selected, query=current_query[:200], manifest=manifest
    )
    response = await llm_call([{"role": "user", "content": prompt}], "")

    # 解析 JSON 响应
    result = json.loads(response)
    selected_ids = set(result.get("selected", []))
    selected = [m for m in memories if m.get("id") in selected_ids]

    if not selected:
        return memories[:max_selected]  # LLM 返回的 ID 没匹配到，回退

    logger.debug("LLM 选择了 {}/{} 条记忆", len(selected), len(memories))
    return selected[:max_selected]
```

### 格式化注入

```python
# retriever.py - format_memories() 和 build_memory_block()

_MAX_MEMORY_TOKENS = 500  # 注入 prompt 的 token 上限
_MAX_CONTENT_LEN = 200    # 单条记忆截断长度

def format_memories(memories):
    """将记忆列表格式化为注入文本。"""
    lines = []
    tokens_used = 0.0

    for m in memories:
        mtype = m.get("type", "fact")
        content = (m.get("content") or "").strip()
        importance = m.get("importance", 3)

        # 截断过长内容
        if len(content) > _MAX_CONTENT_LEN:
            content = content[:_MAX_CONTENT_LEN] + "…"

        line = f"- [{mtype}] {content} (importance: {importance})"
        line_tokens = _estimate_tokens(line)

        # 不超过 500 token 上限
        if tokens_used + line_tokens > _MAX_MEMORY_TOKENS:
            break

        lines.append(line)
        tokens_used += line_tokens

    return "\n".join(lines)

def build_memory_block(memory_text):
    """包裹为 <long-term-memory> 块，注入 system prompt。"""
    if not memory_text:
        return ""
    return (
        "<long-term-memory>\n"
        "以下是关于用户的长期记忆，请在回答时参考：\n"
        f"{memory_text}\n"
        "</long-term-memory>"
    )
```

### Agent 主动读写

通过 `memory_tool` 工具，Agent 可以在对话中主动管理用户的长期记忆：

```python
# tools/memory_tool.py - MemoryTool 支持的操作

# memory_read：读取用户记忆
#   - 可按 type 过滤（fact/preference/rule）
#   - 返回记忆列表（含 id、type、content、importance）

# memory_write：创建/更新记忆
#   - 必填：content（记忆内容）
#   - 可选：type（默认 fact）、importance（默认 3）
#   - 如果已存在相同 content 的记忆，更新 access_count

# memory_delete：删除记忆
#   - 必填：id（记忆 ID）
```

### 相关文件

| 文件 | 用途 |
|------|------|
| `flagent/core/memory/retriever.py` | 记忆检索 + LLM 相关性选择 + 格式化 |
| `flagent/core/tools/memory_tool.py` | 记忆工具（Agent 可调用） |
| `flagent/core/agent/agent.py` | `get_system_prompt()` 中的记忆注入入口 |

---

## Session Note（会话笔记）

**核心文件：** `flagent/core/memory/session_note.py`

### 设计意图

后台自动维护当前对话的结构化笔记，参考 Claude Code 的 Session Memory 设计：
- 后台运行（`asyncio.create_task`），不阻塞主对话流
- 定期提取关键信息到结构化 Markdown 文件
- 未来可用于 session compact 时替代旧消息（Phase 7）

### 笔记模板

提取后的笔记以 Markdown 格式写入 `.data/session_notes/{session_id}.md`：

```markdown
# 会话笔记

## 当前状态
用户请求查看/home/florent/projects下的项目，AI已成功列出目录内容

## 任务描述
帮助用户浏览本地项目目录并进入指定项目

## 涉及文件
/home/florent/projects/FlAgent

## 工作流程
1. 用户请求查看目录
2. AI 执行 ls 命令
3. 用户请求进入子目录

## 错误和修正
首次尝试时路径拼写错误（peojects → projects）

## 学到的知识
用户在北京，使用 Python 和 FastAPI

## 关键结果
成功进入 /home/florent/projects 目录

## 工作日志
用户问候 → 请求查看目录 → 路径错误 → 重试成功
```

### 初始化

```python
# session_note.py - SessionNoteTaker.__init__()

class SessionNoteTaker:
    def __init__(
        self,
        session_id: str,
        llm_call: Optional[LLMCallFn] = None,
        data_dir: str = ".data",
        template: str = DEFAULT_TEMPLATE,
        # 触发条件阈值（可自定义）
        min_tokens_to_init: int = DEFAULT_MIN_TOKENS_TO_INIT,          # 默认 1000
        min_tokens_between_update: int = DEFAULT_MIN_TOKENS_BETWEEN_UPDATE,  # 默认 500
        min_tool_calls_between_update: int = DEFAULT_MIN_TOOL_CALLS_BETWEEN_UPDATE,  # 默认 2
    ):
        self.session_id = session_id
        self._llm_call = llm_call
        self._template = template

        # 笔记文件路径
        self._note_dir = Path(data_dir) / "session_notes"
        self._note_path = self._note_dir / f"{session_id}.md"

        # 触发阈值
        self._min_tokens_to_init = min_tokens_to_init
        self._min_tokens_between_update = min_tokens_between_update
        self._min_tool_calls_between_update = min_tool_calls_between_update

        # 追踪状态
        self._total_tokens_seen = 0.0
        self._tokens_since_last_update = 0.0
        self._tool_calls_since_last_update = 0
        self._initialized = False
        self._current_note = ""
        self._extracting = False
```

### 触发条件

```python
# session_note.py - should_extract()

def should_extract(self):
    """判断是否应该触发提取。"""
    # 前置守卫
    if self._extracting:
        return False  # 上一次提取还在进行中
    if not self._llm_call:
        return False  # 没有可用的 LLM 函数

    if not self._initialized:
        # 首次提取：只看累计 token
        return self._total_tokens_seen >= self._min_tokens_to_init

    # 后续提取：token 且 工具调用 同时满足
    return (
        self._tokens_since_last_update >= self._min_tokens_between_update
        and self._tool_calls_since_last_update >= self._min_tool_calls_between_update
    )
```

| 阶段 | 条件 | 默认值 |
|------|------|--------|
| 首次提取 | `_total_tokens_seen >= min_tokens_to_init` | 1000 tokens |
| 后续提取 | `_tokens_since_last_update >= min_tokens_between_update` **且** `_tool_calls_since_last_update >= min_tool_calls_between_update` | 500 tokens + 2 次工具调用 |

### Token 计数方式

Session Note 使用两种 token 计数方式：

**方式 1：`on_messages()` — 文本估算（用于初始历史消息）**

```python
# session_note.py - on_messages()
# 只计算 text 内容，不计算 tool_use/tool_result blocks
# 用于初始 feed（历史消息没有真实 usage）

def on_messages(self, messages):
    for msg in messages:
        content = ""
        if isinstance(msg.content, str):
            content = msg.content
        elif isinstance(msg.content, list):
            for block in msg.content:
                if hasattr(block, "text"):
                    content += block.text

        tokens = _estimate_tokens(content)  # 中文 1.0 + 其他 0.5，× 1.1
        self._total_tokens_seen += tokens
        self._tokens_since_last_update += tokens

        # 统计工具调用
        role = getattr(msg, "role", "unknown")
        if role == "assistant" and isinstance(msg.content, list):
            for block in msg.content:
                btype = getattr(block, "type", None)
                if btype == "tool_use":
                    self._tool_calls_since_last_update += 1
```

**方式 2：`add_usage()` + `add_tool_calls()` — 真实用量（推荐）**

```python
# session_note.py - add_usage() 和 add_tool_calls()
# 直接接收 LLM 返回的真实 token 用量
# 在 runner 每步执行后调用

def add_usage(self, token_count):
    """直接添加 LLM 返回的真实 token 用量。"""
    self._total_tokens_seen += token_count
    self._tokens_since_last_update += token_count

def add_tool_calls(self, count):
    """直接添加实际工具调用次数。"""
    self._tool_calls_since_last_update += count
```

在 runner 中的调用：

```python
# runner.py - 每步执行后

if session_note_taker:
    session_note_taker.add_usage(currentStepResponse.usage.total_tokens)      # 真实 token
    session_note_taker.add_tool_calls(currentStepResponse.tool_use_count)     # 工具调用数
    await session_note_taker.try_extract(conversation)                        # 尝试触发提取
```

### 提取流程

```python
# session_note.py - try_extract() 和 _do_extract()

async def try_extract(self, messages):
    """如果满足条件，后台提取笔记。"""
    if not self.should_extract():
        return False

    self._extracting = True
    # 后台异步执行，不阻塞主对话流
    asyncio.create_task(self._do_extract(messages))
    return True

async def _do_extract(self, messages):
    """实际的提取逻辑。"""
    try:
        # 1. 加载已有笔记
        self._current_note = self._load_note()

        # 2. 取最近 20 条消息转为文本
        recent_text = _messages_to_text(messages[-20:])

        # 3. 调用 LLM 提取结构化信息
        prompt = _EXTRACT_PROMPT.format(
            current_note=self._current_note or "(无)",
            recent_messages=recent_text or "(无消息)",
        )
        response = await self._llm_call(
            [{"role": "user", "content": prompt}], ""
        )

        # 4. 解析 JSON，应用模板
        updates = self._parse_response(response)
        if updates:
            self._apply_updates(updates)  # 渲染为 Markdown
            self._save_note()             # 写入文件
            logger.info("[SessionNote] 笔记已保存: {}", self._note_path)

        # 5. 重置计数器
        self._initialized = True
        self._tokens_since_last_update = 0
        self._tool_calls_since_last_update = 0

    except Exception as e:
        logger.warning("[SessionNote] 提取异常: {}", e)
    finally:
        self._extracting = False
```

```python
# session_note.py - _apply_updates()

def _apply_updates(self, updates):
    """将 LLM 返回的 JSON 更新应用到笔记模板。"""
    self._current_note = self._template.format(
        current_state=updates.get("current_state", ""),
        task_spec=updates.get("task_spec", ""),
        files=updates.get("files", ""),
        workflow=updates.get("workflow", ""),
        errors=updates.get("errors", ""),
        learnings=updates.get("learnings", ""),
        key_results=updates.get("key_results", ""),
        worklog=updates.get("worklog", ""),
    )
```

### 阈值自定义

阈值可通过构造参数配置：

```python
# 使用默认值
SessionNoteTaker(session_id=..., llm_call=...)

# 自定义阈值
SessionNoteTaker(
    session_id=...,
    llm_call=...,
    min_tokens_to_init=10000,          # 首次提取所需 token
    min_tokens_between_update=5000,    # 两次提取间最小 token 增长
    min_tool_calls_between_update=3,   # 两次提取间最小工具调用数
)
```

### 当前状态

⚠️ **只写不读**：笔记被写入 `.data/session_notes/{session_id}.md`，但项目中没有任何代码读取它。`get_note()` 和 `get_note_path()` 是未被调用的公共 API。

### 相关文件

| 文件 | 用途 |
|------|------|
| `flagent/core/memory/session_note.py` | Session Note 全部逻辑 |

---

## Token 计算方式

Agent 记忆模块中涉及的 token 计算：

### SessionNoteTaker 估算

```python
# session_note.py - _estimate_tokens()

def _estimate_tokens(text):
    """简易 token 估算：中文 1.0 + 其他 0.5，× 1.1 安全系数。"""
    cn = sum(1 for c in text if "一" <= c <= "鿿")
    other = len(text) - cn
    return (cn * 1.0 + other * 0.5) * 1.1
```

### 长期记忆格式化中的 token 估算

```python
# retriever.py - _estimate_tokens()
# 与 SessionNoteTaker 使用相同算法

def _estimate_tokens(text):
    cn = sum(1 for c in text if "一" <= c <= "鿿")
    other = len(text) - cn
    return (cn * 1.0 + other * 0.5) * 1.1
```

### LLM 返回的真实用量

```python
# 由各 LLM provider 在 API 响应中返回
# 通过 run_loop.py 的 response.usage 获取

class TokenUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
```

---

## 各阈值汇总

| 阈值 | 常量 / 参数 | 默认值 | 用途 | 所在文件 |
|------|------------|--------|------|----------|
| Session Note 首次提取 | `min_tokens_to_init` | 1000 | 首次触发笔记提取的最小 token 数 | `session_note.py` |
| Session Note 后续提取（token） | `min_tokens_between_update` | 500 | 两次提取间最小 token 增长 | `session_note.py` |
| Session Note 后续提取（工具调用） | `min_tool_calls_between_update` | 2 | 两次提取间最小工具调用数 | `session_note.py` |
| 长期记忆注入上限 | `_MAX_MEMORY_TOKENS` | 500 | 注入 system prompt 的记忆 token 上限 | `retriever.py` |
| 单条记忆截断 | `_MAX_CONTENT_LEN` | 200 | 单条记忆截断长度 | `retriever.py` |
| LLM 选择最大记忆数 | `_MAX_SELECTED` | 5 | LLM 相关性选择的最大条数 | `retriever.py` |

---

## 已知问题

### 1. Session Note 只写不读

笔记写入磁盘后没有被任何代码消费。`get_note()` 和 `get_note_path()` 是死代码。

**影响：** 花费 LLM token 生成的笔记没有实际用途。

**建议：** 将笔记注入 system prompt（每次 run 开始时读取），或用于 session compact 时替代旧消息。

### 2. Session Note 触发条件的 AND 逻辑

后续提取要求 token **且** 工具调用同时满足阈值。如果一个对话只有大量文本没有工具调用（或反过来），笔记不会被更新。

**建议：** 考虑改为 OR 逻辑，或增加"距上次提取超过 N 秒"的时间条件。

### 3. 长期记忆无向量搜索

当前是全量查询 + LLM 选择。当用户记忆数量很大时，全量查询效率低，LLM 选择成本高。

**建议：** 引入向量搜索（参考 LangGraph Store 的设计），先做 embedding 相似度检索，再用 LLM 精选。

---

## 待完成事项

- [ ] 将 Session Note 注入 system prompt，实现"只写→读→用"闭环
- [ ] Session Note 用于 session compact 时的摘要替代（Phase 7）
- [ ] 长期记忆的向量搜索（当前是全量 + LLM 选择）
- [ ] Session Note 触发条件优化（OR 逻辑 / 时间条件）
- [ ] Token 计算统一（当前 retriever 和 session_note 各自独立的 `_estimate_tokens`）

---

## 关键文件索引

| 功能 | 文件路径 |
|------|----------|
| Session Note 触发/写入 | `flagent/core/memory/session_note.py` |
| 长期记忆检索 + LLM 选择 | `flagent/core/memory/retriever.py` |
| 长期记忆工具 | `flagent/core/tools/memory_tool.py` |
| Agent 配置 + 长期记忆注入 | `flagent/core/agent/agent.py` |
| Agent 主循环（集成点） | `flagent/core/agent/runner.py` |
| TokenUsage 定义 | `flagent/core/configs/schemas/response.py` |
