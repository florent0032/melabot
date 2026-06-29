"use client"

import Link from "next/link"
import { usePathname } from "next/navigation"
import {
  LogOut,
  MessageCircleHeart,
  Moon,
  Server,
  Sparkles,
  Sun,
  User2,
  Wand2,
} from "lucide-react"
import { useTheme } from "next-themes"

import { Mascot } from "@/components/mascot"
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar"
import { Button } from "@/components/ui/button"
import { useAuth } from "@/lib/auth"
import { cn } from "@/lib/utils"

const NAV = [
  { href: "/chat", label: "聊天", icon: MessageCircleHeart, emoji: "💬" },
  { href: "/usage", label: "用量", icon: Sparkles, emoji: "📊" },
  { href: "/providers", label: "供应商", icon: Server, emoji: "🛰️" },
  { href: "/advanced", label: "高级", icon: Wand2, emoji: "🧪" },
  { href: "/profile", label: "我的", icon: User2, emoji: "🐣" },
]

export function Sidebar() {
  const pathname = usePathname()
  const { user, logout } = useAuth()
  const { resolvedTheme, setTheme } = useTheme()

  return (
    <aside className="glass sticky top-0 flex h-svh w-[16rem] shrink-0 flex-col gap-3 border-r border-border/60 px-4 py-5">
      <Link href="/chat" className="flex items-center gap-3 px-2">
        <Mascot mood="happy" size={48} />
        <div className="leading-tight">
          <div className="text-lg font-extrabold tracking-tight">MelaBot</div>
          <div className="text-xs text-muted-foreground">Mela Mela! 🍈</div>
        </div>
      </Link>

      <nav className="mt-3 flex flex-1 flex-col gap-1.5">
        {NAV.map((item) => {
          const active = pathname === item.href || pathname.startsWith(item.href + "/")
          const Icon = item.icon
          return (
            <Link
              key={item.href}
              href={item.href}
              className={cn(
                "group flex items-center gap-3 rounded-2xl px-3 py-2.5 text-sm font-semibold transition-all",
                active
                  ? "bg-primary text-primary-foreground shadow-md shadow-primary/25"
                  : "text-foreground/70 hover:bg-muted hover:text-foreground"
              )}
            >
              <Icon className={cn("size-4.5 transition-transform group-hover:scale-110", active && "drop-shadow")} />
              <span>{item.label}</span>
              <span className="ml-auto text-base opacity-80">{item.emoji}</span>
            </Link>
          )
        })}
      </nav>

      <div className="flex items-center gap-2 rounded-2xl border border-border/60 bg-card/60 p-2">
        <Avatar className="size-9">
          {user?.avatar ? <AvatarImage src={user.avatar} alt={user.displayName} /> : null}
          <AvatarFallback>{(user?.displayName || user?.username || "F")[0]?.toUpperCase()}</AvatarFallback>
        </Avatar>
        <div className="min-w-0 flex-1 leading-tight">
          <div className="truncate text-sm font-bold">{user?.displayName || user?.username || "本地用户"}</div>
          <div className="truncate text-xs text-muted-foreground">{user?.role === "admin" ? "管理员" : "用户"}</div>
        </div>
        <Button
          variant="ghost"
          size="icon-sm"
          onClick={() => setTheme(resolvedTheme === "dark" ? "light" : "dark")}
          title="切换主题 (D)"
        >
          {resolvedTheme === "dark" ? <Sun className="size-4" /> : <Moon className="size-4" />}
        </Button>
        <Button variant="ghost" size="icon-sm" onClick={logout} title="退出登录">
          <LogOut className="size-4" />
        </Button>
      </div>
    </aside>
  )
}
