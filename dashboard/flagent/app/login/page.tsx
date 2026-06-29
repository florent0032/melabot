"use client"

import { useRouter } from "next/navigation"
import { useState } from "react"
import { toast } from "sonner"

import { Mascot } from "@/components/mascot"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { useAuth } from "@/lib/auth"

export default function AuthPage() {
  const router = useRouter()
  const { login, register } = useAuth()
  const [mode, setMode] = useState<"login" | "register">("login")
  const [username, setUsername] = useState("")
  const [password, setPassword] = useState("")
  const [displayName, setDisplayName] = useState("")
  const [loading, setLoading] = useState(false)

  const submit = async () => {
    if (!username || !password) return toast.error("请填写用户名和密码")
    setLoading(true)
    try {
      if (mode === "login") await login(username, password)
      else await register(username, password, displayName)
      toast.success(mode === "login" ? "欢迎回来！" : "注册成功，欢迎～")
      router.push("/chat")
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="flex min-h-svh items-center justify-center p-6">
      <Card className="w-full max-w-md">
        <CardContent className="space-y-5 p-8">
          <div className="flex flex-col items-center gap-3 text-center">
            <Mascot mood="happy" size={88} />
            <div>
              <h1 className="text-2xl font-extrabold tracking-tight">MelaBot</h1>
              <p className="text-sm text-muted-foreground">
                {mode === "login" ? "登录你的 Agent 控制台" : "创建一个新账户"}
              </p>
            </div>
          </div>

          <div className="space-y-3">
            <div className="space-y-1.5">
              <Label>用户名</Label>
              <Input
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="your_name"
                onKeyDown={(e) => e.key === "Enter" && submit()}
              />
            </div>
            {mode === "register" && (
              <div className="space-y-1.5">
                <Label>昵称（可选）</Label>
                <Input
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  placeholder="小可爱"
                />
              </div>
            )}
            <div className="space-y-1.5">
              <Label>密码</Label>
              <Input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••"
                onKeyDown={(e) => e.key === "Enter" && submit()}
              />
            </div>
          </div>

          <Button onClick={submit} disabled={loading} className="w-full" size="lg">
            {loading ? "请稍候…" : mode === "login" ? "登录" : "注册"}
          </Button>

          <div className="text-center text-sm text-muted-foreground">
            {mode === "login" ? "还没有账户？" : "已有账户？"}
            <button
              className="ml-1 font-semibold text-primary hover:underline"
              onClick={() => setMode(mode === "login" ? "register" : "login")}
            >
              {mode === "login" ? "去注册" : "去登录"}
            </button>
          </div>

          <p className="text-center text-xs text-muted-foreground">
            本地模式下可直接进入而无需登录 ·{" "}
            <button className="text-primary hover:underline" onClick={() => router.push("/chat")}>
              跳过
            </button>
          </p>
        </CardContent>
      </Card>
    </div>
  )
}
