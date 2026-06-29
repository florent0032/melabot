# 流式协议（SSE）

`POST /api/chat` 返回 `text/event-stream`。每个事件是一行 `event: <type>` + 一行 `data: <JSON>`，事件之间空行分隔。

## 事件信封

```ts
interface StreamEvent {
  type: StreamEventType
  seq: number          // 自增序号
  ts: number           // 服务端时间戳（秒）
  sessionId?: string
  agentId?: string     // 多 agent 预留
  data: any
}
```

## 事件类型

| type | data | 何时触发 |
| --- | --- | --- |
| `status` | `{phase, detail, tool?}` | 阶段切换 |
| `text_delta` | `{text}` | 模型每产出一段文本 |
| `thinking_delta` | `{text}` | 思维链（预留，当前模型未单独产出）|
| `tool_call` | `{id, name, input}` | 决定调用某工具 |
| `tool_result` | `{id, name, content, isError}` | 工具执行完毕 |
| `reconnecting` | `{attempt, error}` | 网络异常重试中 |
| `usage` | `{inputTokens, outputTokens, totalTokens}` | 收尾，本轮总用量 |
| `done` | `{sessionId, finishReason}` | 正常结束 |
| `error` | `{message}` | 出错 |
| `handoff` / `agent_switch` | 预留 | multi-agent 实现后启用 |

### status.phase 取值

`preparing` → `thinking` → `generating` →（如有工具）`tool_calling` →（循环）… 异常时 `reconnecting`。

前端把这些映射成可爱的状态条文案：

| phase | 文案 | 吉祥物心情 |
| --- | --- | --- |
| preparing | 正在准备… | thinking |
| thinking | 思考中… | thinking |
| generating | 生成中… | happy |
| tool_calling | 正在调用「xx」工具… | working |
| reconnecting | 重新连接中…（第 N 次）| thinking |

## 状态机

```
        ┌──────────┐
        │ preparing│
        └────┬─────┘
             ▼
        ┌──────────┐   text_delta*    ┌──────────┐
   ┌───►│ thinking │ ───────────────► │generating│
   │    └────┬─────┘                  └────┬─────┘
   │         │ tool_calls?                 │ 无工具
   │         ▼                             ▼
   │   ┌──────────────┐ tool_result*  ┌────────┐
   └───┤ tool_calling │ ────────────► │  done  │
       └──────────────┘   (回到顶部)   └────────┘

   任意阶段网络异常且未产出文本 → reconnecting → 重试（最多 2 次）→ 失败则 error
```

## 示例流

```
event: status
data: {"type":"status","seq":1,"data":{"phase":"thinking","detail":"正在思考…"},"sessionId":"ab12"}

event: status
data: {"type":"status","seq":2,"data":{"phase":"generating"}}

event: text_delta
data: {"type":"text_delta","seq":3,"data":{"text":"你好"}}

event: tool_call
data: {"type":"tool_call","seq":4,"data":{"id":"call_0","name":"kb_search","input":{"kw":["FlAgent"]}}}

event: tool_result
data: {"type":"tool_result","seq":5,"data":{"id":"call_0","name":"kb_search","content":"…","isError":false}}

event: usage
data: {"type":"usage","seq":6,"data":{"inputTokens":210,"outputTokens":88,"totalTokens":298}}

event: done
data: {"type":"done","seq":7,"data":{"sessionId":"ab12","finishReason":"stop"}}
```

## 前端解析

`lib/api.ts` 的 `streamChat()` 用 `fetch` + `ReadableStream` 读取，按 `\n\n` 切包、取 `data:` 行 `JSON.parse`，逐个回调给 `hooks/use-chat.ts`，后者维护实时累积的 assistant 气泡（文本增量 + 工具卡片）。
