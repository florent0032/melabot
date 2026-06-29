# 架构总览

## 分层

```
┌─────────────────────────────────────────────────────────────┐
│  前端  Next.js 16 / React 19 / Tailwind v4 / shadcn          │
│  dashboard/flagent                                           │
│   ├─ /chat        聊天（SSE 流式 + 状态指示）                  │
│   ├─ /usage       用量（供应商 × 模型）                        │
│   ├─ /providers   供应商与模型配置 + 健康检查                  │
│   ├─ /advanced    技能 / MCP / 记忆 / 知识库 / 插件 / 平台     │
│   ├─ /profile     用户信息与偏好                              │
│   └─ /login       登录 / 注册                                 │
└───────────────────────────┬─────────────────────────────────┘
                            │  REST + SSE（JWT Bearer）
┌───────────────────────────┴─────────────────────────────────┐
│  后端  FastAPI   flagent/server                              │
│   routers/ ── 各模块 HTTP/SSE 端点                            │
│   services/ ─ provider_registry / usage / session /          │
│               mcp / kb / skill / memory / plugin / platform  │
│   streaming/ ─ llm_stream（OpenAI stream=True）              │
│                runner_stream（服务端 ReAct 流式循环）         │
│   schemas/ ── 前向兼容 Pydantic DTO                          │
└───────────────────────────┬─────────────────────────────────┘
                            │  直接函数调用（不改 core）
┌───────────────────────────┴─────────────────────────────────┐
│  内核  flagent/core                                          │
│   llm/（adapter + factory）  agent/（runner + run_loop）      │
│   tools/（registry + executor + mcp）  memory/（session）     │
│   context/（压缩）  configs/（schemas + paths）               │
└─────────────────────────────────────────────────────────────┘
```

## 数据存储

| 数据 | 位置 | 说明 |
| --- | --- | --- |
| 会话 / 消息 | `.data/flagent.db`（SQLite）| 由 core 的 `SessionManager` 管理 |
| 用量事件 | `.data/flagent.db` 表 `usage_events` | 每次 LLM 调用一条，按 provider×model 聚合 |
| 用户 | `.data/flagent.db` 表 `users` | 含偏好（JSON） |
| 长期记忆 | `.data/flagent.db` 表 `memories` | 前向兼容（后续可换向量库） |
| 供应商配置 | `.config/providers.json` | 前端可编辑 |
| MCP 配置 | `.config/mcp_servers.json` | 与 core 共用 |
| 技能 / 插件 / 平台 | `.config/skills.json` 等 | 前向兼容 |
| 知识库 | `.data/kb/<name>/kb.db` | SQLite FTS5（trigram 兜底）|

> 路径在 `flagent/server/config.py` 统一定义，可用环境变量 `FLAGENT_CONFIG_DIR` / `FLAGENT_DATA_DIR` 覆盖。

## 关键设计：服务端流式 ReAct

core 的 `AgentRunner.run` 是**非流式**的（一次返回整段对话）。为支持「生成中 / 思考中 / 调用工具中 / 重新连接中」的实时体验，后端在 `streaming/runner_stream.py` 中**在服务端复刻了一遍 ReAct 循环**：

1. 用 `provider_registry` 解析出 base_url / api_key；
2. `llm_stream.stream_openai_chat()` 以 `stream=True` 调模型，逐 token 产出 `text_delta`，并累积 tool_calls；
3. 有工具调用则复用 core 的 `ToolExecutor` 执行，产出 `tool_call` / `tool_result` 事件；
4. 复用 core 的 `SessionManager` / 消息构造函数增量落库；
5. 网络异常时产出 `reconnecting` 事件并重试。

**core 完全不改**——这里仅用一个最小的 `_AgentShim` 满足 `ToolExecutor` 对 `agent.tool_registry` 的依赖。

## 鉴权

- `POST /api/auth/register|login` 用 PBKDF2 校验密码、签发 JWT（PyJWT）。
- 依赖 `current_user` 从 `Authorization: Bearer` 解析 `user_key`；
- 本地模式 `FLAGENT_ALLOW_ANONYMOUS=true` 时无 token 回落到 `default` 账户，开箱即用；
- 所有会话与用量按 `user_key` 隔离，天然兼容 core 的 `user_key="default"`。
