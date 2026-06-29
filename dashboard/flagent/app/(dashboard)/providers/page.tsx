"use client"

import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Activity, Check, Pencil, Plus, Trash2, X, Zap } from "lucide-react"
import { toast } from "sonner"

import { PageContainer, PageHeader } from "@/components/page-header"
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
import { Skeleton } from "@/components/ui/skeleton"
import { Switch } from "@/components/ui/switch"
import { api } from "@/lib/api"
import type { ProviderConfig, ProviderHealth } from "@/lib/types"

export default function ProvidersPage() {
  const qc = useQueryClient()
  const { data, isLoading } = useQuery({ queryKey: ["providers"], queryFn: () => api.providers() })
  const [health, setHealth] = useState<Record<string, ProviderHealth>>({})
  const [checking, setChecking] = useState<string | null>(null)

  const refresh = () => qc.invalidateQueries({ queryKey: ["providers"] })

  const checkHealth = async (id: string) => {
    setChecking(id)
    try {
      const res = await api.health(id)
      setHealth((h) => ({ ...h, [id]: res }))
      toast.success(`健康检查完成：${res.healthy}/${res.total} 个模型可用`)
    } catch (e) {
      toast.error(`检查失败：${(e as Error).message}`)
    } finally {
      setChecking(null)
    }
  }

  const toggle = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) =>
      api.upsertProvider(id, { enabled }),
    onSuccess: refresh,
  })

  return (
    <PageContainer>
      <PageHeader
        title="模型供应商"
        emoji="🛰️"
        description="配置供应商与可用模型，一键健康检查"
        action={<ProviderEditor onSaved={refresh} />}
      />

      {isLoading ? (
        <div className="grid gap-4 md:grid-cols-2">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-48" />
          ))}
        </div>
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          {data?.items.map((p) => (
            <Card key={p.id}>
              <CardHeader className="flex-row items-center justify-between">
                <div className="flex items-center gap-2.5">
                  <span className="text-2xl">{p.icon ?? "🧩"}</span>
                  <div>
                    <CardTitle className="flex items-center gap-2">
                      {p.name}
                      {p.apiKey ? (
                        <Badge variant="success">已配置密钥</Badge>
                      ) : (
                        <Badge variant="muted">无密钥</Badge>
                      )}
                    </CardTitle>
                    <div className="text-xs text-muted-foreground">{p.id}</div>
                  </div>
                </div>
                <Switch
                  checked={p.enabled}
                  onCheckedChange={(v) => toggle.mutate({ id: p.id, enabled: v })}
                />
              </CardHeader>
              <CardContent className="space-y-3">
                <div className="text-xs text-muted-foreground">
                  baseUrl：<span className="font-mono">{p.baseUrl || p.baseUrlEnv || "—"}</span>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {p.models.length === 0 && (
                    <span className="text-xs text-muted-foreground">暂无模型</span>
                  )}
                  {p.models.map((m) => {
                    const hr = health[p.id]?.results.find((r) => r.model === m.id)
                    return (
                      <Badge
                        key={m.id}
                        variant={hr ? (hr.success ? "success" : "danger") : "secondary"}
                        className="font-mono"
                      >
                        {hr?.success && <Check className="size-3" />}
                        {hr && !hr.success && <X className="size-3" />}
                        {m.name || m.id}
                        {hr?.success && (
                          <span className="opacity-70">{Math.round(hr.latencyMs)}ms</span>
                        )}
                      </Badge>
                    )
                  })}
                </div>
                <div className="flex gap-2 pt-1">
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => checkHealth(p.id)}
                    disabled={checking === p.id}
                    className="gap-1.5"
                  >
                    {checking === p.id ? (
                      <Activity className="size-3.5 animate-pulse" />
                    ) : (
                      <Zap className="size-3.5" />
                    )}
                    健康检查
                  </Button>
                  <ProviderEditor provider={p} onSaved={refresh} />
                  <Button
                    size="sm"
                    variant="ghost"
                    className="ml-auto text-destructive"
                    onClick={async () => {
                      if (!confirm(`删除供应商 ${p.name}？`)) return
                      await api.deleteProvider(p.id)
                      refresh()
                      toast.success("已删除")
                    }}
                  >
                    <Trash2 className="size-3.5" />
                  </Button>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </PageContainer>
  )
}

