"use client"

import { useEffect, useRef, useState } from "react"
import { useQueryClient } from "@tanstack/react-query"
import { ArrowUp, Square } from "lucide-react"

import { MessageBubble } from "@/components/chat/message-bubble"
import { ModelPicker } from "@/components/chat/model-picker"
import { SessionList } from "@/components/chat/session-list"
import { StatusIndicator } from "@/components/chat/status-indicator"
import { Mascot } from "@/components/mascot"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { useChat } from "@/hooks/use-chat"
import { api } from "@/lib/api"
import { useAuth } from "@/lib/auth"

interface SkillSuggestion {
  id: string
  name: string
  description: string
  icon?: string
}

const SUGGESTIONS = [
  "用三句话介绍一下你自己 🐣",
  "帮我写一首关于春天的小诗 🌸",
  "解释一下什么是 ReAct agent",
  "给我的周末安排三个有趣的计划 🎈",
]

export function ChatView({ initialSessionId }: { initialSessionId?: string }) {
  const qc = useQueryClient()
  const { user } = useAuth()
  const { messages, status, streaming, sessionId, send, stop, reset, setSessionId } =
    useChat(initialSessionId)
  const [input, setInput] = useState("")
  // Slash command 自动补全
  const [skillSuggestions, setSkillSuggestions] = useState<SkillSuggestion[]>([])
  const [showSuggestions, setShowSuggestions] = useState(false)
  // 是否由用户手动选过模型；手动选过后就不再被默认值覆盖
  const [pickTouched, setPickTouched] = useState(false)
  const [pick, setPick] = useState<{ provider?: string; model?: string }>({})
  const scrollRef = useRef<HTMLDivElement>(null)
  const endRef = useRef<HTMLDivElement>(null)

  // 用「我的」里设置的默认模型初始化聊天界面的模型选择
  useEffect(() => {
    if (pickTouched) return
    const dp = user?.preferences.defaultProvider
    const dm = user?.preferences.defaultModel
    if (dp && dm) setPick({ provider: dp, model: dm })
  }, [user, pickTouched])

  // 切换会话时加载历史
  useEffect(() => {
    if (!initialSessionId) {
      reset([], undefined)
      return
    }
    void (async () => {
      try {
        const res = await api.messages(initialSessionId)
        reset(res.items, initialSessionId)
      } catch {
        reset([], initialSessionId)
      }
    })()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialSessionId])

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" })
  }, [messages, status])

  // 流式产生新 sessionId 后刷新会话列表
  useEffect(() => {
    if (sessionId) qc.invalidateQueries({ queryKey: ["sessions"] })
  }, [sessionId, qc])

  const handleSend = async () => {
    const text = input.trim()
    if (!text || streaming) return
    setInput("")
    setShowSuggestions(false)
    await send(text, { provider: pick.provider, model: pick.model })
  }

  // Slash command 输入检测
  const handleInputChange = (value: string) => {
    setInput(value)
    if (value.startsWith("/")) {
      const prefix = value.slice(1).split(/\s/)[0]
      api.skillAutocomplete(prefix).then((skills) => {
        setSkillSuggestions(skills)
        setShowSuggestions(skills.length > 0)
      }).catch(() => setSkillSuggestions([]))
    } else {
      setShowSuggestions(false)
    }
  }

  const selectSkill = (skill: SkillSuggestion) => {
    setInput(`/${skill.id} `)
    setShowSuggestions(false)
  }

  const empty = messages.length === 0

  return (
    <div className="flex h-svh">
      <SessionList
        activeId={sessionId}
        onSelect={(id) => {
          setSessionId(id)
          window.history.pushState(null, "", `/chat/${id}`)
          void (async () => {
            const res = await api.messages(id)
            reset(res.items, id)
          })()
        }}
        onNew={() => {
          reset([], undefined)
          window.history.pushState(null, "", "/chat")
        }}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        {/* 顶栏 */}
        <header className="flex items-center justify-between gap-3 border-b border-border/50 px-5 py-3">
          <div className="flex items-center gap-2">
            <Mascot mood={streaming ? "working" : "happy"} size={36} />
            <div>
              <div className="text-sm font-bold">MelaBot 助手</div>
              <div className="text-xs text-muted-foreground">
                {streaming ? "正在忙碌中…" : "随时待命 ✨"}
              </div>
            </div>
          </div>
          <ModelPicker
            value={pick.provider && pick.model ? `${pick.provider}::${pick.model}` : ""}
            onChange={(provider, model) => {
              setPickTouched(true)
              setPick({ provider, model })
            }}
          />
        </header>

        {/* 消息区 */}
        <div ref={scrollRef} className="flex-1 overflow-y-auto px-5 py-6">
          <div className="mx-auto flex max-w-3xl flex-col gap-5">
            {empty && (
              <div className="flex flex-col items-center gap-5 py-12 text-center">
                <Mascot mood="happy" size={96} />
                <div>
                  <h2 className="text-xl font-extrabold">嗨，我是 MelaBot！</h2>
                  <p className="mt-1 text-sm text-muted-foreground">
                    问我任何问题，我会努力帮你～
                  </p>
                </div>
                <div className="grid w-full max-w-xl grid-cols-1 gap-2 sm:grid-cols-2">
                  {SUGGESTIONS.map((s) => (
                    <button
                      key={s}
                      onClick={() => setInput(s)}
                      className="rounded-2xl border border-border/70 bg-card/70 px-4 py-3 text-left text-sm transition-all hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-md"
                    >
                      {s}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {messages.map((m, i) => (
              <MessageBubble key={i} message={m} />
            ))}

            {status.phase !== "idle" && status.phase !== "done" && (
              <div className="pl-12">
                <StatusIndicator status={status} />
              </div>
            )}
            <div ref={endRef} />
          </div>
        </div>

        {/* 输入区 */}
        <div className="border-t border-border/50 px-5 py-4">
          <div className="mx-auto max-w-3xl">
            {/* Slash command 自动补全面板 */}
            {showSuggestions && skillSuggestions.length > 0 && (
              <div className="mb-2 overflow-hidden rounded-xl border border-border/60 bg-card shadow-lg">
                {skillSuggestions.map((s) => (
                  <button
                    key={s.id}
                    className="flex w-full items-center gap-3 px-4 py-2.5 text-left transition-colors hover:bg-muted/60"
                    onMouseDown={(e) => {
                      e.preventDefault()
                      selectSkill(s)
                    }}
                  >
                    <span className="text-lg">{s.icon ?? "✨"}</span>
                    <div className="min-w-0 flex-1">
                      <div className="text-sm font-medium">{s.name}</div>
                      <div className="truncate text-xs text-muted-foreground">
                        {s.description}
                      </div>
                    </div>
                    <span className="shrink-0 font-mono text-xs text-muted-foreground">
                      /{s.id}
                    </span>
                  </button>
                ))}
              </div>
            )}
            <div className="flex items-end gap-2">
            <Textarea
              value={input}
              onChange={(e) => handleInputChange(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault()
                  void handleSend()
                }
                if (e.key === "Escape") setShowSuggestions(false)
              }}
              placeholder="说点什么吧…（输入 / 可调用技能，Enter 发送）"
              className="max-h-40 min-h-[52px] flex-1 resize-none rounded-3xl"
              rows={1}
            />
            {streaming ? (
              <Button
                onClick={stop}
                variant="destructive"
                size="icon-lg"
                className="rounded-2xl"
                title="停止生成"
              >
                <Square className="size-4" />
              </Button>
            ) : (
              <Button
                onClick={handleSend}
                disabled={!input.trim()}
                size="icon-lg"
                className="rounded-2xl"
                title="发送"
              >
                <ArrowUp className="size-5" />
              </Button>
            )}
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
