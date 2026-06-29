# 内置工具详解

FlAgent 内置了 15+ 个工具，覆盖文件操作、Shell 执行、知识库、语料库、记忆管理等场景。

---

## 1. ShellTool — Shell 命令执行

**文件**：`flagent/core/tools/shell.py`
**名称**：`execute_shell`
**Toolset**：`SYSTEM`

### 核心特性

#### 跨平台支持
```python
if _IS_WINDOWS:
    shell_executable = env.get("COMSPEC", "cmd.exe")
    args = [shell_executable, "/c", command]
else:
    shell_executable = shutil.which("bash") or "/bin/sh"
    args = [shell_executable, "-c", command]
```

#### 安全防护（`_guard_command`）

多层危险命令检测：

```python
# 1. 正则模式匹配
self.deny_patterns = [
    r":\(\)\s*\{.*\};\s*:",           # fork bomb
    r"\bdd\s+if=.*of=/dev/[a-z]",     # dd 写入设备
    r"\b(shutdown|reboot|poweroff|halt|init\s+0)\b",  # 系统关机
    r"\bmkfs\b",                       # 格式化文件系统
    r"\bmodprobe\b|\brmmod\b",         # 内核模块操作
]

# 2. 保护根目录和 home
self._DANGEROUS_RM_RE = re.compile(r"\brm\b.*\s+(/|~|/\*|/\.\.)\s*$")

# 3. 工作空间限制（可选）
if self.restrict_to_workspace:
    if ".." in command:
        return "Security Error: 不允许路径遍历"
```

#### 输出截断策略（40/60）

```python
if len(result_text) > _MAX_OUTPUT:  # 10,000 字符
    head_size = int(_MAX_OUTPUT * 0.4)  # 前 40%
    tail_size = _MAX_OUTPUT - head_size  # 后 60%
    result_text = (
        result_text[:head_size]
        + f"\n... (truncated {len(result_text) - _MAX_OUTPUT} chars) ...\n"
        + result_text[-tail_size:]
    )
```

**设计理由**：命令输出的**重要信息通常在末尾**（如测试结果、编译错误），所以保留 60% 给尾部。

#### 人性化退出码提示

```python
_EXIT_CODE_NOTES = {
    1: {"grep": "未找到匹配项", "diff": "文件有差异"},
    126: "权限不足或文件不可执行",
    127: "命令未找到",
    130: "被 Ctrl+C 终止 (SIGINT)",
    139: "段错误 (SIGSEGV)",
}
```

#### 环境变量清理

```python
def _build_env(self):
    env = {
        "HOME": os.environ.get("HOME", "/tmp"),
        "PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/local/bin"),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "TERM": "dumb",
    }
    # 只保留必要的变量，防止敏感信息泄露
```

#### cd 命令提示

```python
if re.match(r"\bcd\b", command.strip()):
    result["note"] = "cd 命令不会影响后续命令的工作目录，请使用 working_dir 参数"
```

**原因**：每次 `subprocess` 独立，`cd` 不会持久化到下次调用。

---

## 2. 文件系统工具（5 个）

**文件**：`flagent/core/tools/file_tools.py`
**Toolset**：`File System`

### 共享安全常量

```python
_BINARY_EXTS = {".exe", ".bin", ".so", ".dll", ".jpg", ".png", ".mp3", ".zip", ".pdf", ...}
_DEVICE_PATHS = {"/dev/zero", "/dev/random", "/dev/urandom", "/dev/stdin", ...}
_SENSITIVE_DIR_PREFIXES = ["/etc/", "/boot/", "/proc/", "/sys/", "/private/etc/", ...]
_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", ".tox"}
_MAX_READ_CHARS = 100_000
_MAX_LINE_LEN = 2000
```

### ReadFileTool — 文件读取

**名称**：`read_file`

参数：
- `path`：文件路径（支持 `~` 和相对路径）
- `offset`：起始行号（1-indexed，默认 1）
- `limit`：最多读取行数（默认 2000，最大 2000）

特色：
- **多编码回退**：utf-8 → utf-8-sig → gb18030 → shift_jis → latin-1
- **带行号输出**：`{行号}\t{内容}`
- **二进制检测**：扩展名匹配 + null byte 检测
- **设备路径阻止**：防止读取 `/dev/zero` 等无限流设备
- **大文件截断**：超过 100K 字符时保留首尾各 50%