function ProviderEditor({
  provider,
  onSaved,
}: {
  provider?: ProviderConfig
  onSaved: () => void
}) {
  const editing = !!provider
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState({
    id: provider?.id ?? "",
    name: provider?.name ?? "",
    baseUrl: provider?.baseUrl ?? "",
    apiKey: "",
    icon: provider?.icon ?? "🧩",
  })
  const [models, setModels] = useState<string[]>(provider?.models.map((m) => m.id) ?? [])
  const [modelInput, setModelInput] = useState("")

  const addModel = () => {
    const id = modelInput.trim()
    if (!id) return
    if (models.includes(id)) {
      toast.error("模型已存在")
      return
    }
    setModels([...models, id])
    setModelInput("")
  }

  const removeModel = (id: string) => {
    setModels(models.filter((m) => m !== id))
  }

  const save = async () => {
    if (!form.id) {
      toast.error("请填写供应商 ID")
      return
    }
    try {
      const body: Record<string, unknown> = {
        name: form.name || form.id,
        baseUrl: form.baseUrl || null,
        icon: form.icon,
      }
      if (form.apiKey) body.apiKey = form.apiKey
      await api.upsertProvider(form.id, body)

      // 同步模型：对比现有模型和新列表，增删改
      const oldIds = provider?.models.map((m) => m.id) ?? []
      const toAdd = models.filter((id) => !oldIds.includes(id))
      const toDelete = oldIds.filter((id) => !models.includes(id))

      for (const mid of toAdd) {
        await api.upsertModel(form.id, mid, { name: mid, enabled: true })
      }
      for (const mid of toDelete) {
        await api.deleteModel(form.id, mid)
      }

      toast.success(editing ? "已更新" : "已添加")
      setOpen(false)
      onSaved()
    } catch (e) {
      toast.error(`保存失败：${(e as Error).message}`)
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        {editing ? (
          <Button size="sm" variant="outline" className="gap-1.5">
            <Pencil className="size-3.5" />
            编辑
          </Button>
        ) : (
          <Button className="gap-1.5">
            <Plus className="size-4" />
            添加供应商
          </Button>
        )}
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{editing ? "编辑供应商" : "添加供应商"}</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1.5">
              <Label>ID</Label>
              <Input
                value={form.id}
                disabled={editing}
                onChange={(e) => setForm({ ...form, id: e.target.value })}
                placeholder="如 openai"
              />
            </div>
            <div className="space-y-1.5">
              <Label>显示名</Label>
              <Input
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
                placeholder="如 OpenAI"
              />
            </div>
          </div>
          <div className="space-y-1.5">
            <Label>Base URL</Label>
            <Input
              value={form.baseUrl}
              onChange={(e) => setForm({ ...form, baseUrl: e.target.value })}
              placeholder="https://api.example.com/v1"
            />
          </div>
          <div className="space-y-1.5">
            <Label>API Key {editing && <span className="text-muted-foreground">（留空不修改）</span>}</Label>
            <Input
              type="password"
              value={form.apiKey}
              onChange={(e) => setForm({ ...form, apiKey: e.target.value })}
              placeholder="sk-..."
            />
          </div>
          <div className="space-y-1.5">
            <Label>可用模型</Label>
            <div className="flex gap-2">
              <Input
                value={modelInput}
                onChange={(e) => setModelInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault()
                    addModel()
                  }
                }}
                placeholder="输入模型 ID，如 gpt-4o"
                className="flex-1"
              />
              <Button type="button" variant="outline" onClick={addModel} className="shrink-0">
                <Plus className="size-4" />
                添加
              </Button>
            </div>
            {models.length > 0 && (
              <div className="flex flex-wrap gap-1.5 pt-1">
                {models.map((id) => (
                  <Badge key={id} variant="secondary" className="font-mono gap-1 pr-1">
                    {id}
                    <button
                      type="button"
                      onClick={() => removeModel(id)}
                      className="ml-0.5 rounded-full p-0.5 hover:bg-destructive/20 transition-colors"
                    >
                      <X className="size-3" />
                    </button>
                  </Badge>
                ))}
              </div>
            )}
          </div>
        </div>
        <DialogFooter>
          <Button onClick={save}>保存</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
