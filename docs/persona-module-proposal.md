# FlAgent 角色（人格 / Persona）模块设计方案

> 状态：**待你审定**。本文档只是方案，未改动任何业务代码。
> 你确认范围后，我再分步实现。

---

## 0. 背景：你提的两个诉求

1. 不再要 "预设角色就是 FlAgent" 这种写死的设定 —— 即当前
   `agent_factory.py` 里那句硬编码：
   ```python
   DEFAULT_SYSTEM_PROMPT = "你是 FlAgent，一个可爱、热心又靠谱的智能助手。回答简洁、友好。"
   ```
2. 给 AI 增加 "人格"，参考 AstrBot / hermes-agent 的设计，前端加一个
   **角色模块**，最终把人格内容接到 **system prompt** 里。

---

## 1. 两个参考项目怎么做的（提炼）

### AstrBot —— "面向产品" 的人格系统（最贴合你的需求）

人格是一等公民，存在 DB 里，有完整 CRUD + 仪表盘管理页。

一个 persona 的字段：

| 字段 | 含义 |
|------|------|
| `persona_id` / `name` | 唯一标识 / 名字 |
| `system_prompt` | **核心**：人格的系统提示词 |
| `begin_dialogs` | 预设开场对白（user/assistant 成对，注入到上下文最前面） |
| `tools` | 工具白名单：`null`=全部 / `[]`=禁用 / 列表=白名单 |
| `custom_error_message` | 出错时的自定义回复 |
| `avatar` / 排序 / 文件夹 | UI 组织用 |

**绑定与优先级**（从强到弱）：
```
会话级强制 > 单个会话绑定的 persona > 全局默认 persona > 内置 default
```
- persona 绑在 **会话（conversation）** 上：每个会话可换不同人格。
- 注入方式：`req.system_prompt += "\n# Persona Instructions\n\n" + persona.prompt`
  （**追加**，不是覆盖），开场白则 prepend 到上下文。

### hermes-agent —— "面向工程" 的人格系统

- **SOUL.md**：一份持久的 markdown 身份文件，是 system prompt 的第 1 块。
- **personalities**：`config.yaml` 里的命名预设（字符串或 `{system_prompt, tone, style}`），
  通过 `/personality <name>` 临时切换，是会话级覆盖层。
- 系统提示词是 **三层拼接**：`stable（身份/工具引导）` + `context` + `volatile（记忆/时间戳）`。

**对 FlAgent 的启发**：人格不必是"替换整个 system prompt"，
更稳妥的是 **"基础提示词 + 人格段"** 的叠加（AstrBot 的做法），
这样工具引导、安全约束等基础内容不会被人格覆盖掉。

---

## 2. FlAgent 现状：架构师已经埋好了坑

好消息——你的代码里已经有两个**预留但未接线**的字段：

- `SessionDTO.personaId`（`schemas/session.py:72`）—— 已存在，但 create/绑定逻辑没用它。
- `ChatRequest.agentProfileId`（`schemas/chat.py`）—— 预留多 agent。
- `UserPreferences.systemPrompt`（`schemas/user.py:17`）—— 已有，但没接到聊天。

system prompt 的现有链路（已确认）：
```
ChatRequest.systemPrompt
  → build_agent(): instruction = req.systemPrompt or DEFAULT_SYSTEM_PROMPT   # agent_factory.py:121
  → Agent.base_system_prompt
  → runner.run(): construct_system_message(...) 放在 conversation 最前
```
**结论**：只要让 persona 解析出的提示词进入 `req.systemPrompt`，全链路自然生效。

---

## 3. 推荐方案（取 AstrBot 的产品形态 + 适配 FlAgent 体量）

### 3.1 数据模型（精简版，先不做文件夹/排序）

新建 SQLite 表 `personas`：

```sql
CREATE TABLE IF NOT EXISTS personas (
    id            TEXT PRIMARY KEY,
    user_key      TEXT NOT NULL,        -- 归属用户（default 账户也算）
    name          TEXT NOT NULL,        -- 角色名，如 "暴躁技术专家"
    emoji         TEXT DEFAULT '🎭',    -- 头像/标识（轻量，先用 emoji）
    description   TEXT DEFAULT '',      -- 一句话简介（卡片展示）
    system_prompt TEXT NOT NULL,        -- 核心：人格提示词
    begin_message TEXT DEFAULT '',      -- 可选：开场白（单条 assistant）
    is_default    INTEGER DEFAULT 0,    -- 是否为该用户默认角色
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    UNIQUE(user_key, name)
);
```

> 相比 AstrBot 砍掉的：folder/sort、tools 白名单、custom_error_message、
> begin_dialogs 多轮。这些可以二期再加（见 §6）。

