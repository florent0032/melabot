# 后端 API 参考

基址默认 `http://localhost:8000`。除注册/登录外，建议带 `Authorization: Bearer <token>`（本地匿名模式可省略，回落 `default` 用户）。

列表统一返回 `{ items, total, page, pageSize }`，写操作返回 `{ ok, data, message }`。

## Meta / 健康

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 存活探针 |
| GET | `/api/meta` | 名称/版本/能力矩阵 |
| GET | `/api/meta/capabilities` | 能力开关（前端据此显示「实现中」）|

## 鉴权 Auth

| 方法 | 路径 | Body |
| --- | --- | --- |
| POST | `/api/auth/register` | `{username, password, displayName?}` → `{accessToken, user}` |
| POST | `/api/auth/login` | `{username, password}` → `{accessToken, user}` |
| GET | `/api/auth/me` | → `UserPublic` |
| PATCH | `/api/auth/me` | `{displayName?, avatar?, preferences?}` |

```bash
curl -X POST localhost:8000/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"default","password":"whatever"}'
```

## 供应商 Providers

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/providers` | 列出供应商（apiKey 脱敏）|
| GET | `/api/providers/models?only_enabled=true` | 扁平的「供应商:模型」引用，给选择器用 |
| GET | `/api/providers/{id}` | 单个供应商 |
| PUT | `/api/providers/{id}` | 新增/更新：`{name?, baseUrl?, apiKey?, enabled?, icon?}` |
| DELETE | `/api/providers/{id}` | 删除 |
| PUT | `/api/providers/{id}/models/{modelId}` | 新增/更新模型 |
| DELETE | `/api/providers/{id}/models/{modelId}` | 删除模型 |
| POST | `/api/providers/{id}/health?model=` | 健康检查 → `ProviderHealth` |

```bash
# 一键健康检查
curl -X POST localhost:8000/api/providers/zhipu/health
# → {"providerId":"zhipu","healthy":1,"total":1,"results":[{"model":"glm-4.5-air","success":true,"latencyMs":412.3}]}
```

## 会话 Sessions

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/sessions?include_archived=false` | 会话列表 |
| POST | `/api/sessions` | `{title?, provider?, model?}` |
| GET | `/api/sessions/{id}` | 会话元数据 |
| GET | `/api/sessions/{id}/messages` | 历史消息（`MessageDTO[]`）|
| PATCH | `/api/sessions/{id}` | `{title}` 重命名 |
| POST | `/api/sessions/{id}/archive?archived=true` | 归档 |
| DELETE | `/api/sessions/{id}` | 删除 |

## 聊天 Chat（SSE）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/chat` | 返回 `text/event-stream`，详见 [streaming-protocol.md](./streaming-protocol.md) |

请求体 `ChatRequest`：

```json
{
  "message": "你好",
  "sessionId": null,
  "provider": "zhipu",
  "model": "glm-4.5-air",
  "systemPrompt": null,
  "mcpServers": ["playwright"],
  "temperature": 0.7,
  "maxTurns": 20,
  "stream": true
}
```

`provider`/`model` 省略时取第一个 enabled 模型；`sessionId` 省略时自动新建会话。

## 用量 Usage

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/usage/summary?days=30` | 汇总 + 按 provider×model 聚合 + 日序列 |
| GET | `/api/usage/events?limit=100&offset=0` | 原始用量事件 |

## 工具 / MCP

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/tools` | 内置工具 + 已连接 MCP 工具 |
| GET | `/api/mcp/servers` | MCP 服务器列表（含状态）|
| PUT | `/api/mcp/servers/{name}` | 新增/更新 |
| DELETE | `/api/mcp/servers/{name}` | 删除 |
| POST | `/api/mcp/servers/{name}/toggle?disabled=` | 启停 |
| POST | `/api/mcp/connect` | 连接/刷新所有未禁用服务器并返回状态 |

## 技能 / 记忆 / 知识库 / 插件 / 平台

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET / POST | `/api/skills` | 列表 / 新建 |
| POST | `/api/skills/{id}/toggle?enabled=` | 启停 |
| PUT / DELETE | `/api/skills/{id}` | 更新 / 删除 |
| GET / POST | `/api/memory` | 列表（`?q=`）/ 新建 |
| PUT / DELETE | `/api/memory/{id}` | 更新 / 删除 |
| GET / POST | `/api/kb` | 知识库列表 / 新建 |
| POST | `/api/kb/{name}/docs` | 加文本（自动切块入 FTS5）|
| GET | `/api/kb/{name}/search?q=` | 检索 |
| DELETE | `/api/kb/{name}` | 删除 |
| GET | `/api/plugins` | 插件目录（前向兼容）|
| POST | `/api/plugins/{id}/toggle?enabled=` | 启停 |
| GET | `/api/platforms` | 接入平台目录（前向兼容）|
| PUT | `/api/platforms/{id}` | 更新配置 |

> 完整可交互文档见运行后的 Swagger：`http://localhost:8000/docs`。
