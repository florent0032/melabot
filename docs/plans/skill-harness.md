# Skill Harness 实现方案

> Phase 1 核心项目：将 Skills 从纯元数据升级为运行时激活机制

---

## 一、现状分析

### 已有能力

FlAgent 的 Skills 系统目前有完整的元数据层：

| 能力 | 状态 | 文件 |
|------|------|------|
| SKILL.md 加载 + YAML 解析 | ✅ | `core/skills/loader.py` |
| Progressive Disclosure（系统 prompt 只注入元数据） | ✅ | `core/skills/prompt.py` |
| `view_skill` 工具（LLM 按需读取完整指令） | ✅ | `core/tools/skill_viewer.py` |
| `/slash` 命令（用户显式触发） | ✅ | `server/streaming/runner_stream.py` |
| Skills CRUD + ZIP 导入导出 | ✅ | `server/services/skill_service.py` |
| 使用统计（use_count） | ✅ | `server/services/skill_service.py` |

### 缺失能力

| 能力 | 说明 |
|------|------|
| ❌ 自动触发 | LLM 必须自己判断何时调用 `view_skill`，无主动匹配 |
| ❌ 指令注入 | 触发后 skill 指令不会自动注入对话上下文 |
| ❌ 工具绑定 | skill 声明的 `tools` 不会自动确保可用 |
| ❌ 生命周期管理 | 无 active/stale/archived 状态流转 |
| ❌ 触发模式配置 | 无法区分哪些 skill 应自动触发 vs 仅手动 |

### 当前数据流

```
用户消息 → Agent.get_system_prompt()
                ↓
         build_skills_prompt()  ← 只注入元数据（name + description + path）
                ↓
         LLM 看到 skill 列表 → 自行决定是否调用 view_skill
                ↓
         view_skill 返回完整 instructions
                ↓
         LLM 按 instructions 执行
```

**问题**: 完全依赖 LLM 自主判断，缺少确定性的激活机制。

---

## 二、设计目标

1. **触发判定** — 自动检测用户意图是否匹配某个 skill 的 `when_to_use` / `trigger`
2. **指令注入** — 触发时将 skill 完整指令注入对话上下文
3. **工具绑定** — 确保 skill 声明的 `tools` 在运行时可用
4. **生命周期** — skill 状态管理（active / stale / archived）
5. **渐进式** — 不破坏现有的 progressive disclosure 和 `/slash` 机制

---

## 三、架构设计

### 整体架构

```
用户消息
  │
  ▼
┌─────────────────────────────────────┐
│  SkillHarness                       │
│  ┌───────────────┐  ┌─────────────┐ │
│  │ TriggerMatcher │  │ Injector    │ │
│  │ (意图匹配)     │  │ (指令注入)   │ │
│  └───────┬───────┘  └──────┬──────┘ │
│          │                 │         │
│  ┌───────▼─────────────────▼──────┐ │
│  │ SkillLifecycle                  │ │
│  │ (状态管理 + 使用追踪)            │ │
│  └────────────────────────────────┘ │
└─────────────────────────────────────┘
  │
  ▼
Agent.get_system_prompt()  ← 现有流程，注入 skills metadata
  +
注入的 skill 指令（如果触发）
```

### 目标数据流

```
用户消息
  │
  ▼
TriggerMatcher.match()
  ├── Layer 1: 规则匹配（关键词，零成本）
  └── Layer 2: LLM 语义匹配（降级，仅在不确定时）
  │
  ▼ (返回 matched skills)
  │
SkillInjector.inject_as_system()
  │
  ▼ (扩展系统 prompt，追加 <active-skills> 块)
  │
Agent.run_loop()  ← LLM 收到包含完整 skill 指令的系统 prompt
  │
  ▼
SkillLifecycle.record_usage()  ← 更新使用统计
```

---

## 四、详细实现步骤

### Step 1: 扩展 Skill 数据模型

**文件**: `flagent/core/skills/skill.py`

在 `Skill` dataclass 中增加字段：

```python
@dataclass
class Skill:
    # ... 现有字段 ...

    # 新增: 生命周期状态
    status: str = "active"  # active / stale / archived

    # 新增: 触发配置
    trigger_mode: str = "manual"  # manual / auto / slash
    #   manual: 仅通过 view_skill 或 /slash 触发（默认，向后兼容）
    #   auto:   Harness 自动检测触发
    #   slash:  仅 /slash 命令触发

    # 新增: 使用统计（从 meta 中提升为一等字段）
    use_count: int = 0
    last_used_at: Optional[str] = None
    created_at: Optional[str] = None
```

