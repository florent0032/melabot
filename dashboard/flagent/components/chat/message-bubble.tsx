"use client"

import { useCallback, useState } from "react"
import { AlertTriangle, Check, ChevronDown, Copy, Wrench } from "lucide-react"

import { Markdown } from "@/components/chat/markdown"
import { Mascot } from "@/components/mascot"
import { Avatar, AvatarFallback } from "@/components/ui/avatar"
import { Badge } from "@/components/ui/badge"
import type { MessageBlock, MessageDTO } from "@/lib/types"
import { cn } from "@/lib/utils"

function CopyButton({ text, className }: { text: string; className?: string }) {
  const [copied, setCopied] = useState(false)

  const handleCopy = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch {
      // fallback for older browsers
      const textarea = document.createElement("textarea")
      textarea.value = text
      document.body.appendChild(textarea)
      textarea.select()
      document.execCommand("copy")
      document.body.removeChild(textarea)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    }
  }, [text])

  return (
    <button
      type="button"
      onClick={handleCopy}
      className={cn(
        "inline-flex items-center justify-center rounded-md p-1 transition-colors",
        "text-muted-foreground/60 hover:text-muted-foreground hover:bg-muted/50",
        className
      )}
      title={copied ? "已复制" : "复制"}
    >
      {copied ? <Check className="size-3.5 text-green-500" /> : <Copy className="size-3.5" />}
    </button>
  )
}

function ToolCallCard({
  name,
  input,
  result,
  isError,
}: {
  name: string
  input?: Record<string, unknown>
  result?: unknown
  isError?: boolean
}) {
  const [open, setOpen] = useState(false)
  return (
    <div
      className={cn(
        "my-1.5 overflow-hidden rounded-2xl border bg-muted/40 text-xs",
        isError ? "border-destructive/40" : "border-border/70"
      )}
    >
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center gap-2 px-3 py-2 font-semibold transition-colors hover:bg-muted/70"
      >
        {isError ? (
          <AlertTriangle className="size-3.5 text-destructive" />
        ) : (
          <Wrench className="size-3.5 text-sky-500" />
        )}
        <span>调用工具</span>
        <Badge variant={isError ? "danger" : "secondary"} className="font-mono">
          {name}
        </Badge>
        <ChevronDown className={cn("ml-auto size-3.5 transition-transform", open && "rotate-180")} />
      </button>
      {open && (
        <div className="space-y-2 border-t border-border/60 px-3 py-2">
          {input !== undefined && (
            <div>
              <div className="mb-1 text-[0.7rem] text-muted-foreground">入参</div>
              <pre className="overflow-x-auto rounded-xl bg-background/70 p-2 font-mono">
                {JSON.stringify(input, null, 2)}
              </pre>
            </div>
          )}
          {result !== undefined && (
            <div>
              <div className="mb-1 text-[0.7rem] text-muted-foreground">结果</div>
              <pre className="max-h-60 overflow-auto rounded-xl bg-background/70 p-2 font-mono">
                {typeof result === "string" ? result : JSON.stringify(result, null, 2)}
              </pre>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function renderBlocks(blocks: MessageBlock[]) {
  const out: React.ReactNode[] = []
  const toolResults = new Map<string, { content: unknown; isError: boolean }>()
  for (const b of blocks) {
    if (b.type === "tool_result") {
      toolResults.set(b.toolCallId, { content: b.content, isError: b.isError })
    }
  }
  blocks.forEach((b, i) => {
    if (b.type === "text" && b.text.trim()) {
      out.push(<Markdown key={i}>{b.text}</Markdown>)
    } else if (b.type === "thinking" && b.text.trim()) {
      out.push(
        <div key={i} className="rounded-xl bg-muted/50 px-3 py-2 text-xs text-muted-foreground italic">
          💭 {b.text}
        </div>
      )
    } else if (b.type === "tool_use") {
      const res = toolResults.get(b.id)
      out.push(
        <ToolCallCard
          key={i}
          name={b.name}
          input={b.input}
          result={res?.content}
          isError={res?.isError}
        />
      )
    }
  })
  return out
}

function extractText(blocks: MessageBlock[]): string {
  return blocks
    .filter((b): b is { type: "text"; text: string } => b.type === "text")
    .map((b) => b.text)
    .join("")
}

export function MessageBubble({ message }: { message: MessageDTO }) {
  const isUser = message.role === "user"
  // tool 角色的结果已并入相邻 assistant 的 tool_use 卡片；单独的 tool 消息不再渲染气泡
  if (message.role === "tool") return null

  const textContent = extractText(message.blocks)

  return (
    <div className={cn("group/msg flex w-full gap-3", isUser ? "flex-row-reverse" : "flex-row")}>
      {isUser ? (
        <Avatar className="size-9 shrink-0">
          <AvatarFallback className="bg-accent text-accent-foreground">🧑</AvatarFallback>
        </Avatar>
      ) : (
        <div className="shrink-0">
          <Mascot mood="idle" size={36} />
        </div>
      )}
      <div className="flex max-w-[78%] flex-col gap-1">
        <div
          className={cn(
            "rounded-3xl px-4 py-2.5 shadow-sm",
            isUser
              ? "rounded-tr-md bg-primary text-primary-foreground"
              : "rounded-tl-md border border-border/70 bg-card"
          )}
        >
          {isUser ? (
            <div className="text-sm leading-relaxed whitespace-pre-wrap break-words">{textContent}</div>
          ) : (
            <div className="space-y-1">{renderBlocks(message.blocks)}</div>
          )}
        </div>
        {/* 操作栏：悬停消息时显示在气泡下方 */}
        {textContent && (
          <div
            className={cn(
              "flex items-center gap-0.5 opacity-0 transition-opacity group-hover/msg:opacity-100",
              isUser ? "justify-end" : "justify-start"
            )}
          >
            <CopyButton text={textContent} />
          </div>
        )}
      </div>
    </div>
  )
}
