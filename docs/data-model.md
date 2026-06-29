# 数据模型与前向兼容

为防后期大改，所有 DTO 按「超集」设计：未实现的能力先留字段/类型，后端补齐后前端无需改动。Pydantic 定义在 `flagent/server/schemas/`，TypeScript 镜像在 `dashboard/flagent/lib/types.ts`。

## 能力矩阵 `Capabilities`

`GET /api/meta/capabilities` 返回。前端据此把未实现模块显示为「实现中」徽标而非报错。

| 字段 | 当前 | 含义 |
| --- | --- | --- |
| chat / streaming / sessions | ✅ | 聊天与流式 |
| tools / mcp / knowledgeBase | ✅ | 工具、MCP、知识库 |
| usage / providers / auth | ✅ | 用量、供应商、鉴权 |
| memory | ✅(基础) | 长期记忆 CRUD（未接向量检索）|
| skills | ⚙️ | 技能 CRUD（未接 harness 执行）|
| plugins / platforms | ⚙️ | 目录与开关（未接真实运行）|
| multiAgent / handoff / lifecycle | ❌ | 多 agent 编排 |
| multimodalInput / multimodalOutput | ❌ | 多模态 |
| eventBus / harness | ❌ | 事件总线 / harness |

## 多模态消息块（超集）

`MessageDTO.blocks` 是一个判别联合，当前只产出 `text` / `tool_use` / `tool_result`，但类型已覆盖未来：

```ts
type MessageBlock =
  | { type: "text"; text }
  | { type: "thinking"; text }              // 预留：思维链
  | { type: "image"; url?; data?; mediaType? } // 预留：多模态输入/输出
  | { type: "audio"; url?; mediaType? }      // 预留
  | { type: "tool_use"; id; name; input }
  | { type: "tool_result"; name; toolCallId; content; isError }
```

前端 `message-bubble.tsx` 按「存在哪些 block 就渲染哪些」，新增 block 类型不会破坏旧消息。

## 供应商 / 模型（富 schema）

`ProviderConfig` / `ModelConfig` 预留了多模态与计费字段：

```ts
interface ModelConfig {
  id; name; enabled
  contextWindow?; maxOutputTokens?
  capabilities: string[]   // ["text","tools","vision","audio","reasoning"]
  pricing: { input; output; currency; unit }  // 每百万 token，用于用量花费估算
  tags: string[]
}
```

- apiKey 优先级：内联 `apiKey` > 环境变量 `apiKeyEnv`；对外一律脱敏成 `"***"`。
- 新增供应商无需改 core：运行期用 `DynamicOpenAIAdapter` 动态构建（见 `services/provider_registry.py`）。

## 多 agent 预留

- `ChatRequest.agentProfileId`、`StreamEvent.agentId`、`MessageDTO.agentId` 已就位；
- `StreamEvent` 的 `handoff` / `agent_switch` 类型已定义；
- 单 agent 时 `agentId` 恒为同一个值，多 agent 实现后即可区分。

## 统一响应

```ts
interface ListResponse<T> { items: T[]; total; page; pageSize }
interface OkResponse<T> { ok: boolean; data?: T; message?: string }
```

## 高级模块 DTO

`SkillDTO` / `MemoryDTO` / `KBDTO` / `PluginDTO` / `PlatformDTO` 均带 `status`（`ready|planned|active|…`）与 `meta: Record<string, unknown>` 兜底字段，便于后续扩展而不破坏接口。