**触发模式说明**:

| 模式 | 匹配方式 | 适用场景 |
|------|----------|----------|
| `manual` | 仅 `view_skill` 工具或 `/slash` | 通用工具类 skill（如 pdf、xlsx） |
| `auto` | TriggerMatcher 自动匹配 | 场景明确的 skill（如 deep-research） |
| `slash` | 仅 `/slash` 命令 | 显式调用的 skill（如 skill-creator） |

**理由**: 生命周期状态和触发模式是 Harness 的核心控制字段，不应藏在 `meta` dict 里。

---

### Step 2: 实现 TriggerMatcher — 意图匹配引擎

**新文件**: `flagent/core/skills/trigger.py`

```python
class TriggerMatcher:
    """基于规则 + LLM 的 skill 触发匹配器。"""

    def __init__(self, skills: list[Skill]):
        # 只处理 trigger_mode="auto" 的 skills
        self._skills = [s for s in skills if s.trigger_mode == "auto"]

    def match_rules(self, user_message: str) -> list[Skill]:
        """Layer 1: 快速规则匹配。

        检查 when_to_use 和 trigger 字段中的关键词是否出现在用户消息中。
        使用 CJK bigram 分词处理中文。
        返回匹配的 skills 列表（按匹配度排序）。
        """

    async def match_llm(
        self, user_message: str, llm: LLMAdapter
    ) -> list[Skill]:
        """Layer 2: LLM 语义匹配（降级）。

        仅当规则匹配返回 0 或 >2 个结果时触发。
        构造轻量 prompt 让 LLM 判断最相关的 1-2 个 skills。
        使用 agent 当前的 LLM provider，避免额外配置。
        """

    async def match(self, user_message: str, llm: LLMAdapter | None = None) -> list[Skill]:
        """主入口：先规则，不确定时降级到 LLM。"""
        matched = self.match_rules(user_message)
        if len(matched) in (1, 2):
            return matched  # 置信度高，直接返回
        if llm:
            return await self.match_llm(user_message, llm)
        return matched[:2]  # 无 LLM 时取前 2 个
```

**两层匹配策略**:

| 层级 | 方法 | 延迟 | 成本 | 触发条件 |
|------|------|------|------|----------|
| Layer 1 | 关键词匹配 | ~0ms | 零 | 始终执行 |
| Layer 2 | LLM 语义判断 | ~500ms | 1 次 LLM 调用 | Layer 1 结果不确定（0 或 >2） |

**规则匹配算法**:
1. 从 skill 的 `when_to_use` 和 `trigger` 字段提取关键词
2. 对用户消息做 CJK bigram 分词
3. 计算关键词命中率
4. 按命中率排序，返回 top-N

---

### Step 3: 实现 SkillInjector — 指令注入器

**新文件**: `flagent/core/skills/injector.py`

```python
class SkillInjector:
    """将触发的 skill 指令注入到对话上下文中。"""

    def inject_as_system(
        self, skills: list[Skill], system_prompt: str
    ) -> str:
        """将 skill 指令作为系统 prompt 扩展注入。

        在 system_prompt 末尾追加 <active-skills> 块，
        包含完整 instructions + tools 声明。
        """
        if not skills:
            return system_prompt

        active_block = "\n\n<active-skills>\n"
        for skill in skills:
            active_block += f"## Active Skill: {skill.display}\n"
            active_block += f"{skill.instructions}\n"
            if skill.tools:
                active_block += f"\nRequired tools: {', '.join(skill.tools)}\n"
            active_block += "\n"
        active_block += "</active-skills>"

        return system_prompt + active_block
```

**注入策略选择**:

| 策略 | 优点 | 缺点 | 适用场景 |
|------|------|------|----------|
| 系统 prompt 注入 | 优先级高，LLM 必须遵循 | 占用系统 prompt 空间 | **FlAgent 推荐** |
| 用户消息注入 | 保留 prompt cache | LLM 可能忽略 | Hermes 方式 |

**决策理由**: FlAgent 目前没有 prompt cache 机制，系统 prompt 注入优先级更高，确保 LLM 遵循 skill 指令。

---

### Step 4: 实现 SkillLifecycle — 生命周期管理

