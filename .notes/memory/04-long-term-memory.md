# 长期记忆系统

## 架构

长期记忆由三层协作：

```
┌──────────────────────────────────────────┐
│  MemoryTool（Agent 工具）                 │
│  Agent 在对话中自主搜索/添加/更新/删除记忆 │
├──────────────────────────────────────────┤
│  MemoryService（Server 服务）             │
│  SQLite memories 表 CRUD                 │
├──────────────────────────────────────────┤
│  retriever.py（Core 检索）                │
│  格式化 + LLM 相关性选择 → 注入 prompt    │
└──────────────────────────────────────────┘
```

## MemoryService — 存储层

**文件**：`flagent/server/services/memory_service.py`

### 数据库 Schema

```sql
CREATE TABLE memories (
    id TEXT PRIMARY KEY,           -- UUID
    user_key TEXT NOT NULL DEFAULT 'default',
    type TEXT DEFAULT 'fact',      -- fact/preference/profile/episodic
    scope TEXT DEFAULT 'global',   -- global/session
    session_id TEXT,               -- scope=session 时关联的会话
    content TEXT NOT NULL,          -- 记忆内容
    tags TEXT DEFAULT '[]',         -- JSON 数组
    importance INTEGER DEFAULT 3,  -- 1-5
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    meta TEXT DEFAULT '{}'
);
```

### 记忆类型

| type | 用途 | 示例 |
|---|---|---|
| `fact` | 事实性信息 | "用户的母语是中文" |
| `preference` | 用户偏好 | "偏好简洁的代码风格" |
| `profile` | 用户画像 | "后端开发者，主要用 Python" |
| `episodic` | 情节性记忆 | "上次讨论了 API 设计方案" |

### CRUD 操作

```python
class MemoryService:
    def list(self, user_key, query=None, limit=200):
        if query:
            # LIKE 搜索（简单但对中文够用）
            return "SELECT * FROM memories WHERE user_key = ? AND content LIKE ? ORDER BY importance DESC"

    def create(self, user_key, data: MemoryUpsert) -> MemoryDTO:
        mid = uuid4().hex
        # INSERT ...

    def update(self, user_key, mem_id, data: MemoryUpsert) -> Optional[MemoryDTO]:
        # UPDATE ...

    def delete(self, user_key, mem_id) -> bool:
        # DELETE ...
```

**搜索方式**：`LIKE %query%`，简单但对中文子串匹配够用。没有用 FTS5，因为长期记忆数量通常不多（几十到几百条）。

## MemoryDTO / MemoryUpsert

**文件**：`flagent/server/schemas/advanced.py`

```python
class MemoryDTO(BaseModel):
    id: str
    userKey: str = "default"
    type: str = "fact"
    scope: str = "global"       # global（永久）| session（仅当前会话）
    sessionId: Optional[str] = None
    content: str = ""
    tags: List[str] = []
    importance: int = 3         # 1-5
    createdAt: str = ""
    updatedAt: str = ""
    meta: dict = {}

class MemoryUpsert(BaseModel):
    type: str = "fact"
    scope: str = "global"
    sessionId: Optional[str] = None
    content: str
    tags: List[str] = []
    importance: int = 3
```

## MemoryTool — Agent 自主管理

**文件**：`flagent/core/tools/memory_tool.py`

Agent 在对话中可以自主调用此工具管理记忆。

### 依赖注入

```python
class MemoryTool(Tool):
    def __init__(
        self,
        search_fn: Optional[SearchFn] = None,   # (user_key, query, limit) -> list[dict]
        add_fn: Optional[AddFn] = None,          # (user_key, type, content, importance) -> dict
        update_fn: Optional[UpdateFn] = None,
        delete_fn: Optional[DeleteFn] = None,
        list_fn: Optional[ListFn] = None,
        user_key: str = "default",
    ):
```

### 注入过程（agent_factory.py）

```python
async def _attach_memory_tool(agent, user_key, allow):
    svc = get_memory_service()

    async def _search(uid, query, limit):
        return [_mem_to_dict(m) for m in svc.list(uid, query=query, limit=limit)]

    async def _add(uid, typ, content, importance):
        return _mem_to_dict(svc.create(uid, MemoryUpsert(type=typ, content=content, importance=importance)))

    tool = MemoryTool(search_fn=_search, add_fn=_add, ...)
    await agent.register_tool(tool)
```

**模式**：Server 层创建闭包函数 → 注入到 Core 层的 MemoryTool → 避免循环依赖。

## 记忆注入到 System Prompt

**文件**：`flagent/core/memory/retriever.py`

### 注入流程

```python
# agent.py
async def _load_memory_block(self):
    memories = await self._memory_provider(self.user_key)  # 查询所有记忆

    # Phase 3: 如果记忆超过 5 条，用 LLM 选择最相关的
    if self._selector_llm and len(memories) > 5:
        memories = await select_relevant_memories(
            memories=memories,
            current_query=self._pending_user_query,
            llm_call=self._selector_llm,
        )

    text = format_memories(memories)      # 格式化为列表
    return build_memory_block(text)        # 包裹为 XML 块
```

### 格式化

```python
def format_memories(memories):
    lines = []
    tokens_used = 0.0
    for m in memories:
        content = m.get("content", "")[:200]  # 截断过长内容
        line = f"- [{m['type']}] {content} (importance: {m['importance']})"
        if tokens_used + _estimate_tokens(line) > 500:  # token 预算 500
            break
        lines.append(line)
    return "\n".join(lines)

def build_memory_block(memory_text):
    return (
        "<long-term-memory>\n"
        "以下是关于用户的长期记忆，请在回答时参考：\n"
        f"{memory_text}\n"
        "</long-term-memory>"
    )
```

### 注入效果

```xml
<long-term-memory>
以下是关于用户的长期记忆，请在回答时参考：
- [fact] 用户的母语是中文 (importance: 5)
- [preference] 偏好简洁的代码风格 (importance: 3)
- [profile] 后端开发者，主要用 Python (importance: 4)
</long-term-memory>
```

## LLM 相关性选择

当记忆超过 5 条时，用 LLM 选择最相关的：

```python
async def select_relevant_memories(memories, current_query, llm_call, model, max_selected=5):
    # 构建记忆清单
    manifest = "\n".join(f"{m['id']} | {m['type']} | {m['content'][:100]}" for m in memories)

    # LLM 选择
    prompt = f"当前用户消息：{current_query}\n\n可选记忆：\n{manifest}\n\n选出最相关的{max_selected}条。"
    response = await llm_call([{"role": "user", "content": prompt}], model)
    selected_ids = json.loads(response)["selected"]

    return [m for m in memories if m["id"] in selected_ids]
```

**回退**：LLM 失败时按 `importance` 排序取前 N 条。

## 记忆的生命周期

```
用户/Agent 创建记忆
    ↓
MemoryService.create() → SQLite memories 表
    ↓
下次对话时：
    retriever 查询 → format_memories() → 注入 system prompt
    ↓
    如果超过 5 条 → LLM 相关性选择
    ↓
Agent 可以通过 MemoryTool 更新/删除记忆
    ↓
用户可以通过 Dashboard 管理记忆（CRUD UI）
```

## Token 预算

| 项目 | 限制 |
|---|---|
| 单条记忆内容 | 最多 200 字符 |
| 记忆总 token | 最多 500 token |
| LLM 选择的最大条数 | 5 条 |
| 查询返回上限 | 200 条 |

这些硬性限制确保记忆不会撑爆上下文窗口。
