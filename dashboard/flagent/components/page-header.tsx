import { cn } from "@/lib/utils"

export function PageHeader({
  title,
  description,
  emoji,
  action,
  className,
}: {
  title: string
  description?: string
  emoji?: string
  action?: React.ReactNode
  className?: string
}) {
  return (
    <div className={cn("flex flex-wrap items-end justify-between gap-3", className)}>
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-extrabold tracking-tight">
          {emoji && <span className="text-2xl">{emoji}</span>}
          {title}
        </h1>
        {description && <p className="mt-1 text-sm text-muted-foreground">{description}</p>}
      </div>
      {action}
    </div>
  )
}

export function PageContainer({ children }: { children: React.ReactNode }) {
  return <div className="mx-auto max-w-6xl space-y-6 px-6 py-8">{children}</div>
}
