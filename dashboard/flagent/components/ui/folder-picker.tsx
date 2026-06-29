"use client"

import { useQuery } from "@tanstack/react-query"
import { ChevronRight, Folder, FolderOpen, Loader2 } from "lucide-react"
import { useEffect, useState } from "react"

import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { ScrollArea } from "@/components/ui/scroll-area"
import { api } from "@/lib/api"

interface FolderPickerProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onSelect: (path: string) => void
  initialPath?: string
}

export function FolderPicker({
  open,
  onOpenChange,
  onSelect,
  initialPath = "/",
}: FolderPickerProps) {
  const [currentPath, setCurrentPath] = useState(initialPath)
  const [inputValue, setInputValue] = useState(initialPath)

  // 打开时重置到初始路径
  useEffect(() => {
    if (open) {
      setCurrentPath(initialPath)
      setInputValue(initialPath)
    }
  }, [open, initialPath])

  const { data, isLoading, error } = useQuery({
    queryKey: ["listDir", currentPath],
    queryFn: () => api.listDir(currentPath),
    enabled: open,
  })

  const navigateTo = (path: string) => {
    setCurrentPath(path)
    setInputValue(path)
  }

  const handleInputKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") {
      e.preventDefault()
      const trimmed = inputValue.trim()
      if (trimmed) navigateTo(trimmed)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>选择目录</DialogTitle>
        </DialogHeader>

        {/* 路径输入 */}
        <div className="flex items-center gap-2">
          <Folder className="size-4 shrink-0 text-muted-foreground" />
          <Input
            value={inputValue}
            onChange={(e) => setInputValue(e.target.value)}
            onKeyDown={handleInputKeyDown}
            placeholder="/path/to/directory"
            className="text-sm"
          />
        </div>

        {/* 面包屑 */}
        {data && (
          <div className="flex items-center gap-1 text-xs text-muted-foreground overflow-x-auto">
            {data.current.split("/").filter(Boolean).map((segment, i, arr) => {
              const segPath = "/" + arr.slice(0, i + 1).join("/")
              return (
                <span key={segPath} className="flex items-center gap-1 shrink-0">
                  {i > 0 && <ChevronRight className="size-3" />}
                  <button
                    className="hover:text-foreground transition-colors cursor-pointer"
                    onClick={() => navigateTo(segPath)}
                  >
                    {segment}
                  </button>
                </span>
              )
            })}
          </div>
        )}

        {/* 目录列表 */}
        <ScrollArea className="h-64 rounded-lg border bg-muted/30">
          {isLoading ? (
            <div className="flex items-center justify-center h-full">
              <Loader2 className="size-5 animate-spin text-muted-foreground" />
            </div>
          ) : error ? (
            <div className="flex items-center justify-center h-full text-sm text-destructive">
              无法读取目录
            </div>
          ) : data ? (
            <div className="p-1">
              {/* 上级目录 */}
              {data.parent && (
                <button
                  className="flex w-full items-center gap-2 rounded-md px-3 py-2 text-sm hover:bg-accent transition-colors cursor-pointer"
                  onClick={() => navigateTo(data.parent!)}
                >
                  <FolderOpen className="size-4 shrink-0 text-muted-foreground" />
                  <span>..</span>
                </button>
              )}
              {/* 子目录列表 */}
              {data.entries.length === 0 && !data.parent ? (
                <div className="flex items-center justify-center h-20 text-sm text-muted-foreground">
                  空目录
                </div>
              ) : (
                data.entries.map((entry) => (
                  <button
                    key={entry.path}
                    className="flex w-full items-center gap-2 rounded-md px-3 py-2 text-sm hover:bg-accent transition-colors cursor-pointer"
                    onClick={() => navigateTo(entry.path)}
                  >
                    <Folder className="size-4 shrink-0 text-muted-foreground" />
                    <span className="truncate">{entry.name}</span>
                  </button>
                ))
              )}
            </div>
          ) : null}
        </ScrollArea>

        <DialogFooter>
          <Button
            onClick={() => {
              onSelect(data?.current || inputValue)
              onOpenChange(false)
            }}
          >
            选择此目录
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
