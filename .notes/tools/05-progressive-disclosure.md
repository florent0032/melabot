# 渐进式工具披露（Progressive Tool Disclosure）

## 问题背景

当注册的工具数量很多时（如 30+ 个工具），每个工具的 schema（name + description + parameters）会消耗大量 token。在 128K 上下文窗口中，工具 schema 可能占用 10%+ 的空间，挤压对话历史和系统提示的空间。

## 解决方案

FlAgent 实现了 **Phase 3 渐进式工具披露**：当可延迟工具的 token 开销超过阈值时，将它们替换为 3 个轻量级桥接工具，LLM 通过搜索按需发现和调用工具。

**文件**：`flagent/core/tools/tool_search.py`

## 核心工具 vs 可延迟工具

```python
CORE_TOOLS = frozenset({
    "execute_shell",
    "read_file", "write_file", "edit_file", "glob_file", "grep_file",
    "memory",
    "kb_manager", "kb_search",
    "corpus_list", "corpus_search",
    "get_weather",
})
```

**核心工具永远不被延迟**——它们是基础能力，每次对话都可能用到。

可延迟工具：MCP 工具、自定义工具等不常用或可按需发现的工具。

## 三个桥接工具

### 1. `tool_search` — 搜索工具

```json
{
    "name": "tool_search",
    "description": "搜索 N 个按需加载的工具。返回匹配的工具名称和描述。",
    "parameters": {
        "query": "描述你需要的能力，如 '创建GitHub issue'",
        "limit": "返回数量，默认5"
    }
}
```

### 2. `tool_describe` — 获取工具详情

```json
{
    "name": "tool_describe",
    "description": "加载 tool_search 返回的某个工具的完整参数 Schema。必须在 tool_call 之前调用。",
    "parameters": {
        "name": "工具名称（tool_search 返回的 name）"
    }
}
```

### 3. `tool_call` — 调用工具

```json
{
    "name": "tool_call",
    "description": "调用一个延迟工具。参数格式见 tool_describe 返回的 Schema。",
    "parameters": {
        "name": "工具名称",
        "arguments": "工具参数"
    }
}
```

## 使用流程

```
LLM 需要创建 GitHub issue
    ↓
调用 tool_search(query="创建GitHub issue")
    ↓
返回匹配工具：[{name: "github:create_issue", description: "..."}]
    ↓
调用 tool_describe(name="github:create_issue")
    ↓
返回完整 schema：{parameters: {title: ..., body: ..., labels: ...}}
    ↓
调用 tool_call(name="github:create_issue", arguments={title: "...", body: "..."})
    ↓
框架转发给真实工具执行，返回结果
```

## ToolSearchEngine 核心逻辑

### 1. 分类（classify）

```python
def classify(self, tool_schemas):
    visible, deferrable = [], []
    for td in tool_schemas:
        name = td.get("function", {}).get("name", "")
        if name in BRIDGE_TOOL_NAMES:
            continue
        if name in CORE_TOOLS:
            visible.append(td)
        else:
            deferrable.append(td)
    return visible, deferrable
```

### 2. Token 估算

```python
@staticmethod
def estimate_tokens(schemas):
    total_chars = sum(len(json.dumps(s, ensure_ascii=False, separators=(",", ":"))) for s in schemas)
    return int(math.ceil(total_chars / 4.0))  # 1 token ≈ 4 字符
```

### 3. 阈值门控

```python
def should_activate(self, deferrable_tokens):
    threshold = int(self.context_length * (self.threshold_pct / 100.0))
    return deferrable_tokens >= threshold
```

默认阈值：上下文窗口的 10%。例如 128K 上下文 → 12.8K token 阈值。

### 4. 组装入口（assemble）

```python
def assemble(self, tool_schemas):
    visible, deferrable = self.classify(tool_schemas)
    if not deferrable:
        return tool_schemas, False  # 无延迟工具，不激活

    deferrable_tokens = self.estimate_tokens(deferrable)
    if not self.should_activate(deferrable_tokens):
        return tool_schemas, False  # 未达阈值，不激活

    self.build_catalog(deferrable)  # 构建搜索目录
    bridge = self.bridge_tool_schemas(len(deferrable))
    return visible + bridge, True   # 返回核心工具 + 桥接工具
```

