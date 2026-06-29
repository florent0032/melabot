# FlAgent 控制台文档

FlAgent 是一个「可爱又能打」的 Agent 控制台：在已有的 `flagent.core`（adapter / MCP / ReAct loop / tool calling / session / memory）之上，新增了一个 **FastAPI 后端** 与一个 **Next.js 前端**，提供聊天、用量、供应商、技能、记忆、知识库、插件、平台接入与用户管理等模块。

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [architecture.md](./architecture.md) | 总览架构、目录结构、数据流 |
| [backend-api.md](./backend-api.md) | 全部 REST / SSE 端点与示例 |
| [data-model.md](./data-model.md) | 前向兼容数据结构与能力矩阵 |
| [streaming-protocol.md](./streaming-protocol.md) | SSE 流式事件类型与聊天状态机 |
| [frontend.md](./frontend.md) | 前端目录、页面、设计风格 |
| [deployment.md](./deployment.md) | docker-compose 一键部署、环境变量、本地开发 |
| [roadmap.md](./roadmap.md) | 各占位模块与后续补全计划 |

## 设计目标

1. **不破坏 core**：后端是一层薄封装，`flagent/core` 基本零改动。
2. **前向兼容**：所有数据结构按「超集」设计，未实现的能力（multi-agent / 多模态 / 事件总线 / 插件 / 平台接入 / handoff / harness）在 API 与 UI 中先留好位置，后端补齐后前端无需大改。
3. **可爱有生命力**：前端采用草莓粉 + 葡萄紫 + 薄荷绿的柔和配色、圆角、吉祥物 **FlBee**、微动效，避免死板的「通用 AI」风格。

## 三分钟跑起来

```bash
# 后端
cd FlAgent
pip install -r requirements.txt
uvicorn flagent.server.app:app --reload --port 8000
# 打开 http://localhost:8000/docs 查看 API

# 前端
cd dashboard/flagent
npm install
npm run dev
# 打开 http://localhost:3000
```

或一键 Docker：

```bash
cd FlAgent
docker compose up -d
```

> 模型供应商的 apiKey / baseUrl 既可写在 `.env`（沿用 core 的环境变量），也可在前端「供应商」页直接编辑（写入 `.config/providers.json`）。
