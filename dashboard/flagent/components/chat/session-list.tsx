"use client"

import { useEffect, useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
  MessageSquarePlus,
  MoreVertical,
  PanelLeftClose,
  PanelLeftOpen,
  Pencil,
  Trash,
  Trash2,
} from "lucide-react"
import { toast } from "sonner"

import { Button } from "@/components/ui/button"
import { ConfirmDialog, InputDialog } from "@/components/ui/confirm-dialog"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Skeleton } from "@/components/ui/skeleton"
import { api } from "@/lib/api"
import { cn } from "@/lib/utils"

const COLLAPSE_KEY = "flagent.sessionList.collapsed"

export function SessionList({
  activeId,
  onSelect,
  onNew,
}: {
  activeId?: string
  onSelect: (id: string) => void
  onNew: () => void
}) {
  const qc = useQueryClient()
  const { data, isLoading } = useQuery({ queryKey: ["sessions"], queryFn: () => api.sessions() })

  const [collapsed, setCollapsed] = useState(false)
  // 初始化：从 localStorage 恢复折叠状态
  useEffect(() => {
    setCollapsed(localStorage.getItem(COLLAPSE_KEY) === "1")
  }, [])
  const toggleCollapsed = () => {
    setCollapsed((c) => {
      const next = !c
      localStorage.setItem(COLLAPSE_KEY, next ? "1" : "0")
      return next
    })
  }

  const del = useMutation({
    mutationFn: (id: string) => api.deleteSession(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["sessions"] })
      toast.success("已删除会话")
    },
  })

  const rename = useMutation({
    mutationFn: ({ id, title }: { id: string; title: string }) => api.renameSession(id, title),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["sessions"] }),
  })

  const clearAll = useMutation({
    mutationFn: () => api.clearSessions(),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["sessions"] })
      toast.success(res.message || "已清空全部对话")
      onNew()
    },
    onError: (e) => toast.error(`清空失败：${(e as Error).message}`),
  })

  const sessions = data?.items ?? []

  // ---- 弹窗状态 ----
  const [renameTarget, setRenameTarget] = useState<{ id: string; title: string } | null>(null)
  const [clearConfirmOpen, setClearConfirmOpen] = useState(false)

  // ---- 折叠态：窄条 ----
  if (collapsed) {
    return (
      <div className="flex h-full w-[3.25rem] shrink-0 flex-col items-center gap-2 border-r border-border/50 py-3">
        <Button variant="ghost" size="icon" title="展开对话列表" onClick={toggleCollapsed}>
          <PanelLeftOpen className="size-4" />
        </Button>
        <Button variant="ghost" size="icon" title="新对话" onClick={onNew}>
          <MessageSquarePlus className="size-4" />
        </Button>
      </div>
    )
  }

  // ---- 展开态 ----
  return (
    <div className="flex h-full w-[15rem] shrink-0 flex-col gap-2 border-r border-border/50 p-3">
      <div className="flex items-center gap-1">
        <Button onClick={onNew} className="flex-1 gap-2 rounded-2xl">
          <MessageSquarePlus className="size-4" />
          新对话
        </Button>
        <Button
          variant="ghost"
          size="icon"
          title="收起对话列表"
          onClick={toggleCollapsed}
        >
          <PanelLeftClose className="size-4" />
        </Button>
      </div>
      <ScrollArea className="flex-1">
        <div className="flex flex-col gap-1 pr-1">
          {isLoading &&
            Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-12 w-full" />)}
          {!isLoading && sessions.length === 0 && (
            <p className="px-2 py-6 text-center text-xs text-muted-foreground">
              还没有对话，开始第一句吧 🌸
            </p>
          )}
          {sessions.map((s) => (
            <div
              key={s.sessionId}
              className={cn(
                "group flex items-center gap-1 rounded-2xl px-3 py-2 text-sm transition-colors",
                activeId === s.sessionId ? "bg-primary/12 font-semibold" : "hover:bg-muted"
              )}
            >
              <button
                onClick={() => onSelect(s.sessionId)}
                className="min-w-0 flex-1 text-left"
              >
                <div className="truncate">{s.title || "新对话"}</div>
                <div className="truncate text-[0.7rem] text-muted-foreground">
                  {s.totalTokens.toLocaleString()} tokens · {s.messageCount} 条
                </div>
              </button>
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button
                    variant="ghost"
                    size="icon-xs"
                    className="opacity-0 group-hover:opacity-100"
                  >
                    <MoreVertical className="size-3.5" />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem
                    onClick={() => setRenameTarget({ id: s.sessionId, title: s.title || "" })}
                  >
                    <Pencil className="size-3.5" /> 重命名
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    className="text-destructive focus:text-destructive"
                    onClick={() => del.mutate(s.sessionId)}
                  >
                    <Trash2 className="size-3.5" /> 删除
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          ))}
        </div>
      </ScrollArea>

      {sessions.length > 0 && (
        <Button
          variant="ghost"
          size="sm"
          className="gap-1.5 text-xs text-destructive hover:text-destructive"
          disabled={clearAll.isPending}
          onClick={() => setClearConfirmOpen(true)}
        >
          <Trash className="size-3.5" /> 清空全部对话
        </Button>
      )}

      {/* 重命名弹窗 */}
      <InputDialog
        open={!!renameTarget}
        onOpenChange={(open) => { if (!open) setRenameTarget(null) }}
        title="重命名会话"
        defaultValue={renameTarget?.title || ""}
        placeholder="输入新名称"
        onSubmit={(title) => {
          if (renameTarget && title.trim()) rename.mutate({ id: renameTarget.id, title: title.trim() })
        }}
      />

      {/* 清空确认弹窗 */}
      <ConfirmDialog
        open={clearConfirmOpen}
        onOpenChange={setClearConfirmOpen}
        title="清空全部对话"
        description={`确定清空全部 ${sessions.length} 个对话？此操作不可恢复。`}
        confirmLabel="清空"
        variant="destructive"
        onConfirm={() => clearAll.mutate()}
      />
    </div>
  )
}
