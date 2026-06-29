// 类型化 API 客户端：REST + SSE 流式聊天。

import type {
  Capabilities,
  ChatRequest,
  CorpusDTO,
  CorpusSearchResponse,
  KBDTO,
  KBSearchResult,
  ListDirResponse,
  ListResponse,
  MCPServerDTO,
  MemoryDTO,
  MessageDTO,
  MetaInfo,
  ModelRef,
  OkResponse,
  PlatformDTO,
  PluginDTO,
  ProviderConfig,
  ProviderHealth,
  SessionDTO,
  SkillDTO,
  StreamEvent,
  TokenResponse,
  ToolDTO,
  UsageSummary,
  UserPublic,
} from "./types"

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE?.replace(/\/$/, "") || "http://localhost:8000"

const TOKEN_KEY = "flagent_token"

export function getToken(): string | null {
  if (typeof window === "undefined") return null
  return window.localStorage.getItem(TOKEN_KEY)
}

export function setToken(token: string | null) {
  if (typeof window === "undefined") return
  if (token) window.localStorage.setItem(TOKEN_KEY, token)
  else window.localStorage.removeItem(TOKEN_KEY)
}

function authHeaders(extra: Record<string, string> = {}): Record<string, string> {
  const token = getToken()
  return {
    "Content-Type": "application/json",
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...extra,
  }
}

export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: authHeaders((init.headers as Record<string, string>) || {}),
  })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json()
      detail = body.detail || body.message || detail
    } catch {
      /* ignore */
    }
    throw new ApiError(detail, res.status)
  }
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

