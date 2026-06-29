"use client"

import { cn } from "@/lib/utils"

type Mood = "idle" | "thinking" | "happy" | "working" | "sleeping"

const MOOD_COLOR: Record<Mood, string> = {
  idle: "var(--primary)",
  thinking: "var(--chart-5)",
  happy: "var(--chart-3)",
  working: "var(--chart-2)",
  sleeping: "var(--muted-foreground)",
}

/**
 * Mela —— MelaBot 的吉祥物：一只圆滚滚的小水母/小精灵。
 * 用纯 SVG + CSS 动画实现，按 mood 改变眼睛与浮动节奏。
 */
export function Mascot({
  mood = "idle",
  size = 64,
  className,
}: {
  mood?: Mood
  size?: number
  className?: string
}) {
  const color = MOOD_COLOR[mood]
  const floaty = mood === "working" ? "animate-[float_2.4s_ease-in-out_infinite]" : "animate-float"

  return (
    <div
      className={cn("relative inline-flex", floaty, className)}
      style={{ width: size, height: size }}
      aria-hidden
    >
      <svg viewBox="0 0 100 100" width={size} height={size}>
        <defs>
          <radialGradient id="flbody" cx="50%" cy="35%" r="70%">
            <stop offset="0%" stopColor="white" stopOpacity="0.9" />
            <stop offset="100%" stopColor={color} />
          </radialGradient>
        </defs>
        {/* 身体 */}
        <ellipse cx="50" cy="46" rx="34" ry="32" fill="url(#flbody)" />
        {/* 触手 */}
        {[28, 40, 52, 64, 72].map((x, i) => (
          <path
            key={x}
            d={`M${x} 72 q4 ${i % 2 ? 12 : 8} 0 ${i % 2 ? 18 : 14}`}
            stroke={color}
            strokeWidth="5"
            strokeLinecap="round"
            fill="none"
            opacity="0.8"
          />
        ))}
        {/* 腮红 */}
        <circle cx="34" cy="50" r="5" fill="#ff8fb1" opacity="0.55" />
        <circle cx="66" cy="50" r="5" fill="#ff8fb1" opacity="0.55" />
        {/* 眼睛 */}
        {mood === "sleeping" ? (
          <>
            <path d="M34 44 q5 5 10 0" stroke="#3b2a44" strokeWidth="3" fill="none" strokeLinecap="round" />
            <path d="M56 44 q5 5 10 0" stroke="#3b2a44" strokeWidth="3" fill="none" strokeLinecap="round" />
          </>
        ) : mood === "happy" ? (
          <>
            <path d="M34 46 q5 -6 10 0" stroke="#3b2a44" strokeWidth="3.5" fill="none" strokeLinecap="round" />
            <path d="M56 46 q5 -6 10 0" stroke="#3b2a44" strokeWidth="3.5" fill="none" strokeLinecap="round" />
          </>
        ) : (
          <>
            <circle cx="39" cy="44" r="4.5" fill="#3b2a44" className="origin-center animate-blink" />
            <circle cx="61" cy="44" r="4.5" fill="#3b2a44" className="origin-center animate-blink" />
            <circle cx="40.5" cy="42.5" r="1.4" fill="white" />
            <circle cx="62.5" cy="42.5" r="1.4" fill="white" />
          </>
        )}
        {/* 嘴 */}
        {mood !== "sleeping" && (
          <path d="M46 54 q4 4 8 0" stroke="#3b2a44" strokeWidth="2.5" fill="none" strokeLinecap="round" />
        )}
      </svg>
      {mood === "thinking" && (
        <span className="absolute -top-1 -right-1 text-sm">💭</span>
      )}
      {mood === "working" && (
        <span className="absolute -top-1 -right-1 text-sm">⚙️</span>
      )}
      {mood === "sleeping" && (
        <span className="absolute -top-1 right-0 text-xs">💤</span>
      )}
    </div>
  )
}
