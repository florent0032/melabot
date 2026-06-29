# FlAgent Memory 学习路线图

> 基于 Hermes Agent、AgentScope、OpenAI Agents Python、LangGraph、Claude Code 五个项目的分析
> 创建日期：2026-06-07 | 更新：2026-06-07（加入 Claude Code）

---

## FlAgent 现状

### 已有

| 组件 | 文件 | 状态 |
|------|------|------|
| Session 持久化 | `core/memory/session_db.py` | ✅ SQLite，含 soft-delete + 摘要模式 |
| 上下文压缩管线 | `core/context/manager.py` | ✅ 工具结果压缩 → 中间摘要 → 截断 |
| LLM 摘要器 | `core/memory/summarizer.py` | ✅ 结构化 prompt（task_overview 等 5 字段） |
| Long-term Memory CRUD | `server/services/memory_service.py` | ✅ memories 表，支持 type/tags/importance |
| Memory API | `server/routers/memory.py` | ✅ list/create/update/delete |
| 消息序列化 | `core/memory/message_serializer.py` | ✅ JSON + __message_type__ 鉴别器 |
| Token 计数 | `core/context/token_counter.py` | ✅ 启发式（中文 1.0 + 其他 0.5）× 1.1 |

### 缺失

| 缺失 | 影响 | 参考 |
|------|------|------|
| 记忆注入到 prompt | agent 无法感知已存储的记忆 | Hermes / Claude Code |
| Memory 工具 | agent 无法自己读写记忆 | Hermes memory_tool.py |
| 相关性选择 | 全量注入或不注入，无智能筛选 | Claude Code findRelevantMemories |
| 自动记忆提取 | 对话中的有价值信息不会被自动保存 | Hermes Memory Nudge / Claude Code Session Memory |
| 记忆去重/合并 | 重复创建相同事实 | 所有项目 |
| 语义搜索 | 记忆量大后 LIKE 不够用 | LangGraph Store |
| Session-记忆桥接 | 摘要不会提升为长期记忆 | AgentScope offload / Claude Code |
| Token 感知压缩触发 | 当前是消息数而非 token 触发 | AgentScope trigger_ratio |
| 陈旧性处理 | 过时记忆无警告 | Claude Code memoryAge |
| 指令文件系统 | 无分层指令注入 | Claude Code CLAUDE.md |

---

## Phase 1：打通注入（最高优先级）

> 让已有的 `memories` 表真正参与 agent 运行

### 目标

- agent 在每次对话开始时，能读取用户的长期记忆
- 记忆以结构化格式注入 system prompt

### 需要做的

1. **创建 `MemoryRetriever`**（`core/memory/retriever.py`）
   - 从 MemoryService 按 user_key 查询记忆
   - 按 importance 排序，截断到 token 预算内（~500 tokens）
   - 格式化为 `<long-term-memory>` 块

2. **修改 `agent_factory.py`**
   - `build_agent()` 中查询记忆并追加到 system prompt
   - 格式示例：
     ```
     <long-term-memory>
     - [fact] 用户偏好中文回复（importance: 5）
     - [preference] 代码风格：简洁，少注释（importance: 4）
     - [profile] 后端开发者，常用 Python/FastAPI（importance: 3）
     </long-term-memory>
     ```

3. **修改 `runner.py`**
   - `AgentRunner.run()` 开始时加载记忆
   - 传入 context_manager 以计算 token 预算

### 参考

| 项目 | 文件 | 学什么 |
|------|------|--------|
| Hermes | `agent/system_prompt.py` | 冻结快照注入 system prompt 的 Volatile 层 |
| Claude Code | `src/memdir/memdir.ts` | MEMORY.md 索引 + `buildMemoryPrompt()` |
| Claude Code | `src/constants/prompts.ts` | 记忆行为指令作为 system prompt section |
| AgentScope | `agent/_agent.py` 的 `_prepare_model_input()` | summary 作为 UserMsg 插入 context 前端 |

### 预期效果

- agent 知道用户的偏好、历史事实
- 不需要用户每次重复说明

---

## Phase 2：Agent 自管理记忆工具

> 让 agent 能自己读写记忆

### 目标

- 注册 `memory` 内置工具
- agent 可以在对话中主动搜索、添加、修改、删除记忆

