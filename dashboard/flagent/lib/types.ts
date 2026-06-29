// 与后端 flagent/server/schemas 对齐的类型（前向兼容超集）。

export interface ListResponse<T> {
  items: T[]
  total: number
  page: number
  pageSize: number
}

export interface OkResponse<T = unknown> {
  ok: boolean
  data?: T | null
  message?: string | null
}

export interface Capabilities {
  chat: boolean
  streaming: boolean
  sessions: boolean
  tools: boolean
  mcp: boolean
  knowledgeBase: boolean
  usage: boolean
  providers: boolean
  auth: boolean
  multiAgent: boolean
  handoff: boolean
  lifecycle: boolean
  multimodalInput: boolean
  multimodalOutput: boolean
  eventBus: boolean
  plugins: boolean
  platforms: boolean
  skills: boolean
  memory: boolean
  harness: boolean
}

export interface MetaInfo {
  name: string
  version: string
  description: string
  capabilities: Capabilities
  extra: Record<string, unknown>
}

// ---- 用户 ----
export interface UserPreferences {
  defaultProvider?: string | null
  defaultModel?: string | null
  theme: string
  language: string
  systemPrompt?: string | null
  extra: Record<string, unknown>
}

export interface UserPublic {
  id: string
  username: string
  displayName: string
  avatar?: string | null
  role: string
  createdAt: string
  preferences: UserPreferences
}

export interface TokenResponse {
  accessToken: string
  tokenType: string
  user: UserPublic
}

// ---- 供应商 / 模型 ----
export interface ModelPricing {
  input: number
  output: number
  currency: string
  unit: string
}

export interface ModelConfig {
  id: string
  name: string
  enabled: boolean
  contextWindow?: number | null
  maxOutputTokens?: number | null
  capabilities: string[]
  pricing: ModelPricing
  tags: string[]
  extra: Record<string, unknown>
}

export interface ProviderConfig {
  id: string
  name: string
  type: string
  enabled: boolean
  baseUrl?: string | null
  apiKey?: string | null
  apiKeyEnv?: string | null
  baseUrlEnv?: string | null
  icon?: string | null
  description: string
  models: ModelConfig[]
  extra: Record<string, unknown>
}

export interface ModelRef {
  providerId: string
  providerName: string
  modelId: string
  modelName: string
  capabilities: string[]
  enabled: boolean
}

export interface ModelHealth {
  model: string
  success: boolean
  latencyMs: number
  error?: string | null
}

export interface ProviderHealth {
  providerId: string
  checkedAt: string
  results: ModelHealth[]
  healthy: number
  total: number
}

// ---- 会话 / 消息 ----
export type MessageBlock =
  | { type: "text"; text: string }
  | { type: "thinking"; text: string }
  | { type: "image"; url?: string; data?: string; mediaType?: string }
  | { type: "audio"; url?: string; mediaType?: string }
  | { type: "tool_use"; id: string; name: string; input: Record<string, unknown> }
  | { type: "tool_result"; name: string; toolCallId: string; content: unknown; isError: boolean }

export interface MessageDTO {
  role: string
  blocks: MessageBlock[]
  agentId?: string | null
  createdAt?: string | null
}

export interface SessionDTO {
  sessionId: string
  title: string
  model: string
  provider: string
  personaId: string
  inputTokens: number
  outputTokens: number
  totalTokens: number
  createdAt: string
  updatedAt: string
  archived: boolean
  messageCount: number
  meta: Record<string, unknown>
}

// ---- 流式事件 ----
export type StreamEventType =
  | "status"
  | "text_delta"
  | "thinking_delta"
  | "tool_call"
  | "tool_result"
  | "handoff"
  | "agent_switch"
  | "reconnecting"
  | "usage"
  | "message"
  | "done"
  | "error"

export interface StreamEvent {
  type: StreamEventType
  seq: number
  ts: number
  sessionId?: string | null
  agentId?: string | null
  data: any
}

export interface ChatRequest {
  message: string
  sessionId?: string | null
  provider?: string | null
  model?: string | null
  systemPrompt?: string | null
  tools?: string[] | null
  mcpServers?: string[] | null
  temperature?: number | null
  maxTokens?: number | null
  maxTurns?: number | null
  stream?: boolean
}

// ---- 用量 ----
export interface UsageByModel {
  provider: string
  model: string
  calls: number
  inputTokens: number
  outputTokens: number
  totalTokens: number
  cost: number
}

export interface UsageByProvider {
  provider: string
  calls: number
  inputTokens: number
  outputTokens: number
  totalTokens: number
  cost: number
  models: UsageByModel[]
}

export interface UsageSeriesPoint {
  date: string
  provider?: string | null
  model?: string | null
  inputTokens: number
  outputTokens: number
  totalTokens: number
  calls: number
}

export interface UsageSummary {
  rangeStart: string
  rangeEnd: string
  totalCalls: number
  totalInputTokens: number
  totalOutputTokens: number
  totalTokens: number
  totalCost: number
  byProvider: UsageByProvider[]
  series: UsageSeriesPoint[]
}

// ---- 高级 ----
export interface ToolDTO {
  name: string
  toolset: string
  description: string
  parameters: Record<string, unknown>
  source: string
  enabled: boolean
  icon?: string | null
}

export interface MCPServerDTO {
  name: string
  transport: string
  command?: string | null
  args: string[]
  url?: string | null
  env: Record<string, string>
  headers: Record<string, string>
  disabled: boolean
  status: string
  toolCount: number
  tools: string[]
  error?: string | null
}

export interface SkillDTO {
  id: string
  name: string
  description: string
  enabled: boolean
  source: string
  trigger: string
  when_to_use: string
  instructions: string
  tools: string[]
  icon?: string | null
  version: string
  status: string
  meta: Record<string, unknown>
}

export interface MemoryDTO {
  id: string
  userKey: string
  type: string
  scope: string
  sessionId?: string | null
  content: string
  tags: string[]
  importance: number
  createdAt: string
  updatedAt: string
  meta: Record<string, unknown>
}

export interface KBDTO {
  id: string
  name: string
  description: string
  docCount: number
  createdAt: string
  backend: string
  meta: Record<string, unknown>
}

export interface KBSearchResult {
  docId?: string | null
  title: string
  snippet: string
  score: number
  metadata: Record<string, unknown>
}

export interface CorpusDTO {
  id: string
  name: string
  description: string
  sourcePath: string
  fileCount: number
  chunkCount: number
  tokenizer: string
  createdAt: string
  updatedAt: string
}

export interface CorpusSearchResult {
  file: string
  chunk: string
  snippet: string
  score: number
  source: string
}

export interface CorpusSearchResponse {
  data: CorpusSearchResult[]
  total: number
  page: number
  pageSize: number
  error?: string | null
}

// ---- 文件系统浏览 ----
export interface DirEntry {
  name: string
  path: string
}

export interface ListDirResponse {
  entries: DirEntry[]
  current: string
  parent: string | null
}

export interface PluginDTO {
  id: string
  name: string
  description: string
  version: string
  author: string
  enabled: boolean
  status: string
  capabilities: string[]
  icon?: string | null
  meta: Record<string, unknown>
}

export interface PlatformDTO {
  id: string
  name: string
  kind: string
  description: string
  connected: boolean
  status: string
  icon?: string | null
  config: Record<string, unknown>
  meta: Record<string, unknown>
}
