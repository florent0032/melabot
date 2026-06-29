"use client"

import { Brain, Loader2, PlugZap, Save, Sparkles, Wrench } from "lucide-react"

import { Mascot } from "@/components/mascot"
import { cn } from "@/lib/utils"

export type ChatPhase =
  | "idle"
  | "preparing"
  | "thinking"
  | "generating"
  | "tool_calling"
  | "reconnecting"
  | "persisting"
  | "compacting"
  | "done"

export interface ChatStatus {
  phase: ChatPhase
  detail?: string
  tool?: string
  attempt?: number
}

const PHASE_TEXT: Record<ChatPhase, string> = {
  idle: "",
  preparing: "正在准备…",
  thinking: "思考中…",
  generating: "生成中…",
  tool_calling: "调用工具中…",
  reconnecting: "重新连接中…",
  persisting: "存入记忆中…",
  compacting: "压缩记忆中…",
  done: "完成啦",
}

function moodFor(phase: ChatPhase) {
  switch (phase) {
    case "thinking":
    case "preparing":
    case "compacting":
      return "thinking" as const
    case "tool_calling":
    case "persisting":
      return "working" as const
    case "reconnecting":
      return "thinking" as const
    case "generating":
      return "happy" as const
    default:
      return "idle" as const
  }
}

export function StatusIndicator({ status }: { status: ChatStatus }) {
  if (status.phase === "idle" || status.phase === "done") return null

  const label =
    status.phase === "reconnecting"
      ? `重新连接中…（第 ${status.attempt ?? 1} 次）`
      : status.phase === "tool_calling"
        ? // 优先用后端的友好文案（如「查询门店中…/阅读文件中…」），否则回退工具名
          status.detail || (status.tool ? `正在调用「${status.tool}」工具…` : PHASE_TEXT[status.phase])
        : status.detail || PHASE_TEXT[status.phase]

  const Icon =
    status.phase === "tool_calling"
      ? Wrench
      : status.phase === "reconnecting"
        ? PlugZap
        : status.phase === "generating"
          ? Sparkles
          : status.phase === "persisting"
            ? Save
            : status.phase === "compacting"
              ? Brain
              : Loader2

  return (
    <div className="flex items-center gap-3">
      <Mascot mood={moodFor(status.phase)} size={40} />
      <div
        className={cn(
          "flex items-center gap-2 rounded-2xl border border-border/60 bg-card/80 px-3.5 py-2 text-sm font-semibold shadow-sm",
          status.phase === "reconnecting" && "border-amber-400/50 text-amber-600 dark:text-amber-400",
          status.phase === "tool_calling" && "border-sky-400/40 text-sky-600 dark:text-sky-400"
        )}
      >
        <Icon className={cn("size-4", status.phase !== "generating" && "animate-spin")} />
        <span>{label}</span>
        <span className="flex items-center gap-0.5 pl-0.5 text-primary">
          <span className="typing-dot" />
          <span className="typing-dot" />
          <span className="typing-dot" />
        </span>
      </div>
    </div>
  )
}
