<div align="center">

# 🍈 Melabot

**AI Agent Platform powered by FlAgent**

*一个基于 FlAgent 框架的智能 Agent 平台，支持多模型对话、长期记忆、知识库、MCP 工具集成*

[![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Next.js](https://img.shields.io/badge/Next.js-16-000000?logo=next.js&logoColor=white)](https://nextjs.org/)
[![License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

</div>

---

## ✨ 特性

- 🤖 **多模型支持** — OpenAI / Gemini / 智谱 / 阿里百炼 / 腾讯云 等
- 🧠 **三层记忆系统** — 短期记忆（上下文压缩）→ 会话记忆（Session 持久化）→ 长期记忆（用户级 CRUD）
- 📝 **Session Note** — 后台自动提取会话笔记，结构化存储
- 🔧 **MCP 工具集成** — 支持 Stdio / HTTP / SSE 三种传输方式
- 📚 **知识库管理** — 内置知识库创建、检索、管理
- 📊 **语料库检索** — SQLite FTS5 trigram 全文检索，专为中日文优化
- 🔐 **用户认证** — JWT 认证 + 匿名访问模式
- 🐳 **Docker 部署** — 一键 docker-compose 启动

## 📁 项目结构

```
melabot/
├── flagent/                    # FlAgent 核心框架
│   ├── core/
│   │   ├── agent/              # Agent 运行时（runner、run_loop、agent）
│   │   ├── context/            # 上下文压缩（渐进降级管线）
│   │   ├── memory/             # 记忆系统（session、retriever、session_note）
│   │   ├── tools/              # 工具系统（shell、file、memory、mcp）
│   │   ├── llm/                # LLM 适配层
│   │   └── configs/            # 配置和数据模型
│   └── server/                 # FastAPI 服务层
│       ├── app.py              # 应用入口
│       ├── routers/            # API 路由
│       ├── services/           # 业务服务
│       └── streaming/          # SSE 流式响应
├── dashboard/flagent/          # Next.js 前端
├── deploy/                     # Docker 部署配置
├── docs/                       # 项目文档
├── docker-compose.yml          # Docker Compose 编排
├── pyproject.toml              # Python 项目配置
└── requirements.txt            # Python 依赖
```

## 🚀 快速开始

### 前置条件

- Python 3.10+
- Node.js 18+（前端开发需要）
- 至少一个 LLM API Key

### 1. 克隆项目

```bash
git clone https://github.com/florent0032/melabot.git
cd melabot
```

### 2. 创建虚拟环境并安装依赖

```bash
# 创建虚拟环境
python3 -m venv venv

# 激活虚拟环境
source venv/bin/activate    # Linux / macOS
# venv\Scripts\activate     # Windows (CMD)
# venv\Scripts\Activate.ps1 # Windows (PowerShell)

# 安装后端依赖
pip install -r requirements.txt

# 安装前端依赖
cd dashboard/flagent && npm install && cd ../..
```

### 3. 配置环境变量

在项目根目录创建 `.env` 文件，配置至少一个 LLM 提供商：

```bash
# OpenAI 兼容接口（必选其一）
VAPI_LLM_API_KEY=sk-your-key
VAPI_LLM_BASE_URL=https://api.openai.com/v1

# 或者使用其他提供商
# ZHIPU_API_KEY=your-key
# GOOGLE_STUDIO_LLM_API_KEY=your-key
# BAILIAN_LLM_API_KEY=your-key
```

### 4. 一键启动

```bash
# Linux / macOS
./start.sh

# Windows (CMD)
start.bat

# 生产模式（跳过依赖安装）
./start.sh --prod
```

脚本会自动：
1. 检测并激活 `venv` 虚拟环境
2. 安装后端和前端依赖（开发模式）
3. 启动后端 (http://localhost:8000) 和前端 (http://localhost:3000)

按 `Ctrl+C` 停止所有服务。

### 手动启动（分步运行）

如果需要分别控制前后端：

```bash
# 终端 1：启动后端
source venv/bin/activate
uvicorn flagent.server.app:app --reload --host 0.0.0.0 --port 8000

# 终端 2：启动前端
cd dashboard/flagent
npm run dev
```

## 🐳 Docker 部署

### 一键启动

```bash
# 构建并启动所有服务
docker-compose up -d --build

# 查看日志
docker-compose logs -f

# 停止服务
docker-compose down
```

### 服务访问

| 服务 | 地址 | 说明 |
|------|------|------|
| 前端 | http://localhost:3000 | Next.js 应用 |
| 后端 API | http://localhost:8000 | FastAPI 服务 |
| API 文档 | http://localhost:8000/docs | Swagger UI |

### 自定义配置

通过 `.env` 文件或环境变量覆盖默认配置：

```bash
# .env
FLAGENT_JWT_SECRET=your-production-secret    # 生产环境必须修改
FLAGENT_ALLOW_ANONYMOUS=false                # 生产环境建议关闭匿名
NEXT_PUBLIC_API_BASE=https://your-api.com    # 部署到服务器时修改
```

### 数据持久化

Docker 部署会自动挂载以下目录：

- `./.config` → `/app/.config`（配置文件）
- `./.data` → `/app/.data`（数据文件：会话、记忆、知识库等）

## ⚙️ 环境变量参考

| 变量名 | 必填 | 说明 |
|--------|------|------|
| `VAPI_LLM_API_KEY` | ⚡ 是* | OpenAI 兼容接口的 API Key |
| `VAPI_LLM_BASE_URL` | ⚡ 是* | OpenAI 兼容接口的 Base URL |
| `ZHIPU_API_KEY` | 否 | 智谱 AI API Key |
| `GOOGLE_STUDIO_LLM_API_KEY` | 否 | Google Gemini API Key |
| `BAILIAN_LLM_API_KEY` | 否 | 阿里百炼 API Key |
| `BAILIAN_LLM_BASE_URL` | 否 | 阿里百炼 Base URL |
| `FLAGENT_JWT_SECRET` | 否 | JWT 密钥（生产环境必须修改） |
| `FLAGENT_ALLOW_ANONYMOUS` | 否 | 是否允许匿名访问（默认 true） |
| `FLAGENT_CORS_ORIGINS` | 否 | CORS 允许的来源（默认 localhost:3000） |
| `FLAGENT_CONFIG_DIR` | 否 | 配置目录（默认 .config） |
| `FLAGENT_DATA_DIR` | 否 | 数据目录（默认 .data） |

> *至少需要配置一个 LLM 提供商的 API Key

## 📖 文档

| 文档 | 说明 |
|------|------|
| [架构设计](docs/architecture.md) | 项目整体架构 |
| [后端 API](docs/backend-api.md) | 后端接口文档 |
| [前端设计](docs/frontend.md) | 前端架构说明 |
| [Memory 策略](docs/memory/本项目的memory策略.md) | 三层记忆系统详解 |
| [上下文管理](docs/context/本项目的上下文管理策略.md) | 上下文压缩策略 |
| [Skills 策略](docs/skills/README.md) | Skill/Tool 系统分析 |
| [数据模型](docs/data-model.md) | 数据库设计 |
| [部署指南](docs/deployment.md) | 详细部署说明 |
| [流式协议](docs/streaming-protocol.md) | SSE 流式通信协议 |

## 🏗️ 技术栈

### 后端

| 组件 | 技术 |
|------|------|
| Web 框架 | FastAPI |
| LLM 集成 | OpenAI SDK / Google GenAI / MCP |
| 数据库 | SQLite |
| 认证 | PyJWT |
| 日志 | Loguru |
| MCP | mcp (Python SDK) |

### 前端

| 组件 | 技术 |
|------|------|
| 框架 | Next.js 16 |
| 语言 | TypeScript |
| 样式 | Tailwind CSS |
| 状态管理 | React Hooks |

## 🔧 开发

### 运行测试

```bash
# 后端测试
pytest tests/

# 前端测试
cd dashboard/flagent && npm test
```

### MCP 配置

在 `mcp.json` 中配置 MCP 服务器：

```json
{
  "mcpServers": {
    "my-server": {
      "command": "python",
      "args": ["my_mcp_server.py"],
      "transport": "stdio"
    }
  }
}
```

## 📋 须知

### 关于 FlAgent

Melabot 基于 [FlAgent](https://github.com/florent0032/melabot) 框架构建。FlAgent 是一个通用的 AI Agent 框架，提供：

- Agent 运行时（主循环、单步执行、工具调用）
- 上下文管理（渐进降级压缩管线）
- 记忆系统（会话记忆、长期记忆、Session Note）
- 工具系统（内置工具 + MCP 集成）
- LLM 适配层（多提供商统一接口）

### 数据目录

```
.data/
├── sessions/           # 会话数据（SQLite）
├── session_notes/      # 会话笔记（Markdown）
├── memories/           # 长期记忆（SQLite）
├── kb/                 # 知识库文件
└── corpus/             # 语料库（SQLite FTS5）

.config/
├── skills.json         # Skill 配置
├── mcp_servers.json    # MCP 服务器配置
└── users/              # 用户配置
```

### 安全注意事项

- 生产环境务必修改 `FLAGENT_JWT_SECRET`
- 生产环境建议设置 `FLAGENT_ALLOW_ANONYMOUS=false`
- `.env` 文件包含敏感信息，请勿提交到版本控制
- MCP 工具执行 shell 命令时有安全校验（白名单/黑名单）

## 📄 License

MIT License

---

<div align="center">

**Made with 🍈 by [florent0032](https://github.com/florent0032)**

</div>
# melabot