// ---------- meta / auth ----------
export const api = {
  meta: () => request<MetaInfo>("/api/meta"),
  capabilities: () => request<Capabilities>("/api/meta/capabilities"),

  register: (username: string, password: string, displayName = "") =>
    request<TokenResponse>("/api/auth/register", {
      method: "POST",
      body: JSON.stringify({ username, password, displayName }),
    }),
  login: (username: string, password: string) =>
    request<TokenResponse>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    }),
  me: () => request<UserPublic>("/api/auth/me"),
  updateMe: (body: Partial<UserPublic> & { preferences?: UserPublic["preferences"] }) =>
    request<UserPublic>("/api/auth/me", {
      method: "PATCH",
      body: JSON.stringify(body),
    }),

  // ---------- providers ----------
  providers: () => request<ListResponse<ProviderConfig>>("/api/providers"),
  modelRefs: (onlyEnabled = true) =>
    request<ListResponse<ModelRef>>(`/api/providers/models?only_enabled=${onlyEnabled}`),
  upsertProvider: (id: string, body: Record<string, unknown>) =>
    request<ProviderConfig>(`/api/providers/${id}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  deleteProvider: (id: string) =>
    request<OkResponse>(`/api/providers/${id}`, { method: "DELETE" }),
  // 模型 id 放进请求体 / 查询参数（而非路径），以支持含斜杠的模型名（如 "anthropic/claude-3"）。
  upsertModel: (providerId: string, modelId: string, body: Record<string, unknown>) =>
    request(`/api/providers/${encodeURIComponent(providerId)}/models`, {
      method: "PUT",
      body: JSON.stringify({ ...body, id: modelId }),
    }),
  deleteModel: (providerId: string, modelId: string) =>
    request<OkResponse>(
      `/api/providers/${encodeURIComponent(providerId)}/models?model_id=${encodeURIComponent(modelId)}`,
      { method: "DELETE" }
    ),
  health: (providerId: string, model?: string) =>
    request<ProviderHealth>(
      `/api/providers/${providerId}/health${model ? `?model=${encodeURIComponent(model)}` : ""}`,
      { method: "POST" }
    ),

  // ---------- sessions ----------
  sessions: (includeArchived = false) =>
    request<ListResponse<SessionDTO>>(`/api/sessions?include_archived=${includeArchived}`),
  createSession: (body: Record<string, unknown> = {}) =>
    request<SessionDTO>("/api/sessions", { method: "POST", body: JSON.stringify(body) }),
  session: (id: string) => request<SessionDTO>(`/api/sessions/${id}`),
  messages: (id: string) => request<ListResponse<MessageDTO>>(`/api/sessions/${id}/messages`),
  renameSession: (id: string, title: string) =>
    request<OkResponse>(`/api/sessions/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ title }),
    }),
  archiveSession: (id: string, archived = true) =>
    request<OkResponse>(`/api/sessions/${id}/archive?archived=${archived}`, { method: "POST" }),
  deleteSession: (id: string) =>
    request<OkResponse>(`/api/sessions/${id}`, { method: "DELETE" }),
  clearSessions: () => request<OkResponse>("/api/sessions", { method: "DELETE" }),

  // ---------- usage ----------
  usageSummary: (days = 30) => request<UsageSummary>(`/api/usage/summary?days=${days}`),

  // ---------- tools / mcp ----------
  tools: () => request<ListResponse<ToolDTO>>("/api/tools"),
  toggleTool: (name: string, enabled: boolean) =>
    request<OkResponse>(
      `/api/tools/${encodeURIComponent(name)}/toggle?enabled=${enabled}`,
      { method: "POST" }
    ),
  mcpServers: () => request<ListResponse<MCPServerDTO>>("/api/mcp/servers"),
  upsertMcp: (name: string, body: Record<string, unknown>) =>
    request<MCPServerDTO>(`/api/mcp/servers/${encodeURIComponent(name)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  deleteMcp: (name: string) =>
    request<OkResponse>(`/api/mcp/servers/${encodeURIComponent(name)}`, { method: "DELETE" }),
  toggleMcp: (name: string, disabled: boolean) =>
    request<OkResponse>(
      `/api/mcp/servers/${encodeURIComponent(name)}/toggle?disabled=${disabled}`,
      { method: "POST" }
    ),
  connectMcp: () => request<ListResponse<MCPServerDTO>>("/api/mcp/connect", { method: "POST" }),

  // ---------- skills / memory / kb / plugins / platforms ----------
  skills: () => request<ListResponse<SkillDTO>>("/api/skills"),
  createSkill: (body: Record<string, unknown>) =>
    request<SkillDTO>("/api/skills", { method: "POST", body: JSON.stringify(body) }),
  updateSkill: (id: string, body: Record<string, unknown>) =>
    request<SkillDTO>(`/api/skills/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  toggleSkill: (id: string, enabled: boolean) =>
    request<SkillDTO>(`/api/skills/${id}/toggle?enabled=${enabled}`, { method: "POST" }),
  deleteSkill: (id: string) =>
    request<OkResponse>(`/api/skills/${id}`, { method: "DELETE" }),
  skillAutocomplete: (prefix = "") =>
    request<{ id: string; name: string; description: string; icon?: string }[]>(
      `/api/skills/autocomplete?prefix=${encodeURIComponent(prefix)}`
    ),
  skillUsage: (id: string) =>
    request<{ use_count: number; last_used_at: string }>(`/api/skills/${id}/usage`),
  downloadSkill: (id: string) => {
    const token = getToken()
    return fetch(`${API_BASE}/api/skills/${id}/download`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    }).then((res) => {
      if (!res.ok) throw new ApiError("下载失败", res.status)
      return res.blob()
    })
  },
  uploadSkill: async (file: File, overwrite = false) => {
    const token = getToken()
    const form = new FormData()
    form.append("file", file)
    const res = await fetch(`${API_BASE}/api/skills/upload?overwrite=${overwrite}`, {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: form,
    })
    if (!res.ok) {
      let detail = res.statusText
      try { const b = await res.json(); detail = b.detail || detail } catch {}
      throw new ApiError(detail, res.status)
    }
    return (await res.json()) as SkillDTO[]
  },
  skillFiles: (id: string) =>
    request<{ path: string; size: number }[]>(`/api/skills/${id}/files`),
  skillFile: (id: string, path: string) =>
    request<{ path: string; content: string }>(`/api/skills/${id}/file?path=${encodeURIComponent(path)}`),
  updateSkillFile: (id: string, path: string, content: string) =>
    request<OkResponse>(`/api/skills/${id}/file?path=${encodeURIComponent(path)}&content=${encodeURIComponent(content)}`, { method: "POST" }),

  memories: (q?: string) =>
    request<ListResponse<MemoryDTO>>(`/api/memory${q ? `?q=${encodeURIComponent(q)}` : ""}`),
  createMemory: (body: Record<string, unknown>) =>
    request<MemoryDTO>("/api/memory", { method: "POST", body: JSON.stringify(body) }),
  deleteMemory: (id: string) =>
    request<OkResponse>(`/api/memory/${id}`, { method: "DELETE" }),

  kbs: () => request<ListResponse<KBDTO>>("/api/kb"),
  createKb: (name: string, description = "") =>
    request<KBDTO>("/api/kb", { method: "POST", body: JSON.stringify({ name, description }) }),
  addDoc: (name: string, content: string, title = "") =>
    request<OkResponse>(`/api/kb/${encodeURIComponent(name)}/docs`, {
      method: "POST",
      body: JSON.stringify({ content, title }),
    }),
  searchKb: (name: string, q: string) =>
    request<ListResponse<KBSearchResult>>(
      `/api/kb/${encodeURIComponent(name)}/search?q=${encodeURIComponent(q)}`
    ),
  deleteKb: (name: string) =>
    request<OkResponse>(`/api/kb/${encodeURIComponent(name)}`, { method: "DELETE" }),

  // ---------- corpus（语料库）----------
  listDir: (path?: string) =>
    request<ListDirResponse>(
      `/api/filesystem/ls${path ? `?path=${encodeURIComponent(path)}` : ""}`
    ),
  corpora: () => request<ListResponse<CorpusDTO>>("/api/corpus"),
  createCorpus: (body: { name: string; path: string; description?: string }) =>
    request<CorpusDTO>("/api/corpus", { method: "POST", body: JSON.stringify(body) }),
  searchCorpus: (name: string, q: string, page = 1, pageSize = 10) =>
    request<CorpusSearchResponse>(
      `/api/corpus/${encodeURIComponent(name)}/search?q=${encodeURIComponent(q)}&page=${page}&page_size=${pageSize}`
    ),
  reindexCorpus: (name: string) =>
    request<CorpusDTO>(`/api/corpus/${encodeURIComponent(name)}/reindex`, { method: "POST" }),
  deleteCorpus: (name: string) =>
    request<OkResponse>(`/api/corpus/${encodeURIComponent(name)}`, { method: "DELETE" }),

  plugins: () => request<ListResponse<PluginDTO>>("/api/plugins"),
  togglePlugin: (id: string, enabled: boolean) =>
    request<PluginDTO>(`/api/plugins/${id}/toggle?enabled=${enabled}`, { method: "POST" }),

  platforms: () => request<ListResponse<PlatformDTO>>("/api/platforms"),
  updatePlatform: (id: string, body: Record<string, unknown>) =>
    request<PlatformDTO>(`/api/platforms/${id}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
}

// ---------- SSE 流式聊天 ----------
export async function streamChat(
  body: ChatRequest,
  onEvent: (ev: StreamEvent) => void,
  signal?: AbortSignal
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/chat`, {
    method: "POST",
    headers: authHeaders(),
    body: JSON.stringify(body),
    signal,
  })
  if (!res.ok || !res.body) {
    throw new ApiError(`聊天请求失败 (${res.status})`, res.status)
  }

  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ""

  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })

    const chunks = buffer.split("\n\n")
    buffer = chunks.pop() || ""
    for (const chunk of chunks) {
      const line = chunk
        .split("\n")
        .find((l) => l.startsWith("data:"))
      if (!line) continue
      const json = line.slice(5).trim()
      if (!json) continue
      try {
        onEvent(JSON.parse(json) as StreamEvent)
      } catch {
        /* 忽略不完整片段 */
      }
    }
  }
}