**新文件**: `flagent/core/skills/lifecycle.py`

```python
class SkillLifecycle:
    """Skill 生命周期状态管理。"""

    STATES = ["active", "stale", "archived"]
    STALE_AFTER_DAYS = 30
    ARCHIVE_AFTER_DAYS = 90

    def __init__(self, skills_file: Path):
        self._skills_file = skills_file

    def record_usage(self, skill_name: str) -> None:
        """记录使用，更新 last_used_at，重置 stale 计时器。"""

    def apply_transitions(self) -> dict[str, int]:
        """自动状态转换：active → stale → archived。

        遍历所有 skills，根据 last_used_at 判断是否应转换状态。
        返回 {marked_stale: N, archived: N, reactivated: N}。
        """

    def reactivate(self, skill_name: str) -> None:
        """归档 → 激活（手动恢复）。"""

    def pin(self, skill_name: str) -> None:
        """固定 skill，不参与自动转换。"""
```

**状态机**:

```
                    30天未用              90天未用
active ──────────────────→ stale ──────────────────→ archived
  ↑                                                    │
  └──────────────── 手动恢复 / 重新使用 ─────────────────┘
```

**与现有 SkillService 的关系**: `SkillLifecycle` 是 `SkillService` 的扩展，负责状态转换逻辑，持久化仍通过 `skills.json`。

---

### Step 5: 集成到 Agent 运行时

#### 5a. 修改 Agent 类

**文件**: `flagent/core/agent/agent.py`

```python
class Agent:
    def __init__(self, ...):
        ...
        # 新增: Harness 组件
        self._trigger_matcher: TriggerMatcher | None = None
        self._skill_injector: SkillInjector | None = None
        self._skill_lifecycle: SkillLifecycle | None = None
        self._active_skills: list[Skill] = []

    async def match_skills(self, user_message: str) -> list[Skill]:
        """触发匹配，返回应该激活的 skills。"""
        if not self._trigger_matcher:
            return []
        return await self._trigger_matcher.match(
            user_message, llm=self.provider
        )

    def get_system_prompt_with_active_skills(
        self, active_skills: list[Skill]
    ) -> str:
        """扩展系统 prompt，包含激活的 skill 指令。"""
        base = self._load_skills_block()  # 元数据部分
        if not self._skill_injector:
            return base
        return self._skill_injector.inject_as_system(active_skills, base)
```

#### 5b. 修改 AgentRunner

**文件**: `flagent/core/agent/runner.py`

在 `AgentRunner.run()` 的主循环中，**在 LLM 调用之前**插入 skill 匹配：

```python
# 现有代码 (runner.py ~line 257):
system_prompt = await agent.get_system_prompt()

# 新增:
active_skills = await agent.match_skills(prompt)
if active_skills:
    system_prompt = agent.get_system_prompt_with_active_skills(active_skills)
    # 记录使用
    if agent._skill_lifecycle:
        for skill in active_skills:
            agent._skill_lifecycle.record_usage(skill.name)
```

#### 5c. 修改 Agent Factory

**文件**: `flagent/server/streaming/agent_factory.py`

在 `build_agent()` 中初始化 Harness 组件：

```python
if agent._skills:
    # 现有: 注册 SkillViewerTool
    await agent.register_tool(SkillViewerTool(...))

    # 新增: 初始化 Harness
    from flagent.core.skills.trigger import TriggerMatcher
    from flagent.core.skills.injector import SkillInjector
    from flagent.core.skills.lifecycle import SkillLifecycle

    agent._trigger_matcher = TriggerMatcher(agent._skills)
    agent._skill_injector = SkillInjector()
    agent._skill_lifecycle = SkillLifecycle(skills_file=SKILLS_FILE)
```

---

### Step 6: 扩展 prompt.py — 区分元数据和激活指令

**文件**: `flagent/core/skills/prompt.py`

现有 `build_skills_prompt()` 保持不变（progressive disclosure），新增：

```python
def build_active_skills_prompt(skills: list[Skill]) -> str:
    """构建激活 skills 的完整指令块（注入系统 prompt）。

    与 build_skills_prompt 的区别：
    - build_skills_prompt: 只注入元数据（name + description + path）
    - build_active_skills_prompt: 注入完整 instructions + tools 声明
    """
    if not skills:
        return ""

    lines = ["<active-skills>"]
    for skill in skills:
        lines.append(f"## Active Skill: {skill.display}")
        lines.append(skill.instructions)
        if skill.tools:
            lines.append(f"\nRequired tools: {', '.join(skill.tools)}")
        lines.append("")
    lines.append("</active-skills>")
    return "\n".join(lines)
```