### 3.2 注入策略（关键决策点，需你拍板，见 §5）

推荐 **叠加模式**（学 AstrBot）：

```python
# build_agent 里
base = req.systemPrompt or DEFAULT_SYSTEM_PROMPT     # 基础
if persona_prompt:
    instruction = base + "\n\n# 角色设定\n\n" + persona_prompt
else:
    instruction = base
```

### 3.3 解析优先级（学 AstrBot 的级联）

```
1. req.systemPrompt 显式传入       （最高，调试/高级用法）
2. 当前会话绑定的 personaId        （session.personaId）
3. 用户「我的」里的 defaultPersona （UserPreferences.defaultPersona）
4. 内置 DEFAULT_SYSTEM_PROMPT      （兜底，保持现状）
```
解析点放在 `runner_stream.py`（紧挨着你刚加的"默认模型解析"那段）。

---

## 4. 落地改动清单（确认后我来做）

### 后端（Python / FastAPI）
1. `schemas/persona.py`（新）：`PersonaDTO` / `PersonaUpsert`。
2. `schemas/user.py`：`UserPreferences` 加 `defaultPersona: Optional[str]`。
3. `schemas/chat.py`：`ChatRequest` 加 `personaId: Optional[str]`（会话切角色用）。
4. `services/persona_service.py`（新）：建表 + CRUD（仿 `user_service` 模式）。
5. `routers/personas.py`（新）：`GET/POST/PUT/DELETE /api/personas`，在 `app.py` 注册。
6. `streaming/runner_stream.py`：按 §3.3 解析 persona → 写入 `req.systemPrompt`/传给 build_agent。
7. `streaming/agent_factory.py`：改成 §3.2 的叠加注入。
8.（可选）`session_service.create()` 接收 `personaId` 并存到会话元数据。

### 前端（Next.js / React）
9. `lib/types.ts`：加 `PersonaDTO`/`PersonaUpsert`；`UserPreferences` 加 `defaultPersona`。
10. `lib/api.ts`：加 `personas / createPersona / updatePersona / deletePersona`。
11. `components/sidebar.tsx`：导航加一项 `{ href: "/personas", label: "角色", emoji: "🎭" }`。
12. `app/(dashboard)/personas/page.tsx`（新）：角色列表 + 卡片 + 新建/编辑弹窗（仿 profile/advanced 页风格）。
13. `app/(dashboard)/profile/page.tsx`：加"默认角色"下拉（和默认模型并列）。
14.（可选）`components/chat/chat-view.tsx`：顶栏在模型选择器旁加一个"角色选择器"，
    切换即把 `personaId` 随消息发送（仿你刚加的 model pick 逻辑）。

> 工作量预估：后端 6 个文件 + 前端 5~6 个文件。可分两批交付：
> **批一**=后端 + 角色管理页 + 默认角色；**批二**=聊天界面内切换角色。

---

## 5. 需要你拍板的决策点

1. **注入是"叠加"还是"替换"？**
   - 叠加（推荐）：基础提示词 + 人格段，安全/工具引导不丢。
   - 替换：人格 = 整个 system prompt，更纯粹但容易把基础约束写漏。

2. **角色归属？**
   - 每个用户私有（表里带 `user_key`，推荐）。
   - 还是全局共享一套（更简单，但多人会互相影响）。

3. **绑定粒度？**
   - A. 只做"全局默认角色"（最简单，放「我的」里选）。
   - B. 默认角色 + 聊天界面可临时切换（= 批二，体验最好）。
   - C. 角色绑死在会话上、可持久（最接近 AstrBot，改动最大）。

4. **是否保留 `begin_message` 开场白**？（轻量，可留可砍）

5. **二期字段是否现在就预留**？（tools 白名单 / 多轮开场白 / 文件夹分组）

---

## 6. 二期可扩展（先不做，留接口）

- 每个角色绑定 **工具白名单**（AstrBot 有，配合你现有的 tools 体系）。
- 角色绑定 **MCP servers / 知识库 / 默认模型**（"一个角色一套配置"）。
- 开场白多轮（begin_dialogs）。
- 角色分组 / 排序 / 导入导出（分享人格卡）。
- 内置几个出厂角色模板（如 AstrBot 的 detective 等）供一键复制。

---

## 7. 关于"去掉 FlAgent 写死人设"

`DEFAULT_SYSTEM_PROMPT` 建议**保留但降级为兜底**：当用户没有任何角色/默认角色时
仍有个体面的默认表现。真正的"去 FlAgent 化"通过：用户建自己的角色 + 设为默认 即可。
如果你想更彻底，也可以把这句默认改成中性的
`"你是一个有帮助的智能助手。"`，把"FlAgent 人设"变成一个**可删的出厂角色**。
