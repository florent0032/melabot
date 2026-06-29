# 部署

## 一键 Docker

```bash
cd FlAgent
# 准备 .env（至少配一个供应商的 API_KEY / BASE_URL，例如智谱）
cp .env .env            # 已存在则跳过
docker compose up -d
```

服务：

| 服务 | 端口 | 说明 |
| --- | --- | --- |
| `frontend` | 3000 | Next.js 控制台 |
| `backend` | 8000 | FastAPI（`/docs` 有 Swagger）|
| `elasticsearch` | 19200 | core 可选依赖 |

打开 http://localhost:3000 即可。前端通过 `NEXT_PUBLIC_API_BASE` 访问 backend。

> compose 会把 `.config`、`.data`、`.env` 挂载进 backend 容器，配置与数据持久化在宿主机。

## 环境变量

后端（`flagent/server/config.py`）：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `FLAGENT_JWT_SECRET` | `flagent-dev-secret-change-me` | **生产务必修改** |
| `FLAGENT_JWT_EXPIRE_HOURS` | `168` | token 有效期 |
| `FLAGENT_CORS_ORIGINS` | `http://localhost:3000,...` | 允许的前端来源 |
| `FLAGENT_ALLOW_ANONYMOUS` | `true` | 无 token 时回落 default 用户 |
| `FLAGENT_CONFIG_DIR` | `<root>/.config` | 配置目录 |
| `FLAGENT_DATA_DIR` | `<root>/.data` | 数据库目录 |
| `BASE_KB_ROOT` | `<data>/kb` | 知识库根 |

供应商 API Key / Base URL：沿用 core 的环境变量（`ZHIPU_API_KEY`、`ZHIPU_BASE_URL`、`YOUDAO_LLM_API_KEY` …），或在前端「供应商」页直接填写（写入 `.config/providers.json`，优先级高于 env）。

前端：

| 变量 | 默认 |
| --- | --- |
| `NEXT_PUBLIC_API_BASE` | `http://localhost:8000` |

## 本地开发

```bash
# 后端
cd FlAgent
python -m venv venv && source venv/bin/activate   # 或用已有 venv
pip install -r requirements.txt
uvicorn flagent.server.app:app --reload --port 8000

# 前端
cd dashboard/flagent
npm install
npm run dev      # http://localhost:3000
```

## 冒烟验证

```bash
# 1. 健康 / 能力
curl localhost:8000/api/health
curl localhost:8000/api/meta/capabilities

# 2. 登录（本地匿名也可直接调）
TOKEN=$(curl -s -X POST localhost:8000/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"default","password":"x"}' | python -c "import sys,json;print(json.load(sys.stdin)['accessToken'])")

# 3. 供应商健康检查
curl -X POST localhost:8000/api/providers/zhipu/health -H "Authorization: Bearer $TOKEN"

# 4. 流式聊天
curl -N -X POST localhost:8000/api/chat \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"message":"你好，介绍下自己","provider":"zhipu","model":"glm-4.5-air"}'

# 5. 用量
curl localhost:8000/api/usage/summary -H "Authorization: Bearer $TOKEN"
```

## 生产注意

- 改 `FLAGENT_JWT_SECRET`，并考虑设 `FLAGENT_ALLOW_ANONYMOUS=false`；
- 前端用 `npm run build && npm start`（compose 已用 standalone 产物）；
- SSE 经反代时关闭缓冲（已设 `X-Accel-Buffering: no`，nginx 还需 `proxy_buffering off`）。