```python
def _read_file_content(path: Path) -> str:
    for enc in ("utf-8", "utf-8-sig", "gb18030", "shift_jis", "latin-1"):
        try:
            return path.read_text(encoding=enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    raise ValueError(f"无法以任何支持的编码读取文件：{path}")
```

### WriteFileTool — 文件写入

**名称**：`write_file`

参数：`path`, `content`

特色：
- **自动创建父目录**：`path.parent.mkdir(parents=True, exist_ok=True)`
- **敏感路径阻止**：拒绝写入 `/etc`, `/boot`, `/proc` 等

### EditFileTool — 精确编辑

**名称**：`edit_file`

参数：`path`, `old_string`, `new_string`, `replace_all`

特色：
- **唯一匹配要求**：默认要求 `old_string` 在文件中只出现一次
- **replace_all 模式**：设置 `replace_all=true` 可替换所有匹配项
- **精确替换**：不做正则，纯字符串匹配，避免意外修改

```python
count = content.count(p.old_string)
if count == 0:
    return {"error": "未在文件中找到匹配的文本"}
if count > 1 and not p.replace_all:
    return {"error": f"old_string 出现 {count} 次，请提供更精确的上下文"}
```

### GlobFileTool — 文件搜索

**名称**：`glob_file`

参数：`pattern`（如 `**/*.py`）, `path`（搜索起始目录）

特色：
- **按修改时间排序**：最新文件优先
- **最多 200 条结果**
- **支持 `**` 递归匹配**

### GrepFileTool — 内容搜索

**名称**：`grep_file`

参数：`pattern`（正则表达式）, `path`, `glob`（文件名过滤）, `case_insensitive`

特色：
- **递归搜索**：自动遍历目录
- **跳过无关目录**：`.git`, `node_modules`, `__pycache__` 等
- **二进制文件跳过**：扩展名 + null byte 双重检测
- **行截断**：超过 500 字符的行自动截断
- **最多 250 条结果**

```python
@staticmethod
def _walk_files(base: Path, glob_pattern: str | None) -> list[Path]:
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in _SKIP_DIRS]
        for fname in filenames:
            fpath = Path(dirpath) / fname
            if glob_pattern and not fpath.match(glob_pattern):
                continue
            files.append(fpath)
    return files
```

---

## 3. 知识库工具（2 个）

**文件**：`flagent/core/tools/kb_tool.py`
**Toolset**：`Knowledge Base`

### KBManager — 知识库管理

**名称**：`kb_manager`

操作：`create`, `delete`, `list`, `info`

特色：
- **SQLite FTS5 全文搜索**：优先使用 `trigram` tokenizer（对中日文子串搜索友好）
- **自动降级**：当前 SQLite 不支持 trigram 时降级为默认 tokenizer
- **分块入库**：按空行切分文本，每块最大 1200 字符

```python
def _create_docs_table(self, conn):
    try:
        conn.execute("""
        CREATE VIRTUAL TABLE docs USING fts5(
            filename UNINDEXED, chunk_id UNINDEXED, content,
            tokenize='trigram'
        )""")
        return "trigram"
    except sqlite3.OperationalError:
        # 降级到默认 tokenizer
        conn.execute("""
        CREATE VIRTUAL TABLE docs USING fts5(
            filename UNINDEXED, chunk_id UNINDEXED, content
        )""")
        return "default"
```

### UniversalSearchTool — 知识库搜索

**名称**：`kb_search`

特色：**双通道搜索**

```python
def _search_one_keyword(self, conn, kw, limit):
    rows = []
    # 通道 1: FTS5 MATCH（精确匹配）
    fts_rows = conn.execute(
        "SELECT ... FROM docs WHERE docs MATCH ? LIMIT ?", (kw, limit)
    ).fetchall()
    rows.extend([(f, c, content, "fts") for f, c, content in fts_rows])

    # 通道 2: LIKE 兜底（中日文连续文本）
    like_rows = conn.execute(
        "SELECT ... FROM docs WHERE content LIKE ? LIMIT ?", (f"%{kw}%", limit)
    ).fetchall()
    rows.extend([(f, c, content, "like") for f, c, content in like_rows])

    return rows
```

**设计理由**：FTS5 对英文效果好，但对中日文这类无空格语言，LIKE 兜底能捕获 FTS 漏掉的子串匹配。

**结果高亮**：关键词用 `【】` 包裹，如 `【北京大学】附近`。

---

## 4. 语料库工具（2 个）

