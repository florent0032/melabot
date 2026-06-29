# 前端

技术栈：Next.js 16（App Router）/ React 19 / Tailwind v4 / shadcn（radix-vega）/ TanStack Query / Recharts / react-markdown / sonner。

## 设计风格：可爱、有生命力

- **配色**：草莓粉（primary）+ 葡萄紫 + 薄荷绿（accent），柔和的 oklch；body 有三处径向渐变光斑。
- **圆角**：基准 `--radius: 1rem`，卡片 `rounded-3xl`，输入 `rounded-2xl`。
- **吉祥物 FlBee**：`components/mascot.tsx`，纯 SVG 小水母/精灵，按心情（idle/thinking/happy/working/sleeping）改变眼睛与浮动节奏，会眨眼、浮动。
- **微动效**：`globals.css` 定义 `float / wiggle / pop / blink` 与打字三点跳动 `.typing-dot`；柔和粉色滚动条；`.glass` 毛玻璃。
- 暗色模式：按 `d` 键或侧边栏按钮切换。

## 目录

```
dashboard/flagent/
├─ app/
│  ├─ layout.tsx                 根布局（AppProviders）
│  ├─ page.tsx                   → 重定向 /chat
│  ├─ login/page.tsx             登录 / 注册
│  └─ (dashboard)/               带侧边栏的主区
│     ├─ layout.tsx              Sidebar + main
│     ├─ chat/page.tsx           聊天
│     ├─ chat/[sessionId]/page.tsx
│     ├─ usage/page.tsx          用量图表
│     ├─ providers/page.tsx      供应商配置 + 健康检查
│     ├─ advanced/page.tsx       高级（6 个 Tab）
│     └─ profile/page.tsx        用户信息
├─ components/
│  ├─ mascot.tsx                 吉祥物
│  ├─ sidebar.tsx                侧边导航
│  ├─ page-header.tsx            页头/容器
│  ├─ coming-soon.tsx            「实现中」徽标
│  ├─ chat/                      chat-view / message-bubble / status-indicator /
│  │                            markdown / model-picker / session-list
│  ├─ advanced/panels.tsx        技能/MCP/记忆/知识库/插件/平台 面板
│  └─ ui/                        shadcn 风格基础组件
├─ hooks/
│  ├─ use-chat.ts                SSE 流式聊天状态机
│  └─ use-meta.ts                能力矩阵
└─ lib/
   ├─ api.ts                     类型化 API 客户端 + streamChat（SSE）
   ├─ types.ts                   后端 schema 的 TS 镜像
   ├─ auth.tsx                   JWT 鉴权上下文
   └─ providers.tsx              ThemeProvider + QueryClient + Toaster
```

## 各模块

### 聊天 `/chat`
- 左侧会话列表（新建/重命名/删除）；
- 顶栏模型选择器（供应商 · 模型）；
- 消息区：用户气泡 + 助手气泡（Markdown 渲染、工具调用可折叠卡片）；
- **状态指示器**：思考中 / 生成中 / 正在调用「xx」工具 / 重新连接中，带吉祥物表情与打字跳动；
- 输入区：Enter 发送、Shift+Enter 换行、流式时可「停止」。

### 用量 `/usage`
- 时间范围（7/30/90 天）；
- 总量卡片（调用数、token、输入/输出、预估花费）；
- 每日趋势折线、供应商占比饼图、各模型柱状图；
- 供应商 × 模型明细表。

### 供应商 `/providers`
- 每个供应商一张卡：启停开关、baseUrl、模型徽标、一键**健康检查**（显示延迟/可用性）；
- 弹窗新增/编辑供应商与模型、写入 apiKey。

### 高级 `/advanced`
六个 Tab：技能、MCP、记忆、知识库、插件、平台接入。未实现的能力（插件/平台/部分技能）显示「实现中」徽标但 UI 完整可交互。

### 我的 `/profile`
昵称/头像/默认模型偏好编辑 + 近 30 天用量概览。

## 环境变量

`NEXT_PUBLIC_API_BASE`（默认 `http://localhost:8000`）指向后端。