### 需要做的

1. **创建 `MemoryTool`**（`core/tools/memory_tool.py`）
   - 继承 `Tool` ABC
   - 四个 action：`search` / `add` / `update` / `delete`
   - `search`：按关键词搜索记忆（复用 MemoryService.list 的 LIKE 逻辑）
   - `add`：创建新记忆（type, content, importance, tags）
   - `update`：修改已有记忆（substring 匹配）
   - `delete`：删除记忆（substring 匹配）

2. **注册到 `agent_factory.py`** 和 **`tools.py`**

### 参考

| 项目 | 文件 | 学什么 |
|------|------|--------|
| Hermes | `tools/memory_tool.py` 的 `MEMORY_SCHEMA` | 三 action 设计（add/replace/remove） |
| Hermes | `tools/memory_tool.py` 的 `MemoryStore` | substring 匹配定位条目 |
| Claude Code | `src/memdir/memoryTypes.ts` | 四类型分类法（user/feedback/project/reference） |

### 预期效果

- agent 可以在对话中说"记住：用户喜欢简洁代码"→ 自动存储
- agent 可以在对话中搜索"用户之前提到什么编程语言？"→ 自动召回

---

## Phase 3：LLM 相关性选择

> 不是所有记忆都与每次对话相关——用轻量模型智能筛选

### 目标

- 用轻量 LLM 副查询选择最相关的记忆（而非全量注入）
- 支持去噪和去重

### 需要做的

1. **创建 `MemorySelector`**（`core/memory/selector.py`）
   - 扫描所有记忆的 frontmatter（name + description + type）
   - 用轻量模型（如 Haiku/GPT-4o-mini）做 side query：
     ```
     给定以下用户记忆列表和当前对话上下文，
     选择最相关的最多 5 条记忆。
     输出：{ selected_memories: ["id1", "id2", ...] }
     ```
   - 仅注入选中的记忆（而非全部）

2. **Recent-tool 去噪**
   - 当模型正在使用工具时，跳过该工具的使用参考文档
   - 但仍然选择警告/注意事项

3. **Already-surfaced 去重**
   - 追踪本轮对话已展示的记忆 ID
   - 5 个槽位预算用于新鲜候选

4. **陈旧性处理**
   - 记忆创建时间 > 1 天时附加警告：
     > "此记忆已 N 天未更新，内容可能已过时。"
   - 参考 Claude Code `src/memdir/memoryAge.ts`

### 参考

| 项目 | 文件 | 学什么 |
|------|------|--------|
| Claude Code | `src/memdir/findRelevantMemories.ts` | Sonnet 副查询选择 + 去噪 + 去重 |
| Claude Code | `src/memdir/memoryScan.ts` | 扫描 frontmatter 构建清单 |
| Claude Code | `src/memdir/memoryAge.ts` | 陈旧性检测 + 新鲜度警告 |

### 预期效果

- 注入的记忆更精准，减少无关信息干扰
- token 预算更高效（5 条精选 vs 全量注入）
- 过时记忆被标记，agent 知道需要验证

---

## Phase 4：Session Memory（会话内自动笔记）

> 后台自动维护当前对话的结构化笔记

### 目标

- 对话进行中自动提取关键信息到结构化笔记
- 笔记在压缩时可直接用作摘要（跳过 LLM 调用）
- 不阻塞主流对话

### 需要做的

1. **创建 `SessionNoteTaker`**（`core/memory/session_note.py`）
   - 模板结构（参考 Claude Code）：
     ```markdown
     # 会话标题
     # 当前状态
     # 任务描述
     # 涉及文件和函数
     # 工作流程
     # 错误和修正
     # 学到的知识
     # 关键结果
     # 工作日志
     ```
   - 触发条件（参考 Claude Code）：
     - 初始化：对话 token > 10,000
     - 更新：token 增长 > 5,000 **AND** 工具调用 > 3 次
     - 自然断点：token 阈值满足 AND 最后 turn 无工具调用

2. **后台执行**
   - 用 `asyncio.create_task` 在后台运行提取
   - 不阻塞主对话流
   - 提取结果写入 `.data/session_notes/{session_id}.md`

