import { Sparkles } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { cn } from "@/lib/utils"

/** 用于尚未实现的能力：友好提示「实现中」而非报错。 */
export function ComingSoon({ className, label = "实现中" }: { className?: string; label?: string }) {
  return (
    <Badge variant="warning" className={cn("gap-1", className)}>
      <Sparkles className="size-3" />
      {label}
    </Badge>
  )
}

export function ComingSoonCard({ title, desc }: { title: string; desc: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 rounded-3xl border border-dashed border-border/80 bg-muted/30 p-10 text-center">
      <div className="text-4xl animate-float">🚧</div>
      <div className="text-base font-bold">{title}</div>
      <p className="max-w-sm text-sm text-muted-foreground">{desc}</p>
      <ComingSoon label="即将上线" />
    </div>
  )
}