## BM25 搜索实现

内联实现，无外部依赖，特别优化了 CJK 文本：

### 分词器

```python
def _tokenize(text: str) -> List[str]:
    """英文按空格/标点拆分，中文额外生成 bigram"""
    tokens = []
    for raw in _TOKEN_RE.findall(text):
        word = raw.lower()
        has_cjk = any(_is_cjk(ch) for ch in word)
        if has_cjk:
            cjk_chars = [ch for ch in word if _is_cjk(ch)]
            tokens.extend(cjk_chars)  # unigram: ["北", "京", "大", "学"]
            for i in range(len(cjk_chars) - 1):
                tokens.append(cjk_chars[i] + cjk_chars[i + 1])  # bigram: ["北京", "京大", "大学"]
        else:
            tokens.append(word)
    return tokens
```

**示例**：`"北京大学"` → `["北", "京", "大", "学", "北京", "京大", "大学"]`

bigram 让中文短语匹配更精准——搜索"北京"时能直接命中 bigram token。

### BM25 评分

```python
def _bm25_score(query_tokens, doc_tokens, doc_freq, n_docs, k1=1.5, b=0.75):
    score = 0.0
    dl = len(doc_tokens)
    doc_tf = Counter(doc_tokens)
    for q in query_tokens:
        df = doc_freq.get(q, 0)
        if df == 0: continue
        idf = math.log(1 + (n_docs - df + 0.5) / (df + 0.5))
        tf = doc_tf.get(q, 0)
        if tf == 0: continue
        norm = tf * (k1 + 1) / (tf + k1 * (1 - b + b * dl / max(dl, 1.0)))
        score += idf * norm
    return score
```

### 子串回退

```python
if not scored:  # BM25 零结果
    ql = query.lower()
    for entry in self._catalog:
        if ql in entry.name.lower():
            scored.append((0.1, entry))
```

## LLM 语义搜索兜底

当 BM25 分数过低或零结果时，用 LLM 做语义匹配（跨语言场景）：

```python
async def _llm_search(self, query, limit):
    tool_list = [f"- {e.name}: {e.description[:200]}" for e in self._catalog[:200]]
    messages = [
        {"role": "system", "content": "你是一个工具搜索助手。从工具列表中选出最相关的工具。只返回 JSON 数组。"},
        {"role": "user", "content": f"用户查询：{query}\n\n可用工具：\n{chr(10).join(tool_list)}"},
    ]
    resp = await self._llm_adapter.chat(messages, model=self._llm_model, tools=[])
    # 解析返回的 JSON 数组
    selected_names = json.loads(re.search(r"\[.*\]", content, re.DOTALL).group())
    return [name_to_entry[n] for n in selected_names if n in name_to_entry]
```

**适用场景**：用户用中文搜索英文工具名，或 vice versa。BM25 无法跨语言匹配，但 LLM 可以。

## 配置项

```python
@dataclass(frozen=True)
class ToolSearchConfig:
    enabled: str = "auto"              # "auto" | "on" | "off"
    threshold_pct: float = 10.0        # 可延迟工具 token 占上下文窗口的百分比阈值
    search_default_limit: int = 5      # tool_search 默认返回数
    max_search_limit: int = 20         # tool_search 最大返回数
    llm_fallback: bool = True          # 是否启用 LLM 语义搜索兜底
    llm_fallback_score: float = 2.0    # BM25 最高分低于此值触发 LLM
    llm_fallback_model: str = ""       # 兜底模型（空=复用主模型）
    llm_fallback_max_tools: int = 200  # 发给 LLM 的最大工具数
```

## 与 run_loop 的集成

在 `run_single_step()` 中：

```python
# 1. 获取原始 schema
raw_schemas = agent.tool_registry.get_schema(schema_mode)

# 2. 渐进式披露
tool_schemas, search_activated = tool_search_engine.assemble(raw_schemas)

# 3. 发给 LLM 的是 assembled（核心 + 桥接，或原始全部）
response = await agent.provider.chat(messages, model, tools=tool_schemas)

# 4. 工具调用时桥接拦截
for tub in tool_parts:
    block = await _handle_tool_call(tub, tool_executor, engine, search_activated)
```
