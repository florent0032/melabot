"use client"

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { useState } from "react"
import {
  Download,
  Eye,
  FileText,
  FolderOpen,
  Plus,
  Power,
  RefreshCw,
  Search,
  Trash2,
  Upload,
} from "lucide-react"
import { toast } from "sonner"

import { ComingSoon } from "@/components/coming-soon"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select } from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { Switch } from "@/components/ui/switch"
import { Textarea } from "@/components/ui/textarea"
import { api } from "@/lib/api"
import { ConfirmDialog } from "@/components/ui/confirm-dialog"
import { FolderPicker } from "@/components/ui/folder-picker"

function statusVariant(status: string) {
  if (["active", "online", "ready", "configured"].includes(status)) return "success" as const
  if (["failed", "error"].includes(status)) return "danger" as const
  if (status === "disabled" || status === "offline") return "muted" as const
  return "warning" as const
}

// ---------------- Skills ----------------
export function SkillsPanel() {
  const qc = useQueryClient()
  const { data, isLoading } = useQuery({ queryKey: ["skills"], queryFn: () => api.skills() })
  const refresh = () => qc.invalidateQueries({ queryKey: ["skills"] })
  const [editingSkill, setEditingSkill] = useState<string | null>(null)
  const uploadRef = useState<HTMLInputElement | null>(null)

  return (
    <div className="space-y-4">
      <div className="flex justify-end gap-2">
        <input
          type="file"
          accept=".zip"
          className="hidden"
          ref={(el) => { uploadRef[1](el) }}
          onChange={async (e) => {
            const file = e.target.files?.[0]
            if (!file) return
            try {
              const results = await api.uploadSkill(file, true)
              if (results.length > 1) {
                toast.success(`已导入 ${results.length} 个技能`)
              } else {
                toast.success("技能已导入")
              }
              refresh()
            } catch (err) {
              toast.error(`导入失败：${(err as Error).message}`)
            }
            e.target.value = ""
          }}
        />
        <Button
          variant="outline"
          className="gap-1.5"
          onClick={() => uploadRef[0]?.click()}
        >
          <Upload className="size-4" /> 导入 ZIP
        </Button>
        <SkillCreator onSaved={refresh} />
      </div>
      {isLoading ? (
        <GridSkeleton />
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {data?.items.map((s) => (
            <Card key={s.id}>
              <CardHeader className="flex-row items-start justify-between">
                <div className="flex items-center gap-2.5">
                  <span className="text-2xl">{s.icon ?? "✨"}</span>
                  <div>
                    <CardTitle className="flex items-center gap-2">
                      {s.name}
                      {s.status === "planned" && <ComingSoon />}
                    </CardTitle>
                    <p className="mt-0.5 text-xs text-muted-foreground">{s.description}</p>
                  </div>
                </div>
                <Switch
                  checked={s.enabled}
                  onCheckedChange={async (v) => {
                    await api.toggleSkill(s.id, v)
                    refresh()
                  }}
                />
              </CardHeader>
              <CardContent className="space-y-2">
                {s.when_to_use && (
                  <p className="text-xs text-muted-foreground">
                    <span className="font-semibold">适用场景：</span>
                    {s.when_to_use}
                  </p>
                )}
                {s.trigger && (
                  <p className="text-xs text-muted-foreground">
                    <span className="font-semibold">触发：</span>
                    {s.trigger}
                  </p>
                )}
                <div className="flex items-center gap-1.5">
                  {s.tools.map((t) => (
                    <Badge key={t} variant="secondary" className="font-mono">
                      {t}
                    </Badge>
                  ))}
                  <div className="ml-auto flex items-center gap-1">
                    {(s.meta as any)?.use_count > 0 && (
                      <span className="text-[0.65rem] text-muted-foreground">
                        已用 {(s.meta as any).use_count} 次
                      </span>
                    )}
                    <Button
                      size="icon-xs"
                      variant="ghost"
                      title="查看文件"
                      onClick={() => setEditingSkill(s.id)}
                    >
                      <FileText className="size-3.5" />
                    </Button>
                    <Button
                      size="icon-xs"
                      variant="ghost"
                      title="下载 ZIP"
                      onClick={async () => {
                        try {
                          const blob = await api.downloadSkill(s.id)
                          const url = URL.createObjectURL(blob)
                          const a = document.createElement("a")
                          a.href = url
                          a.download = `${s.id}.zip`
                          a.click()
                          URL.revokeObjectURL(url)
                        } catch (err) {
                          toast.error(`下载失败：${(err as Error).message}`)
                        }
                      }}
                    >
                      <Download className="size-3.5" />
                    </Button>
                    {s.source === "local" && (
                      <Button
                        size="icon-xs"
                        variant="ghost"
                        className="text-destructive"
                        onClick={async () => {
                          await api.deleteSkill(s.id)
                          refresh()
                          toast.success("已删除")
                        }}
                      >
                        <Trash2 className="size-3.5" />
                      </Button>
                    )}
                  </div>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      {/* 文件编辑弹窗 */}
      {editingSkill && (
        <SkillFileEditor
          skillId={editingSkill}
          onClose={() => setEditingSkill(null)}
        />
      )}
    </div>
  )
}

function SkillFileEditor({ skillId, onClose }: { skillId: string; onClose: () => void }) {
  const { data: files } = useQuery({
    queryKey: ["skillFiles", skillId],
    queryFn: () => api.skillFiles(skillId),
  })
  const [selectedFile, setSelectedFile] = useState<string | null>(null)
  const { data: fileData, isLoading: fileLoading } = useQuery({
    queryKey: ["skillFile", skillId, selectedFile],
    queryFn: () => api.skillFile(skillId, selectedFile!),
    enabled: !!selectedFile,
  })
  const [editContent, setEditContent] = useState("")
  const [saving, setSaving] = useState(false)

  // 文件内容加载后同步到编辑状态
  const content = fileData?.content ?? editContent

  return (
    <Dialog open onOpenChange={(open) => { if (!open) onClose() }}>
      <DialogContent className="max-w-3xl">
        <DialogHeader>
          <DialogTitle>技能文件 — {skillId}</DialogTitle>
        </DialogHeader>
        <div className="flex gap-3" style={{ minHeight: 320 }}>
          {/* 文件列表 */}
          <div className="w-48 shrink-0 space-y-1 overflow-y-auto rounded-lg border p-2">
            {files?.map((f) => (
              <button
                key={f.path}
                className={`w-full truncate rounded-md px-2 py-1.5 text-left text-xs transition-colors ${
                  selectedFile === f.path
                    ? "bg-primary/10 font-semibold text-primary"
                    : "hover:bg-muted"
                }`}
                onClick={() => {
                  setSelectedFile(f.path)
                  setEditContent("")
                }}
              >
                {f.path}
                <span className="ml-1 text-muted-foreground">
                  {(f.size / 1024).toFixed(1)}k
                </span>
              </button>
            ))}
            {files?.length === 0 && (
              <p className="px-2 py-4 text-center text-xs text-muted-foreground">空目录</p>
            )}
          </div>
          {/* 编辑区 */}
          <div className="flex flex-1 flex-col gap-2">
            {fileLoading ? (
              <Skeleton className="flex-1" />
            ) : selectedFile ? (
              <>
                <Textarea
                  value={content}
                  onChange={(e) => setEditContent(e.target.value)}
                  className="flex-1 resize-none font-mono text-xs"
                  style={{ minHeight: 260 }}
                />
                <div className="flex justify-end">
                  <Button
                    size="sm"
                    disabled={saving}
                    onClick={async () => {
                      setSaving(true)
                      try {
                        await api.updateSkillFile(skillId, selectedFile, content)
                        toast.success("已保存")
                      } catch (err) {
                        toast.error(`保存失败：${(err as Error).message}`)
                      } finally {
                        setSaving(false)
                      }
                    }}
                  >
                    {saving ? "保存中…" : "保存"}
                  </Button>
                </div>
              </>
            ) : (
              <div className="flex flex-1 items-center justify-center text-sm text-muted-foreground">
                ← 选择一个文件查看
              </div>
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}

function SkillCreator({ onSaved }: { onSaved: () => void }) {
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState({
    name: "",
    description: "",
    trigger: "",
    when_to_use: "",
    instructions: "",
  })
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button className="gap-1.5">
          <Plus className="size-4" /> 添加技能
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>添加技能</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label>名称</Label>
            <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </div>
          <div className="space-y-1.5">
            <Label>描述</Label>
            <Input
              value={form.description}
              onChange={(e) => setForm({ ...form, description: e.target.value })}
            />
          </div>
          <div className="space-y-1.5">
            <Label>适用场景</Label>
            <Input
              value={form.when_to_use}
              onChange={(e) => setForm({ ...form, when_to_use: e.target.value })}
              placeholder="当用户要求做深度调研时"
            />
          </div>
          <div className="space-y-1.5">
            <Label>触发时机</Label>
            <Input
              value={form.trigger}
              onChange={(e) => setForm({ ...form, trigger: e.target.value })}
              placeholder="当用户需要…时"
            />
          </div>
          <div className="space-y-1.5">
            <Label>技能正文 / 指令</Label>
            <Textarea
              value={form.instructions}
              onChange={(e) => setForm({ ...form, instructions: e.target.value })}
              rows={4}
            />
          </div>
        </div>
        <DialogFooter>
          <Button
            onClick={async () => {
              if (!form.name) return toast.error("请填写名称")
              await api.createSkill(form)
              toast.success("已添加")
              setOpen(false)
              setForm({ name: "", description: "", trigger: "", when_to_use: "", instructions: "" })
              onSaved()
            }}
          >
            保存
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

// ---------------- Tools ----------------
export function ToolsPanel() {
  const qc = useQueryClient()
  const { data, isLoading } = useQuery({ queryKey: ["tools"], queryFn: () => api.tools() })
  const refresh = () => qc.invalidateQueries({ queryKey: ["tools"] })

  if (isLoading) return <GridSkeleton />

  const tools = data?.items ?? []
  // 按 toolset 分组
  const groups = tools.reduce<Record<string, typeof tools>>((acc, t) => {
    const key = t.toolset || "其他"
    ;(acc[key] ??= []).push(t)
    return acc
  }, {})
  const groupNames = Object.keys(groups).sort()

  return (
    <div className="space-y-5">
      {tools.length === 0 && (
        <p className="text-sm text-muted-foreground">暂无可用工具 🔧</p>
      )}
      {groupNames.map((g) => (
        <div key={g} className="space-y-2">
          <div className="flex items-center gap-2 px-1">
            <h3 className="text-sm font-semibold">{g}</h3>
            <Badge variant="secondary">{groups[g].length}</Badge>
          </div>
          <div className="grid gap-3 md:grid-cols-2">
            {groups[g].map((t) => (
              <Card key={t.name}>
                <CardHeader className="flex-row items-start justify-between gap-3">
                  <div className="min-w-0">
                    <CardTitle className="flex items-center gap-2 font-mono text-sm">
                      {t.name}
                      <Badge variant="muted" className="font-sans">
                        {t.source}
                      </Badge>
                    </CardTitle>
                    <p className="mt-1 text-xs text-muted-foreground">{t.description}</p>
                  </div>
                  <Switch
                    checked={t.enabled}
                    onCheckedChange={async (v) => {
                      try {
                        await api.toggleTool(t.name, v)
                        refresh()
                        toast.success(v ? `已启用 ${t.name}` : `已禁用 ${t.name}`)
                      } catch (e) {
                        toast.error(`操作失败：${(e as Error).message}`)
                      }
                    }}
                  />
                </CardHeader>
              </Card>
            ))}
          </div>
        </div>
      ))}
    </div>
  )
}

// ---------------- MCP ----------------
export function McpPanel() {
  const qc = useQueryClient()
  const { data, isLoading } = useQuery({ queryKey: ["mcp"], queryFn: () => api.mcpServers() })
  const refresh = () => qc.invalidateQueries({ queryKey: ["mcp"] })
  const [connecting, setConnecting] = useState(false)

  return (
    <div className="space-y-4">
      <div className="flex justify-end gap-2">
        <Button
          variant="outline"
          className="gap-1.5"
          disabled={connecting}
          onClick={async () => {
            setConnecting(true)
            try {
              await api.connectMcp()
              refresh()
              toast.success("已尝试连接所有 MCP 服务器")
            } catch (e) {
              toast.error(`连接失败：${(e as Error).message}`)
            } finally {
              setConnecting(false)
            }
          }}
        >
          <RefreshCw className={connecting ? "size-4 animate-spin" : "size-4"} /> 连接 / 刷新
        </Button>
        <McpCreator onSaved={refresh} />
      </div>
      {isLoading ? (
        <GridSkeleton />
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {data?.items.length === 0 && (
            <p className="text-sm text-muted-foreground">还没有 MCP 服务器，添加一个吧 🔌</p>
          )}
          {data?.items.map((m) => (
            <Card key={m.name}>
              <CardHeader className="flex-row items-center justify-between">
                <div>
                  <CardTitle className="flex items-center gap-2">
                    {m.name}
                    <Badge variant={statusVariant(m.status)}>{m.status}</Badge>
                  </CardTitle>
                  <div className="mt-0.5 text-xs text-muted-foreground">
                    {m.transport} · {m.toolCount} 个工具
                  </div>
                </div>
                <div className="flex items-center gap-1">
                  <Button
                    size="icon-sm"
                    variant="ghost"
                    title={m.disabled ? "启用" : "禁用"}
                    onClick={async () => {
                      await api.toggleMcp(m.name, !m.disabled)
                      refresh()
                    }}
                  >
                    <Power className={m.disabled ? "size-4 text-muted-foreground" : "size-4 text-emerald-500"} />
                  </Button>
                  <Button
                    size="icon-sm"
                    variant="ghost"
                    className="text-destructive"
                    onClick={async () => {
                      await api.deleteMcp(m.name)
                      refresh()
                    }}
                  >
                    <Trash2 className="size-4" />
                  </Button>
                </div>
              </CardHeader>
              <CardContent className="space-y-1.5">
                <div className="font-mono text-xs text-muted-foreground">
                  {m.command ? `${m.command} ${m.args.join(" ")}` : m.url}
                </div>
                {m.error && <div className="text-xs text-destructive">{m.error}</div>}
                <div className="flex flex-wrap gap-1">
                  {m.tools.slice(0, 8).map((t) => (
                    <Badge key={t} variant="secondary" className="font-mono">
                      {t.split(":").pop()}
                    </Badge>
                  ))}
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  )
}

function McpCreator({ onSaved }: { onSaved: () => void }) {
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState({
    name: "",
    transport: "stdio",
    command: "npx",
    args: "",
    url: "",
  })
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button className="gap-1.5">
          <Plus className="size-4" /> 添加 MCP
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>添加 MCP 服务器</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label>名称</Label>
            <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </div>
          <div className="space-y-1.5">
            <Label>传输方式</Label>
            <Select
              value={form.transport}
              onChange={(e) => setForm({ ...form, transport: e.target.value })}
            >
              <option value="stdio">stdio（本地命令）</option>
              <option value="streamablehttp">streamable http</option>
              <option value="sse">sse</option>
            </Select>
          </div>
          {form.transport === "stdio" ? (
            <>
              <div className="space-y-1.5">
                <Label>命令</Label>
                <Input
                  value={form.command}
                  onChange={(e) => setForm({ ...form, command: e.target.value })}
                />
              </div>
              <div className="space-y-1.5">
                <Label>参数（空格分隔）</Label>
                <Input
                  value={form.args}
                  onChange={(e) => setForm({ ...form, args: e.target.value })}
                  placeholder="-y @playwright/mcp@latest"
                />
              </div>
            </>
          ) : (
            <div className="space-y-1.5">
              <Label>URL</Label>
              <Input value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })} />
            </div>
          )}
        </div>
        <DialogFooter>
          <Button
            onClick={async () => {
              if (!form.name) return toast.error("请填写名称")
              await api.upsertMcp(form.name, {
                transport: form.transport,
                command: form.transport === "stdio" ? form.command : null,
                args: form.args ? form.args.split(" ").filter(Boolean) : [],
                url: form.transport !== "stdio" ? form.url : null,
              })
              toast.success("已添加")
              setOpen(false)
              onSaved()
            }}
          >
            保存
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

// ---------------- Memory ----------------
const MEMORY_TYPES = [
  { value: "fact", label: "事实" },
  { value: "preference", label: "偏好" },
  { value: "profile", label: "画像" },
  { value: "episodic", label: "事件" },
]

export function MemoryPanel() {
  const qc = useQueryClient()
  const { data, isLoading } = useQuery({ queryKey: ["memory"], queryFn: () => api.memories() })
  const [content, setContent] = useState("")
  const [type, setType] = useState("fact")
  const [importance, setImportance] = useState(3)
  const refresh = () => qc.invalidateQueries({ queryKey: ["memory"] })

  const add = useMutation({
    mutationFn: () => api.createMemory({ content, type, importance }),
    onSuccess: () => {
      setContent("")
      refresh()
      toast.success("已记住 🧠")
    },
  })

  return (
    <div className="space-y-4">
      <Card>
        <CardContent className="space-y-3 p-4">
          <Input
            value={content}
            onChange={(e) => setContent(e.target.value)}
            placeholder="记住点什么…例如：我喜欢简洁的回答"
            onKeyDown={(e) => e.key === "Enter" && content && add.mutate()}
          />
          <div className="flex gap-2">
            <Select value={type} onChange={(e) => setType(e.target.value)} className="h-9 flex-1">
              {MEMORY_TYPES.map((t) => (
                <option key={t.value} value={t.value}>{t.label}</option>
              ))}
            </Select>
            <Select
              value={importance}
              onChange={(e) => setImportance(Number(e.target.value))}
              className="h-9 w-28"
            >
              {[1, 2, 3, 4, 5].map((n) => (
                <option key={n} value={n}>重要 {n}/5</option>
              ))}
            </Select>
            <Button onClick={() => content && add.mutate()} className="h-9 gap-1.5">
              <Plus className="size-4" /> 记住
            </Button>
          </div>
        </CardContent>
      </Card>
      {isLoading ? (
        <GridSkeleton />
      ) : (
        <div className="grid gap-2">
          {data?.items.length === 0 && (
            <p className="text-sm text-muted-foreground">还没有任何记忆 🌱</p>
          )}
          {data?.items.map((m) => (
            <Card key={m.id}>
              <CardContent className="flex items-center justify-between gap-3 p-4">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <Badge variant="secondary">{m.type}</Badge>
                    <span className="text-xs text-muted-foreground">重要度 {m.importance}/5</span>
                  </div>
                  <p className="mt-1 truncate text-sm">{m.content}</p>
                </div>
                <Button
                  size="icon-sm"
                  variant="ghost"
                  className="text-destructive"
                  onClick={async () => {
                    await api.deleteMemory(m.id)
                    refresh()
                  }}
                >
                  <Trash2 className="size-4" />
                </Button>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  )
}

// ---------------- Knowledge Base ----------------
export function KnowledgePanel() {
  const qc = useQueryClient()
  const { data, isLoading } = useQuery({ queryKey: ["kb"], queryFn: () => api.kbs() })
  const refresh = () => qc.invalidateQueries({ queryKey: ["kb"] })
  const [deleteTarget, setDeleteTarget] = useState<string | null>(null)

  return (
    <div className="space-y-4">
      <div className="flex justify-end">
        <KbCreator onSaved={refresh} />
      </div>
      {isLoading ? (
        <GridSkeleton />
      ) : (
        <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
          {data?.items.length === 0 && (
            <p className="text-sm text-muted-foreground">还没有知识库 📚</p>
          )}
          {data?.items.map((kb) => (
            <Card key={kb.id}>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  📚 {kb.name}
                </CardTitle>
                <p className="text-xs text-muted-foreground">{kb.description || "暂无描述"}</p>
              </CardHeader>
              <CardContent className="flex items-center justify-between">
                <Badge variant="secondary">{kb.docCount} 个分块</Badge>
                <Button
                  size="icon-sm"
                  variant="ghost"
                  className="text-destructive"
                  onClick={() => setDeleteTarget(kb.name)}
                >
                  <Trash2 className="size-4" />
                </Button>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <ConfirmDialog
        open={!!deleteTarget}
        onOpenChange={(open) => { if (!open) setDeleteTarget(null) }}
        title="删除知识库"
        description={`确定删除知识库 ${deleteTarget}？此操作不可恢复。`}
        confirmLabel="删除"
        variant="destructive"
        onConfirm={async () => {
          if (deleteTarget) {
            await api.deleteKb(deleteTarget)
            refresh()
          }
        }}
      />
    </div>
  )
}

function KbCreator({ onSaved }: { onSaved: () => void }) {
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState({ name: "", description: "", content: "" })
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button className="gap-1.5">
          <Plus className="size-4" /> 新建知识库
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>新建知识库</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label>名称</Label>
            <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </div>
          <div className="space-y-1.5">
            <Label>描述</Label>
            <Input
              value={form.description}
              onChange={(e) => setForm({ ...form, description: e.target.value })}
            />
          </div>
          <div className="space-y-1.5">
            <Label>初始内容（可选，将被切块入库）</Label>
            <Textarea
              value={form.content}
              onChange={(e) => setForm({ ...form, content: e.target.value })}
              rows={4}
            />
          </div>
        </div>
        <DialogFooter>
          <Button
            onClick={async () => {
              if (!form.name) return toast.error("请填写名称")
              await api.createKb(form.name, form.description)
              if (form.content.trim()) {
                await api.addDoc(form.name, form.content, "初始文档")
              }
              toast.success("知识库已创建")
              setOpen(false)
              onSaved()
            }}
          >
            创建
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

// ---------------- Corpus（语料库）----------------
export function CorpusPanel() {
  const qc = useQueryClient()
  const { data, isLoading } = useQuery({ queryKey: ["corpus"], queryFn: () => api.corpora() })
  const refresh = () => qc.invalidateQueries({ queryKey: ["corpus"] })
  const [deleteTarget, setDeleteTarget] = useState<string | null>(null)

  const corpora = data?.items ?? []

  // 检索态
  const [selected, setSelected] = useState("")
  const [q, setQ] = useState("")
  const search = useQuery({
    queryKey: ["corpusSearch", selected, q],
    queryFn: () => api.searchCorpus(selected, q),
    enabled: false, // 手动触发
  })

  const doSearch = () => {
    if (!selected) return toast.error("请先选择一个语料库")
    if (!q.trim()) return toast.error("请输入要查的词")
    search.refetch()
  }

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs text-muted-foreground">
          指向本地目录建库，按词检索用例（FTS5 + LIKE，无需向量嵌入）。
        </p>
        <CorpusCreator onSaved={refresh} />
      </div>

      {/* 检索区 */}
      <Card>
        <CardContent className="space-y-3 p-4">
          <div className="flex flex-wrap items-end gap-2">
            <div className="space-y-1.5">
              <Label className="text-xs">语料库</Label>
              <Select
                value={selected}
                onChange={(e) => setSelected(e.target.value)}
                className="h-9 w-44"
              >
                <option value="">选择…</option>
                {corpora.map((c) => (
                  <option key={c.id} value={c.name}>
                    {c.name}（{c.chunkCount} 块）
                  </option>
                ))}
              </Select>
            </div>
            <Input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && doSearch()}
              placeholder="输入日语/西语等词，空格分隔多个词"
              className="h-9 min-w-[14rem] flex-1"
            />
            <Button className="h-9 gap-1.5" onClick={doSearch} disabled={search.isFetching}>
              <Search className="size-4" /> 检索
            </Button>
          </div>

          {search.isFetching && <p className="text-sm text-muted-foreground">检索中…</p>}
          {search.data?.error && (
            <p className="text-sm text-destructive">{search.data.error}</p>
          )}
          {search.data && !search.data.error && (
            <div className="space-y-2">
              <p className="text-xs text-muted-foreground">
                命中 {search.data.total} 条{search.data.total > 0 ? "（按相关度排序）" : ""}
              </p>
              {search.data.data.map((r, i) => (
                <div key={i} className="rounded-xl border border-border/60 bg-muted/30 p-3">
                  <div className="mb-1 flex items-center gap-2 text-[0.7rem] text-muted-foreground">
                    <Badge variant="secondary" className="font-mono">
                      {r.source}
                    </Badge>
                    <span className="truncate font-mono">{r.file}</span>
                  </div>
                  <p className="whitespace-pre-wrap text-sm leading-relaxed">{r.snippet}</p>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {/* 语料库列表 */}
      {isLoading ? (
        <GridSkeleton />
      ) : (
        <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
          {corpora.length === 0 && (
            <p className="text-sm text-muted-foreground">还没有语料库，从本地目录建一个吧 🗂️</p>
          )}
          {corpora.map((c) => (
            <Card key={c.id}>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">🗂️ {c.name}</CardTitle>
                <p className="text-xs text-muted-foreground">{c.description || "暂无描述"}</p>
              </CardHeader>
              <CardContent className="space-y-2">
                <div className="truncate font-mono text-[0.7rem] text-muted-foreground" title={c.sourcePath}>
                  {c.sourcePath}
                </div>
                <div className="flex items-center justify-between">
                  <div className="flex gap-1.5">
                    <Badge variant="secondary">{c.fileCount} 文件</Badge>
                    <Badge variant="secondary">{c.chunkCount} 块</Badge>
                  </div>
                  <div className="flex items-center gap-1">
                    <Button
                      size="icon-sm"
                      variant="ghost"
                      title="按源目录重建索引"
                      onClick={async () => {
                        try {
                          await api.reindexCorpus(c.name)
                          refresh()
                          toast.success("已重建索引")
                        } catch (e) {
                          toast.error(`重建失败：${(e as Error).message}`)
                        }
                      }}
                    >
                      <RefreshCw className="size-4" />
                    </Button>
                    <Button
                      size="icon-sm"
                      variant="ghost"
                      className="text-destructive"
                      onClick={() => setDeleteTarget(c.name)}
                    >
                      <Trash2 className="size-4" />
                    </Button>
                  </div>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <ConfirmDialog
        open={!!deleteTarget}
        onOpenChange={(open) => { if (!open) setDeleteTarget(null) }}
        title="删除语料库"
        description={`确定删除语料库 ${deleteTarget}？此操作不可恢复。`}
        confirmLabel="删除"
        variant="destructive"
        onConfirm={async () => {
          if (deleteTarget) {
            await api.deleteCorpus(deleteTarget)
            refresh()
          }
        }}
      />
    </div>
  )
}

function CorpusCreator({ onSaved }: { onSaved: () => void }) {
  const [open, setOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [pickerOpen, setPickerOpen] = useState(false)
  const [form, setForm] = useState({ name: "", path: "", description: "" })
  return (
    <>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogTrigger asChild>
          <Button className="gap-1.5">
            <Plus className="size-4" /> 从本地目录建库
          </Button>
        </DialogTrigger>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>从本地目录建立语料库</DialogTitle>
          </DialogHeader>
          <div className="space-y-3">
            <div className="space-y-1.5">
              <Label>名称</Label>
              <Input
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
                placeholder="如 jp-quotes"
              />
            </div>
            <div className="space-y-1.5">
              <Label>本地目录绝对路径</Label>
              <div className="flex gap-1.5">
                <Input
                  value={form.path}
                  onChange={(e) => setForm({ ...form, path: e.target.value })}
                  placeholder="/home/you/corpus/japanese"
                  className="flex-1"
                />
                <Button
                  type="button"
                  variant="outline"
                  size="icon"
                  className="shrink-0"
                  onClick={() => setPickerOpen(true)}
                >
                  <FolderOpen className="size-4" />
                </Button>
              </div>
              <p className="text-[0.7rem] text-muted-foreground">
                会递归读取 txt/md/srt/字幕/json 等文本文件并建索引。
              </p>
            </div>
            <div className="space-y-1.5">
              <Label>描述（可选）</Label>
              <Input
                value={form.description}
                onChange={(e) => setForm({ ...form, description: e.target.value })}
              />
            </div>
          </div>
          <DialogFooter>
            <Button
              disabled={saving}
              onClick={async () => {
                if (!form.name.trim()) return toast.error("请填写名称")
                if (!form.path.trim()) return toast.error("请填写目录路径")
                setSaving(true)
                try {
                  await api.createCorpus({
                    name: form.name.trim(),
                    path: form.path.trim(),
                    description: form.description,
                  })
                  toast.success("语料库已建立 🗂️")
                  setOpen(false)
                  setForm({ name: "", path: "", description: "" })
                  onSaved()
                } catch (e) {
                  toast.error(`建库失败：${(e as Error).message}`)
                } finally {
                  setSaving(false)
                }
              }}
            >
              {saving ? "构建中…" : "建立"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <FolderPicker
        open={pickerOpen}
        onOpenChange={setPickerOpen}
        onSelect={(path) => setForm({ ...form, path })}
        initialPath={form.path || "/"}
      />
    </>
  )
}

// ---------------- Plugins ----------------
export function PluginsPanel() {
  const qc = useQueryClient()
  const { data, isLoading } = useQuery({ queryKey: ["plugins"], queryFn: () => api.plugins() })
  const refresh = () => qc.invalidateQueries({ queryKey: ["plugins"] })

  if (isLoading) return <GridSkeleton />
  return (
    <div className="grid gap-3 md:grid-cols-2">
      {data?.items.map((p) => (
        <Card key={p.id}>
          <CardHeader className="flex-row items-start justify-between">
            <div className="flex items-center gap-2.5">
              <span className="text-2xl">{p.icon ?? "🧩"}</span>
              <div>
                <CardTitle className="flex items-center gap-2">
                  {p.name}
                  {p.status === "planned" && <ComingSoon />}
                </CardTitle>
                <p className="mt-0.5 text-xs text-muted-foreground">{p.description}</p>
              </div>
            </div>
            <Switch
              checked={p.enabled}
              onCheckedChange={async (v) => {
                await api.togglePlugin(p.id, v)
                refresh()
              }}
            />
          </CardHeader>
          <CardContent>
            <div className="flex flex-wrap gap-1.5">
              {p.capabilities.map((c) => (
                <Badge key={c} variant="secondary">
                  {c}
                </Badge>
              ))}
              <span className="ml-auto text-xs text-muted-foreground">v{p.version}</span>
            </div>
          </CardContent>
        </Card>
      ))}
    </div>
  )
}

// ---------------- Platforms ----------------
export function PlatformsPanel() {
  const qc = useQueryClient()
  const { data, isLoading } = useQuery({ queryKey: ["platforms"], queryFn: () => api.platforms() })
  const refresh = () => qc.invalidateQueries({ queryKey: ["platforms"] })

  if (isLoading) return <GridSkeleton />
  return (
    <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
      {data?.items.map((p) => (
        <Card key={p.id}>
          <CardHeader className="flex-row items-start justify-between">
            <div className="flex items-center gap-2.5">
              <span className="text-2xl">{p.icon ?? "🔗"}</span>
              <div>
                <CardTitle className="flex items-center gap-2">
                  {p.name}
                  {p.status === "planned" && <ComingSoon />}
                </CardTitle>
                <p className="mt-0.5 text-xs text-muted-foreground">{p.description}</p>
              </div>
            </div>
            <Switch
              checked={p.connected}
              onCheckedChange={async (v) => {
                await api.updatePlatform(p.id, { enabled: v })
                refresh()
                toast.info(v ? "已标记为接入（功能开发中）" : "已断开")
              }}
            />
          </CardHeader>
          <CardContent>
            <Badge variant={statusVariant(p.status)}>{p.status}</Badge>
          </CardContent>
        </Card>
      ))}
    </div>
  )
}

function GridSkeleton() {
  return (
    <div className="grid gap-3 md:grid-cols-2">
      {Array.from({ length: 4 }).map((_, i) => (
        <Skeleton key={i} className="h-32" />
      ))}
    </div>
  )
}
