"use client"

import { useEffect, useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { toast } from "sonner"

import { Mascot } from "@/components/mascot"
import { PageContainer, PageHeader } from "@/components/page-header"
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select } from "@/components/ui/select"
import { api } from "@/lib/api"
import { useAuth } from "@/lib/auth"

export default function ProfilePage() {
  const { user, refresh } = useAuth()
  const [displayName, setDisplayName] = useState("")
  const [avatar, setAvatar] = useState("")
  const [defaultModel, setDefaultModel] = useState("")
  const [saving, setSaving] = useState(false)

  const { data: models } = useQuery({ queryKey: ["modelRefs"], queryFn: () => api.modelRefs(true) })
  const { data: usage } = useQuery({ queryKey: ["usage", 30], queryFn: () => api.usageSummary(30) })

  useEffect(() => {
    if (user) {
      setDisplayName(user.displayName || "")
      setAvatar(user.avatar || "")
      const dp = user.preferences.defaultProvider
      const dm = user.preferences.defaultModel
      setDefaultModel(dp && dm ? `${dp}::${dm}` : "")
    }
  }, [user])

  const save = async () => {
    setSaving(true)
    try {
      const [provider, model] = defaultModel.split("::")
      await api.updateMe({
        displayName,
        avatar: avatar || null,
        preferences: {
          ...user!.preferences,
          defaultProvider: provider || null,
          defaultModel: model || null,
        },
      })
      await refresh()
      toast.success("已保存 🌟")
    } catch (e) {
      toast.error(`保存失败：${(e as Error).message}`)
    } finally {
      setSaving(false)
    }
  }

  return (
    <PageContainer>
      <PageHeader title="我的" emoji="🐣" description="个人信息与偏好设置" />

      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>个人信息</CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex items-center gap-4">
              <Avatar className="size-16">
                {avatar ? <AvatarImage src={avatar} alt={displayName} /> : null}
                <AvatarFallback className="text-xl">
                  {(displayName || user?.username || "F")[0]?.toUpperCase()}
                </AvatarFallback>
              </Avatar>
              <div>
                <div className="flex items-center gap-2 text-lg font-bold">
                  {user?.username}
                  <Badge variant={user?.role === "admin" ? "default" : "secondary"}>
                    {user?.role === "admin" ? "管理员" : "用户"}
                  </Badge>
                </div>
                <div className="text-xs text-muted-foreground">
                  注册于 {user?.createdAt?.slice(0, 10) || "—"}
                </div>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <Label>昵称</Label>
                <Input value={displayName} onChange={(e) => setDisplayName(e.target.value)} />
              </div>
              <div className="space-y-1.5">
                <Label>头像 URL</Label>
                <Input
                  value={avatar}
                  onChange={(e) => setAvatar(e.target.value)}
                  placeholder="https://…"
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <Label>默认模型</Label>
              <Select value={defaultModel} onChange={(e) => setDefaultModel(e.target.value)}>
                <option value="">不设置</option>
                {models?.items.map((r) => (
                  <option key={`${r.providerId}::${r.modelId}`} value={`${r.providerId}::${r.modelId}`}>
                    {r.providerName} · {r.modelName}
                  </option>
                ))}
              </Select>
            </div>

            <Button onClick={save} disabled={saving}>
              {saving ? "保存中…" : "保存修改"}
            </Button>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>近 30 天概览</CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex flex-col items-center gap-2 py-2">
              <Mascot mood="happy" size={72} />
              <p className="text-sm text-muted-foreground">继续加油呀！</p>
            </div>
            <Stat label="总调用" value={(usage?.totalCalls ?? 0).toLocaleString()} />
            <Stat label="总 Token" value={(usage?.totalTokens ?? 0).toLocaleString()} />
            <Stat label="预估花费" value={`¥${(usage?.totalCost ?? 0).toFixed(2)}`} />
          </CardContent>
        </Card>
      </div>
    </PageContainer>
  )
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between rounded-2xl bg-muted/50 px-4 py-2.5">
      <span className="text-sm text-muted-foreground">{label}</span>
      <span className="font-bold">{value}</span>
    </div>
  )
}