**文件**：`flagent/core/tools/corpus_tool.py`
**Toolset**：`Corpus`

### 定位差异

| | 知识库 | 语料库 |
|---|---|---|
| **用途** | 通用文档检索 | 个人语录/外语用例 |
| **搜索方式** | FTS5 MATCH + LIKE | 同左 |
| **存储** | `.data/kb/` | `.data/corpus/` |
| **管理** | KBManager CRUD | 独立函数 + Dashboard |

### CorpusListTool

列出所有语料库：名称、描述、chunk 数、文件数。

### CorpusSearchTool

在指定语料库中搜索关键词，返回高亮片段。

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

**特色**：snippet 以关键词命中位置为中心展开，而非简单截取开头。

---

## 5. MemoryTool — 长期记忆管理

**文件**：`flagent/core/tools/memory_tool.py`
**Toolset**：`Memory`
**名称**：`memory`

### 依赖注入模式

这是 FlAgent 工具系统中**最重要的设计模式之一**：

```python
class MemoryTool(Tool):
    def __init__(
        self,
        search_fn: Optional[SearchFn] = None,   # (user_key, query, limit) -> list[dict]
        add_fn: Optional[AddFn] = None,          # (user_key, type, content, importance) -> dict
        update_fn: Optional[UpdateFn] = None,    # (user_key, mem_id, type, content, importance) -> dict
        delete_fn: Optional[DeleteFn] = None,    # (user_key, mem_id) -> bool
        list_fn: Optional[ListFn] = None,        # (user_key, limit) -> list[dict]
        user_key: str = "default",
    ):
```

**为什么用依赖注入？**

Core 层不能导入 Server 层的 `MemoryService`（会产生循环依赖）。解决方案：
1. Core 定义 `MemoryTool`，接受函数引用
2. Server 的 `agent_factory.py` 创建闭包函数，注入 `MemoryService` 的方法
3. `MemoryTool` 通过注入的函数间接调用 Server 层服务

```python
# agent_factory.py 中的注入
async def _attach_memory_tool(agent, user_key, allow):
    svc = get_memory_service()

    async def _search(uid, query, limit):
        return [_mem_to_dict(m) for m in svc.list(uid, query=query, limit=limit)]

    async def _add(uid, typ, content, importance):
        return _mem_to_dict(svc.create(uid, MemoryUpsert(...)))

    tool = MemoryTool(search_fn=_search, add_fn=_add, ...)
    await agent.register_tool(tool)
```

### 操作类型

| action | 说明 |
|---|---|
| `search` | 按关键词搜索记忆 |
| `add` | 添加新记忆（type: fact/preference/profile/episodic） |
| `update` | 更新已有记忆 |
| `delete` | 删除记忆 |
| `list` | 列出所有记忆 |

### 记忆类型

| type | 用途 |
|---|---|
| `fact` | 事实性信息 |
| `preference` | 用户偏好 |
| `profile` | 用户画像 |
| `episodic` | 情节性记忆（特定事件） |

---

## 6. SkillViewerTool — 技能查看

**文件**：`flagent/core/tools/skill_viewer.py`
**Toolset**：`skills`
**名称**：`view_skill`

### 渐进式披露的体现

System prompt 只注入 Skills 的元数据（name + description），LLM 决定使用某个 Skill 时，调用 `view_skill` 获取完整指令：

```python
async def execute(self, **kwargs):
    skill = self._skills.get(skill_name)
    return {
        "skill": skill.name,
        "display_name": skill.display,
        "description": skill.description,
        "instructions": skill.instructions,  # 完整 SKILL.md 内容
        "tools": skill.tools,                # 关联的工具列表
    }
```

### 双向映射

```python
self._skills: Dict[str, Skill] = {}
for s in skills:
    self._skills[s.name] = s           # name → Skill
    if s.display_name and s.display_name != s.name:
        self._skills[s.display_name] = s  # display_name → Skill
```

支持用 `name`（如 `deep-research`）或 `display_name`（如 `深度研究`）调用。

### 使用统计回调

```python
if self._on_used:
    now = datetime.now(timezone.utc).isoformat()
    await self._on_used(skill.name, now)  # 异步记录，不阻塞返回
```

---

## 7. WeatherTool — 天气查询（测试用）

**文件**：`flagent/core/tools/get_weather.py`
**名称**：`get_weather`
**Toolset**：`For testing`

最简单的工具，返回模拟天气数据，主要用于测试框架功能。
