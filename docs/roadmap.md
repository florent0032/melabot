# Roadmap：占位模块与补全计划

下列模块已在 API / UI 留好前向兼容的位置（能力矩阵中标 ❌/⚙️），后端补齐后前端基本无需改动。

## 1. Multi-agent 编排 / handoff / lifecycle
- **现状**：`ChatRequest.agentProfileId`、`StreamEvent.agentId/handoff/agent_switch`、`MessageDTO.agentId` 已就位。
- **补全**：在 `streaming/runner_stream.py` 引入多 agent 调度；新增 `AgentProfile` CRUD 与 `/api/agents`；handoff 时发 `handoff`/`agent_switch` 事件。前端消息气泡按 `agentId` 着色/标注即可。

## 2. 多模态输入 / 输出
- **现状**：`MessageBlock` 已含 `image`/`audio`，`ModelConfig.capabilities` 含 `vision`/`audio`。
- **补全**：聊天请求支持附件上传；`llm_stream` 透传多模态 content；前端输入区加图片/音频上传按钮，气泡渲染 image/audio block。

## 3. 事件总线 EventBus
- **现状**：能力位 `eventBus:false`；插件目录里有「定时任务」占位。
- **补全**：core 增加事件发布/订阅；后端用 WebSocket 或 SSE 推送系统事件；前端加事件流面板。

## 4. 插件系统
- **现状**：`/api/plugins` 返回静态目录 + 启停开关（`.config/plugins.json`），`status:planned`。
- **补全**：定义插件清单格式与加载器；启用后把插件工具注册进 `ToolRegistry`；`status` 改 `active`。

## 5. 复杂工具 / Skill / Harness
- **现状**：`/api/skills` 已支持 CRUD（`.config/skills.json`），但 skill 仅作元数据，未参与运行。
- **补全**：实现 skill harness（触发判定 + 指令注入 + 工具集绑定）；运行期把 enabled skill 注入 system prompt 或作为子流程；`status` 改 `ready→active`。

## 6. 平台接入
- **现状**：`/api/platforms` 返回 QQ/微信/Telegram/Slack/Discord/飞书/Webhook 占位，可存配置。
- **补全**：每个平台实现 adapter（收发消息 → 调 chat → 回发）；`connected/status` 反映真实在线态。

## 7. 长期记忆增强
- **现状**：`memories` 表 + 关键词检索。
- **补全**：接入向量化与语义检索；运行期自动召回相关记忆注入上下文；记忆类型/重要度参与排序。

## 8. 用量计费精化
- **现状**：`ModelConfig.pricing` 已存在，summary 估算花费。
- **补全**：补全各模型真实单价；区分缓存命中价；导出报表。

---

### 约定
- 新能力上线时，把 `Capabilities` 对应位改 `true`，前端「实现中」徽标会自动消失。
- 新字段一律加在 DTO 的可选字段或 `meta`/`extra` 里，避免破坏旧客户端。
