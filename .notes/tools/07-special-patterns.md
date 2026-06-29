# 工具系统特色设计模式

## 1. 依赖注入避免循环依赖

### 问题

Core 层的 `MemoryTool` 需要调用 Server 层的 `MemoryService`，但 Core 不能导入 Server（会产生循环依赖）。

### 解决方案

```python
# Core 层：定义接受函数引用的工具
class MemoryTool(Tool):
    def __init__(
        self,
        search_fn: Optional[SearchFn] = None,
        add_fn: Optional[AddFn] = None,
        # ...
    ):
        self._search_fn = search_fn

    async def _search(self, query):
        return await self._search_fn(self._user_key, query.strip(), 20)

# Server 层：创建闭包注入服务方法
async def _attach_memory_tool(agent, user_key, allow):
    svc = get_memory_service()
    async def _search(uid, query, limit):
        return [_mem_to_dict(m) for m in svc.list(uid, query=query, limit=limit)]
    tool = MemoryTool(search_fn=_search, ...)
    await agent.register_tool(tool)
```

**优势**：
- Core 层零 Server 依赖
- 工具可独立测试（注入 mock 函数）
- 服务层可自由替换实现

---

## 2. `_raw` 参数自愈机制

### 问题

某些 LLM（特别是中文模型）有时返回无法解析为 JSON 的 tool_call 参数。

### 解决方案

在 LLM 适配器层尝试修复，在执行器层提供友好错误：

```python
# LLM 层：_try_repair_malformed_json()
# 三种修复策略：后缀补全、正则提取、类型强转

# ToolExecutor 层：
if "_raw" in input_params and len(input_params) == 1:
    return ToolResultBlock(
        content=json.dumps({
            "status": "error",
            "detail": "参数格式错误。请严格按照工具的参数 schema 重新调用。"
                      f"原始内容（前 200 字符）：{raw[:200]}"
        }),
        is_error=True,
    )
```

**效果**：LLM 看到错误提示后会修正参数格式重试，整个对话不会崩溃。

---

## 3. 三层安全防护（ShellTool）

### 第一层：正则模式匹配

```python
deny_patterns = [
    r":\(\)\s*\{.*\};\s*:",           # fork bomb
    r"\bdd\s+if=.*of=/dev/[a-z]",     # dd 写入设备
    r"\b(shutdown|reboot|poweroff)\b", # 系统关机
    r"\bmkfs\b",                       # 格式化
    r"\bmodprobe\b|\brmmod\b",         # 内核模块
]
```

### 第二层：路径保护

```python
_DANGEROUS_RM_RE = re.compile(r"\brm\b.*\s+(/|~|/\*|/\.\.)\s*$")
```

### 第三层：工作空间限制（可选）

```python
if self.restrict_to_workspace:
    if ".." in command:
        return "Security Error: 不允许路径遍历"
    # 检查 cwd 是否在 workspace 内
```

### 环境变量清理

只传递必要的系统变量，防止敏感信息泄露：

```python
env = {
    "HOME": os.environ.get("HOME", "/tmp"),
    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
    "LANG": os.environ.get("LANG", "C.UTF-8"),
    "TERM": "dumb",
}
```

---

## 4. 多编码回退读取

处理中日韩混合编码的文件：

```python
def _read_file_content(path: Path) -> str:
    for enc in ("utf-8", "utf-8-sig", "gb18030", "shift_jis", "latin-1"):
        try:
            return path.read_text(encoding=enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    raise ValueError(f"无法以任何支持的编码读取文件：{path}")
```

**编码优先级**：UTF-8（最常见）→ GB18030（中文）→ Shift_JIS（日文）→ Latin-1（万能回退）

---

## 5. FTS5 双通道搜索

知识库和语料库都采用 FTS5 + LIKE 双通道搜索：

```python
# 通道 1: FTS5 MATCH（英文效果好）
fts_rows = conn.execute(
    "SELECT ... FROM docs WHERE docs MATCH ? LIMIT ?", (kw, limit)
).fetchall()

# 通道 2: LIKE 兜底（中日文连续文本）
like_rows = conn.execute(
    "SELECT ... FROM docs WHERE content LIKE ? LIMIT ?", (f"%{kw}%", limit)
).fetchall()
```

