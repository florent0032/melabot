"use client"

import { useCallback, useRef, useState } from "react"

import type { ChatStatus } from "@/components/chat/status-indicator"
import { streamChat } from "@/lib/api"
import type { ChatRequest, MessageBlock, MessageDTO, StreamEvent } from "@/lib/types"

interface SendOptions {
  provider?: string
  model?: string
  systemPrompt?: string
  mcpServers?: string[]
  temperature?: number
}

export function useChat(initialSessionId?: string) {
  const [messages, setMessages] = useState<MessageDTO[]>([])
  const [status, setStatus] = useState<ChatStatus>({ phase: "idle" })
  const [streaming, setStreaming] = useState(false)
  const [sessionId, setSessionId] = useState<string | undefined>(initialSessionId)
  const abortRef = useRef<AbortController | null>(null)

  // 流式累积态
  const liveText = useRef("")
  const liveBlocks = useRef<MessageBlock[]>([])

  const reset = useCallback((msgs: MessageDTO[], sid?: string) => {
    setMessages(msgs)
    setSessionId(sid)
    setStatus({ phase: "idle" })
  }, [])

  const flushAssistant = useCallback(() => {
    const blocks = [...liveBlocks.current]
    if (liveText.current.trim()) {
      blocks.push({ type: "text", text: liveText.current })
    }
    if (blocks.length === 0) return
    const assistant: MessageDTO = { role: "assistant", blocks }
    setMessages((prev) => [...prev, assistant])
    liveText.current = ""
    liveBlocks.current = []
  }, [])

  const stop = useCallback(() => {
    abortRef.current?.abort()
    setStreaming(false)
    setStatus({ phase: "idle" })
  }, [])

  const send = useCallback(
    async (text: string, opts: SendOptions = {}) => {
      if (!text.trim() || streaming) return

      const userMsg: MessageDTO = { role: "user", blocks: [{ type: "text", text }] }
      setMessages((prev) => [...prev, userMsg])
      setStreaming(true)
      setStatus({ phase: "preparing" })
      liveText.current = ""
      liveBlocks.current = []

      const ctrl = new AbortController()
      abortRef.current = ctrl

      const body: ChatRequest = {
        message: text,
        sessionId,
        provider: opts.provider,
        model: opts.model,
        systemPrompt: opts.systemPrompt,
        mcpServers: opts.mcpServers,
        temperature: opts.temperature,
        stream: true,
      }

      // 占位的 assistant 实时气泡
      const placeholder: MessageDTO = { role: "assistant", blocks: [] }
      setMessages((prev) => [...prev, placeholder])

      const updatePlaceholder = () => {
        const blocks = [...liveBlocks.current]
        if (liveText.current) blocks.push({ type: "text", text: liveText.current })
        setMessages((prev) => {
          const next = [...prev]
          next[next.length - 1] = { role: "assistant", blocks }
          return next
        })
      }

      const onEvent = (ev: StreamEvent) => {
        switch (ev.type) {
          case "status":
            setStatus({
              phase: ev.data?.phase ?? "thinking",
              detail: ev.data?.detail,
              tool: ev.data?.tool,
            })
            break
          case "text_delta":
            liveText.current += ev.data?.text ?? ""
            updatePlaceholder()
            break
          case "thinking_delta":
            liveBlocks.current.push({ type: "thinking", text: ev.data?.text ?? "" })
            updatePlaceholder()
            break
          case "tool_call":
            // 把已累积的文本固化为一个 block，再追加工具卡
            if (liveText.current) {
              liveBlocks.current.push({ type: "text", text: liveText.current })
              liveText.current = ""
            }
            liveBlocks.current.push({
              type: "tool_use",
              id: ev.data?.id ?? "",
              name: ev.data?.name ?? "",
              input: ev.data?.input ?? {},
            })
            updatePlaceholder()
            break
          case "tool_result":
            liveBlocks.current.push({
              type: "tool_result",
              name: ev.data?.name ?? "",
              toolCallId: ev.data?.id ?? "",
              content: ev.data?.content,
              isError: !!ev.data?.isError,
            })
            updatePlaceholder()
            break
          case "reconnecting":
            setStatus({ phase: "reconnecting", attempt: ev.data?.attempt })
            break
          case "done":
            if (ev.data?.sessionId) setSessionId(ev.data.sessionId)
            setStatus({ phase: "done" })
            break
          case "error":
            liveBlocks.current.push({
              type: "text",
              text: `⚠️ ${ev.data?.message ?? "出错了"}`,
            })
            updatePlaceholder()
            setStatus({ phase: "idle" })
            break
        }
      }

      try {
        await streamChat(body, onEvent, ctrl.signal)
      } catch (e) {
        if (!ctrl.signal.aborted) {
          liveBlocks.current.push({
            type: "text",
            text: `⚠️ 连接中断：${(e as Error).message}`,
          })
          updatePlaceholder()
        }
      } finally {
        setStreaming(false)
        setStatus({ phase: "idle" })
        abortRef.current = null
      }
    },
    [sessionId, streaming]
  )

  return { messages, status, streaming, sessionId, send, stop, reset, setSessionId }
}