3. **压缩集成**
   - `_maybe_compact_session()` 时优先使用 Session Note 作为摘要
   - 跳过 LLM 调用 → 更快、更便宜、保留更多信息
   - 参考 Claude Code `sessionMemoryCompact.ts`

### 参考

| 项目 | 文件 | 学什么 |
|------|------|--------|
| Claude Code | `src/services/SessionMemory/sessionMemory.ts` | 后台 subagent + 触发条件 + 模板 |
| Claude Code | `src/services/compact/sessionMemoryCompact.ts` | Session Note 优先压缩 |

### 预期效果

- 对话中的关键信息被实时捕获
- 压缩时直接使用笔记，节省 LLM 调用
- 用户可查看 session 笔记了解对话摘要

---

## Phase 5：自动记忆提取与 Nudge

> 对话结束后自动提取有价值的信息到长期记忆

### 目标

- 对话结束时自动提取 facts/preferences
- 每 N 轮触发一次自省
- 去重防止重复存储

### 需要做的

1. **创建 `MemoryExtractor`**（`core/memory/extractor.py`）
   - 在 `AgentRunner.run()` 结束后调用
   - 用 LLM 从对话中提取结构化记忆：
     ```json
     {
       "facts": ["用户在开发一个 AI agent 框架"],
       "preferences": ["偏好 Python 类型注解", "喜欢简洁的错误信息"],
       "episodic": ["上次讨论了 memory 系统设计"]
     }
     ```
   - 去重：入库前用 LIKE 检查是否已有相似条目

2. **Memory Nudge 机制**
   - 在 runner 中添加轮次计数器
   - 每 N 轮（默认 5）设置自省标志
   - agent 回复后触发记忆审查

3. **Session-记忆桥接**
   - `_maybe_compact_session()` 压缩后，将 Session Note 中的关键信息提升为长期记忆
   - 建立 session_id → memory_id 的关联

4. **"Remember" 审查 skill**（可选）
   - 参考 Claude Code 的 `remember.ts`
   - 审查整个记忆景观，识别重复/过时/冲突
   - 呈现报告供用户审批

### 参考

| 项目 | 文件 | 学什么 |
|------|------|--------|
| Hermes | `conversation_loop.py` 的 Memory Nudge | 轮次计数 + 自省触发 |
| OpenAI | `sandbox/memory/manager.py` | 两阶段：per-session 提取 → 跨 session 合并 |
| Claude Code | `src/skills/bundled/remember.ts` | 记忆景观审查 + 用户审批 |
| AgentScope | `_agent.py` 的 `compress_context()` | 结构化摘要的 JSON Schema 约束 |

### 预期效果

- 对话中的有价值信息被自动保存
- 不需要用户或 agent 显式调用 memory 工具
- 记忆库随使用自动增长，且不会重复

---

## Phase 6：语义搜索（可选增强）

> 当记忆量增大后，substring matching 不够用

### 目标

- 记忆支持向量相似度搜索
- 语义匹配替代纯文本匹配

### 需要做的

1. **引入 embedding**
   - 复用现有 LLM provider 的 embedding 能力
   - 或引入轻量 embedding 模型（如 text-embedding-3-small）

2. **扩展 memories 表**
   - 添加 `embedding` 列（BLOB 类型）
   - 写入时自动生成 embedding

3. **实现向量搜索**
   - 方案 A：SQLite-vss 扩展（轻量，无需外部依赖）
   - 方案 B：FAISS / Chroma（独立向量库）
   - 方案 C：PostgreSQL + pgvector（如果未来迁移数据库）

4. **混合搜索**
   - 语义搜索 + LIKE 子串匹配并行
   - 合并结果，去重，按相关度排序

### 参考

| 项目 | 文件 | 学什么 |
|------|------|--------|
| LangGraph | `store/base/__init__.py` 的 `IndexConfig` | embedding dims + function + 字段路径 |
| LangGraph | `store/memory/__init__.py` | InMemoryStore 的余弦相似度实现 |
| LangGraph | `store/postgres/` | PostgreSQL + 向量搜索的生产级实现 |

### 预期效果

- "用户之前讨论过什么框架？" → 语义匹配到 "FlAgent 设计"
- 不需要精确关键词匹配

---

## Phase 7：上下文压缩感知记忆（高级）

> 压缩时不丢失已知信息

### 目标