**设计理由**：FTS5 的 tokenizer 对英文分词效果好，但对中日文这类无空格语言，LIKE 的子串匹配能捕获 FTS 漏掉的结果。

**Trigram tokenizer**：优先使用 SQLite 的 trigram tokenizer，对 CJK 子串搜索更友好。

---

## 6. 工具结果高亮

知识库/语料库搜索结果用 `【】` 包裹关键词：

```python
def _highlight(text, kw_list):
    for kw in sorted(kw_list, key=len, reverse=True):
        text = text.replace(kw, f"【{kw}】")
    return text
```

**按长度降序排列**：避免短关键词先替换导致长关键词的高亮错位。例如先替换"北京大学"再替换"北京"。

---

## 7. Snippet 以命中位置为中心

```python
def _snippet(content, kw_list, max_len=280):
    positions = [content.find(kw) for kw in kw_list if kw in content]
    if not positions:
        return _highlight(content[:max_len], kw_list)
    pos = min(positions)
    start = max(pos - max_len // 3, 0)
    chunk = content[start:start + max_len]
    return _highlight(chunk, kw_list)
```

不是简单截取开头，而是以第一个关键词命中位置为中心，向前保留 1/3、向后保留 2/3。

---

## 8. EditFileTool 唯一匹配保护

```python
count = content.count(p.old_string)
if count == 0:
    return {"error": "未在文件中找到匹配的文本"}
if count > 1 and not p.replace_all:
    return {"error": f"old_string 出现 {count} 次，请提供更精确的上下文"}
```

默认要求 `old_string` 在文件中只出现一次，避免意外替换。需要批量替换时显式设置 `replace_all=true`。

---

## 9. SkillViewerTool 使用统计回调

```python
if self._on_used:
    now = datetime.now(timezone.utc).isoformat()
    await self._on_used(skill.name, now)  # 异步，不阻塞
```

记录每个 Skill 的使用时间和频率，用于生命周期管理（30 天未用 → stale，90 天 → archived）。

---

## 10. 工具 Schema 三档粒度

| 模式 | name | description | parameters | 用途 |
|---|---|---|---|---|
| `full` | ✅ | ✅ | ✅ 完整 | 首次使用 |
| `light` | ✅ | ✅ | 空对象 | 已熟悉用法 |
| `param` | ✅ | 空 | ✅ 完整 | 只关注格式 |

通过 `AgentConfig.schemaMode` 控制，可在 ChatRequest 中指定。

---

## 11. 桥接工具的透明转发

`tool_call` 桥接工具解析参数后，构造一个新的 `ToolUseBlock` 转发给真实工具：

```python
if tub.name == TOOL_CALL_NAME:
    real_name, real_args, err = engine.dispatch_tool_call(tub.input)
    real_tub = ToolUseBlock(id=tub.id, name=real_name, input=real_args)
    return await tool_executor.execute_single_tool(real_tub)
```

**对工具完全透明**：被延迟的工具不知道自己是通过桥接调用的，执行逻辑与直接调用完全一致。

---

## 12. 40/60 输出截断策略

```python
head_size = int(_MAX_OUTPUT * 0.4)  # 前 40%
tail_size = _MAX_OUTPUT - head_size  # 后 60%
```

**设计理由**：
- 命令输出的**开头**通常是版本信息、帮助文本等
- **末尾**通常是执行结果、错误信息、测试报告
- 保留更多尾部信息让 LLM 能看到关键结果

---

## 13. 全局单例 registry

```python
# tool_registry.py 末尾
registry = ToolRegistry()
```

所有内置工具模块在顶层调用 `registry.register(...)` 将自己注册到全局注册表。`discover_builtin_tools()` 通过 AST 检测自动发现这些模块。

---

## 14. MCP 工具连接重试

```python
# mcp/session.py
class MCPClient:
    async def call_tool_with_reconnect(self, name, args):
        # 使用 tenacity 库实现重试
        # 连接断开时自动重连
```

MCP 服务器可能因为网络波动断开连接，客户端自动重连保证工具调用的可靠性。