---

### Step 7: 前端适配

**文件**: `dashboard/flagent/lib/types.ts`

在 `SkillDTO` 中增加字段：

```typescript
interface SkillDTO {
  // ... 现有字段 ...
  trigger_mode: "manual" | "auto" | "slash";  // 新增
  status: "active" | "stale" | "archived";     // 新增
  use_count: number;                            // 新增
  last_used_at: string | null;                  // 新增
}
```

**文件**: `dashboard/flagent/app/(dashboard)/advanced/page.tsx`

在 Skills 管理面板中增加：
- `trigger_mode` 选择器（manual / auto / slash）
- 生命周期状态显示（active / stale / archived 标签）
- 使用统计展示（use_count, last_used_at）

---

## 五、文件变更清单

| 文件 | 操作 | 说明 |
|------|------|------|
| `flagent/core/skills/skill.py` | 修改 | 增加 `trigger_mode`, `status`, 使用统计字段 |
| `flagent/core/skills/trigger.py` | **新建** | TriggerMatcher 意图匹配引擎 |
| `flagent/core/skills/injector.py` | **新建** | SkillInjector 指令注入器 |
| `flagent/core/skills/lifecycle.py` | **新建** | SkillLifecycle 生命周期管理 |
| `flagent/core/skills/prompt.py` | 修改 | 新增 `build_active_skills_prompt()` |
| `flagent/core/skills/__init__.py` | 修改 | 导出新模块 |
| `flagent/core/agent/agent.py` | 修改 | 添加 Harness 组件和 `match_skills()` |
| `flagent/core/agent/runner.py` | 修改 | 在主循环中集成 skill 匹配 |
| `flagent/server/streaming/agent_factory.py` | 修改 | 初始化 Harness 组件 |
| `flagent/server/services/skill_service.py` | 修改 | 支持新字段持久化 |
| `flagent/server/schemas/` | 修改 | DTO 增加新字段 |
| `dashboard/flagent/lib/types.ts` | 修改 | 前端类型增加新字段 |
| `dashboard/flagent/app/(dashboard)/advanced/page.tsx` | 修改 | UI 增加触发模式和状态管理 |

---

## 六、验证方案

### 单元测试

1. `tests/skills/test_trigger.py`
   - 规则匹配：中文关键词命中、英文关键词命中、多 skill 匹配排序
   - LLM 匹配：mock LLM 返回、降级逻辑
   - 边界：空消息、无 auto skill、所有 skill 都是 manual

2. `tests/skills/test_lifecycle.py`
   - 状态转换：active → stale → archived
   - 使用记录：record_usage 重置计时器
   - 固定：pinned skill 不参与转换
   - 手动恢复：archived → active

3. `tests/skills/test_injector.py`
   - 系统 prompt 注入：验证 `<active-skills>` 块格式
   - 空列表：无 skill 时不修改 prompt
   - 多 skill：验证所有 skill 都被注入

### 集成测试

1. 创建一个 `trigger_mode: auto` 的 skill（如 deep-research）
2. 发送"帮我深度调研一下 LangGraph 的架构"
3. 验证: skill 指令被自动注入系统 prompt
4. 验证: LLM 按照 skill 流程执行（使用 kb_search 等工具）

### 手动测试

1. `/deep-research LangGraph 架构` — 斜杠命令仍然正常
2. `view_skill("deep-research")` — 工具仍然正常
3. 发送匹配消息 — 自动触发正常
4. 发送不匹配消息 — 不触发，行为与之前一致

---

## 七、渐进式实施顺序

```
Step 1: 扩展 Skill 数据模型
   │
   ▼
Step 2: TriggerMatcher（先做规则匹配，LLM 匹配后加）
   │
   ▼
Step 3: SkillInjector
   │
   ▼
Step 6: build_active_skills_prompt()
   │
   ▼
Step 5: Agent/Runner 集成
   │
   ▼
Step 4: SkillLifecycle（可后加，不影响核心流程）
   │
   ▼
Step 7: 前端适配
```

**建议**: Step 1-3 + 5 + 6 是最小可用版本（MVP），Step 4 和 Step 7 可以在 MVP 验证后再加。