- 压缩时检查已有摘要，避免重复
- Session 分裂时迁移关键记忆
- 工具结果 offload

### 需要做的

1. **压缩时检查长期记忆**
   - `_compress_context_impl()` 调用前，查询相关长期记忆
   - 压缩 prompt 中告知 LLM "用户已知以下信息，不需要重复"
   - 避免摘要中重复已存储的事实

2. **Session 分裂时迁移**
   - `_maybe_compact_session()` 压缩后，提取摘要中的关键信息
   - 自动提升为长期记忆（type="episodic"）
   - 建立 session_id → memory_id 的关联

3. **工具结果 offload**
   - 参考 AgentScope 的 Offloader 协议
   - 大工具结果持久化到 `.data/tool_results/`
   - 在 context 中保留预览 + 文件路径引用

4. **压缩后恢复**
   - 参考 Claude Code 的 post-compaction restoration
   - 重新注入最近读取的文件（最多 5 个）
   - 保留当前 plan 文件
   - 重新触发 session start hooks（恢复记忆注入等）

### 参考

| 项目 | 文件 | 学什么 |
|------|------|--------|
| Hermes | `agent/context_compressor.py` | 工具结果裁剪 + 中间摘要 + session 分裂 |
| AgentScope | `workspace/_offload_protocol.py` | Offloader 协议 |
| Claude Code | `src/services/compact/compact.ts` | 压缩后恢复（文件重注入 + hooks 重触发） |

### 预期效果

- 长对话不会丢失重要信息
- 压缩后的摘要更精炼（不包含已知信息）
- 大工具输出不会撑爆上下文

---

## 通用改进（贯穿所有 Phase）

### 去重机制

| 阶段 | 机制 |
|------|------|
| Phase 2 | MemoryTool.add 前检查相似条目 |
| Phase 5 | MemoryExtractor 提取后去重 |
| Phase 6 | 向量相似度 > 0.9 视为重复 |

### Token 感知

| 阶段 | 机制 |
|------|------|
| Phase 1 | 注入记忆时计算 token 预算 |
| Phase 5 | 提取时考虑 token 限制 |
| Phase 7 | 压缩触发改为 token 阈值（参考 AgentScope trigger_ratio） |

### 安全

| 阶段 | 机制 |
|------|------|
| Phase 1 | 记忆内容 XML 转义防止 prompt 注入（参考 Claude Code LocalMemoryRecallTool） |
| Phase 2 | MemoryTool 操作需用户确认（敏感记忆） |
| Phase 4 | Session Note 写入限速防止 token 浪费 |

### 跨平台

- 文件锁：Unix `fcntl.flock` / Windows `msvcrt.locking`（参考 Hermes）
- 路径：`pathlib.Path` 统一处理
- 编码：UTF-8 优先，多编码回退

---

## 推荐阅读顺序

| 优先级 | 读什么 | 学什么 | 对应 Phase |
|--------|--------|--------|-----------|
| ⭐⭐⭐ | Hermes `memory_tool.py` | MemoryStore 的文件锁、冻结快照、drift 检测 | Phase 2 |
| ⭐⭐⭐ | Hermes `system_prompt.py` | 记忆如何注入 system prompt | Phase 1 |
| ⭐⭐⭐ | Claude Code `findRelevantMemories.ts` | LLM 相关性选择 + 去噪 + 去重 | Phase 3 |
| ⭐⭐⭐ | Claude Code `sessionMemory.ts` | 后台自动笔记 + 触发条件 | Phase 4 |
| ⭐⭐ | Claude Code `compact.ts` | 压缩后恢复 + Session Memory 优先压缩 | Phase 7 |
| ⭐⭐ | AgentScope `_agent.py` 的 `compress_context()` | 结构化摘要 + token 触发 + 渐进降级 | Phase 7 |
| ⭐⭐ | OpenAI `memory/session.py` | Protocol 设计，后端可替换 | 架构参考 |
| ⭐⭐ | LangGraph `store/base/` | 跨线程 KV + 命名空间 + 向量搜索 | Phase 6 |
| ⭐ | Hermes `context_compressor.py` | 最完整的压缩实现（2000 行） | Phase 7 |
| ⭐ | Claude Code `remember.ts` | 记忆景观审查 | Phase 5 |
