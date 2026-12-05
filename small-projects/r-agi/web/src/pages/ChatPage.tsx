import { Copy, Send, Volume2 } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"

import { Markdown } from "@/components/Markdown"
import { PageHeader } from "@/components/PageHeader"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { api, errorMessage } from "@/lib/api"
import { clockTime, seconds } from "@/lib/format"
import type { ChatResult, ConversationDetail, Reply, StoredMessage } from "@/lib/types"
import { cn } from "@/lib/utils"

const SUGGESTIONS = [
  "Solve 2x + 3 = 7",
  "What is photosynthesis?",
  "Plot sin(x) from -6 to 6",
  "Explain SQLite",
]

function imageUrl(meta: Record<string, unknown>): string | null {
  const path = meta.image_path
  if (typeof path !== "string" || !path) return null
  const name = path.split(/[\\/]/).pop()
  return name ? `/api/files/plots/${encodeURIComponent(name)}` : null
}

export function ChatPage({
  conversationId,
  showTimestamps,
  ttsEnabled,
  onConversationsChanged,
}: {
  conversationId: string | null
  showTimestamps: boolean
  ttsEnabled: boolean
  onConversationsChanged: () => void
}) {
  const [messages, setMessages] = useState<StoredMessage[]>([])
  const [title, setTitle] = useState("Chat")
  const [loading, setLoading] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [draft, setDraft] = useState("")
  const [pendingSince, setPendingSince] = useState<number | null>(null)
  const [elapsed, setElapsed] = useState(0)
  const [sendError, setSendError] = useState<string | null>(null)
  const [lastReply, setLastReply] = useState<Reply | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const scrollRef = useRef<HTMLDivElement | null>(null)
  const composerRef = useRef<HTMLTextAreaElement | null>(null)

  const load = useCallback(async () => {
    if (!conversationId) {
      setMessages([])
      setTitle("Chat")
      return
    }
    setLoading(true)
    setLoadError(null)
    try {
      const detail = await api<ConversationDetail>(
        `/api/conversations/${encodeURIComponent(conversationId)}`
      )
      setMessages(detail.messages)
      setTitle(detail.conversation.title)
    } catch (error) {
      setLoadError(errorMessage(error))
    } finally {
      setLoading(false)
    }
  }, [conversationId])

  useEffect(() => {
    setLastReply(null)
    setSendError(null)
    void load()
  }, [load])

  useEffect(() => {
    if (pendingSince === null) {
      setElapsed(0)
      return
    }
    const timer = window.setInterval(() => {
      setElapsed((performance.now() - pendingSince) / 1000)
    }, 100)
    return () => window.clearInterval(timer)
  }, [pendingSince])

  useEffect(() => {
    const node = scrollRef.current
    if (node) node.scrollTop = node.scrollHeight
  }, [messages, pendingSince])

  const pending = pendingSince !== null

  const send = async (text: string) => {
    const clean = text.trim()
    if (!clean || !conversationId || pending) return
    setDraft("")
    setSendError(null)
    setNotice(null)
    setLastReply(null)
    const optimistic: StoredMessage = {
      id: -Date.now(),
      role: "user",
      content: clean,
      kind: "text",
      created_at: new Date().toISOString(),
      meta: {},
    }
    setMessages((current) => [...current, optimistic])
    setPendingSince(performance.now())
    try {
      const result = await api<ChatResult>("/api/chat", {
        method: "POST",
        body: { conversation_id: conversationId, message: clean },
      })
      setMessages(result.messages)
      setLastReply(result.reply)
      setTitle(result.conversation.title)
      onConversationsChanged()
    } catch (error) {
      setMessages((current) => current.filter((item) => item.id !== optimistic.id))
      setSendError(errorMessage(error))
    } finally {
      setPendingSince(null)
      composerRef.current?.focus()
    }
  }

  const copy = async (message: StoredMessage) => {
    try {
      await navigator.clipboard.writeText(message.content)
      setNotice("Copied to the clipboard.")
    } catch {
      setNotice("The clipboard refused the copy.")
    }
  }

  const speak = async (message: StoredMessage) => {
    try {
      await api("/api/chat/speak", { method: "POST", body: { text: message.content } })
      setNotice("Reading aloud stopped when the sentence ends.")
    } catch (error) {
      setNotice(errorMessage(error))
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <PageHeader
        title={title}
        description={
          title === "Chat"
            ? "Rules, curated knowledge, documents and local computation."
            : "Answers come from the engines, not a model."
        }
      />

      <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto flex w-full max-w-[var(--layout-chat-max-width)] flex-col gap-6 px-[var(--layout-content-margin)] py-6">
          {loadError ? (
            <div className="rounded-[var(--radius-md)] border border-[var(--error)]/40 bg-[var(--error-soft)] p-3 text-sm text-[var(--error)]">
              {loadError}
            </div>
          ) : null}

          {!loading && messages.length === 0 ? (
            <div className="pt-10">
              <h2 className="text-xl font-medium tracking-[var(--tracking-tight)]">
                Ask something this machine can answer
              </h2>
              <p className="mt-2 max-w-[52ch] text-sm leading-relaxed text-[var(--text-secondary)]">
                R-AGI classifies the question, then answers from curated knowledge,
                your documents, symbolic maths or the code analyst. There is no
                language model behind it and nothing leaves this computer.
              </p>
              <div className="mt-5 grid gap-2 sm:grid-cols-2">
                {SUGGESTIONS.map((suggestion) => (
                  <button
                    key={suggestion}
                    type="button"
                    onClick={() => {
                      setDraft(suggestion)
                      composerRef.current?.focus()
                    }}
                    className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-left text-[13px] text-[var(--text-secondary)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]"
                  >
                    {suggestion}
                  </button>
                ))}
              </div>
            </div>
          ) : null}

          {messages.map((message) => {
            const isUser = message.role === "user"
            const plot = imageUrl(message.meta)
            return (
              <div
                key={message.id}
                className={cn("flex flex-col", isUser ? "items-end" : "items-stretch")}
              >
                <div className="mb-1 flex items-center gap-2 text-[11px] text-[var(--text-muted)]">
                  <span className="font-medium text-[var(--text-secondary)]">
                    {isUser ? "You" : "R-AGI"}
                  </span>
                  {showTimestamps ? <span>{clockTime(message.created_at)}</span> : null}
                </div>

                {isUser ? (
                  <div className="max-w-[var(--layout-bubble-max-width)] rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface-hover)] px-3.5 py-2.5 text-md whitespace-pre-wrap">
                    {message.content}
                  </div>
                ) : (
                  <div className="max-w-full">
                    <Markdown text={message.content} />
                    {plot ? (
                      <img
                        src={plot}
                        alt="Plot generated by the maths engine"
                        className="mt-3 max-w-full rounded-[var(--radius-md)] border border-[var(--border)]"
                      />
                    ) : null}
                    <div className="mt-2 flex items-center gap-1">
                      <Button
                        variant="ghost"
                        size="icon-xs"
                        aria-label="Copy answer"
                        title="Copy answer"
                        onClick={() => void copy(message)}
                      >
                        <Copy className="size-3.5" />
                      </Button>
                      {ttsEnabled ? (
                        <Button
                          variant="ghost"
                          size="icon-xs"
                          aria-label="Read answer aloud"
                          title="Read answer aloud"
                          onClick={() => void speak(message)}
                        >
                          <Volume2 className="size-3.5" />
                        </Button>
                      ) : null}
                    </div>
                  </div>
                )}
              </div>
            )
          })}

          {pending ? (
            <div className="flex items-center gap-2 text-xs text-[var(--text-muted)]">
              <span className="inline-block size-1.5 animate-pulse rounded-full bg-[var(--text-muted)]" />
              Working · {elapsed.toFixed(1)} s
            </div>
          ) : null}

          {lastReply ? (
            <div className="text-[11px] text-[var(--text-muted)]">
              {lastReply.sources.length > 0 ? (
                <p>
                  Sources:{" "}
                  {lastReply.sources
                    .map((source) =>
                      source.locator
                        ? `${source.name} (${source.locator})`
                        : source.name
                    )
                    .join(" · ")}
                </p>
              ) : null}
              {Object.keys(lastReply.timings).length > 0 ? (
                <p className="mt-0.5">
                  {Object.entries(lastReply.timings)
                    .filter(([stage]) => stage !== "total")
                    .map(([stage, value]) => `${stage} ${seconds(value)}`)
                    .join(" · ")}
                  {typeof lastReply.timings.total === "number"
                    ? ` · total ${seconds(lastReply.timings.total)}`
                    : ""}
                </p>
              ) : null}
            </div>
          ) : null}

          {sendError ? (
            <div className="rounded-[var(--radius-md)] border border-[var(--error)]/40 bg-[var(--error-soft)] p-3 text-sm text-[var(--error)]">
              {sendError}
            </div>
          ) : null}
        </div>
      </div>

      <div className="shrink-0 border-t border-[var(--border)] bg-[var(--bg)] px-[var(--layout-content-margin)] py-3">
        <div className="mx-auto w-full max-w-[var(--layout-chat-max-width)]">
          <div className="flex items-end gap-2 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] p-2 focus-within:border-[var(--border-strong)]">
            <Textarea
              ref={composerRef}
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey) {
                  event.preventDefault()
                  void send(draft)
                }
              }}
              placeholder={
                conversationId
                  ? "Ask a question, or give a command"
                  : "Start a conversation first"
              }
              aria-label="Message"
              disabled={!conversationId || pending}
              rows={1}
              className="max-h-[168px] min-h-[32px] resize-none border-0 bg-transparent px-1.5 py-1 text-md shadow-none focus-visible:ring-0"
            />
            <Button
              size="icon"
              aria-label="Send message"
              title="Send message"
              disabled={!draft.trim() || pending || !conversationId}
              onClick={() => void send(draft)}
            >
              <Send className="size-4" />
            </Button>
          </div>
          <div className="mt-1.5 flex justify-between text-[11px] text-[var(--text-muted)]">
            <span>Enter to send · Shift+Enter for a new line</span>
            {notice ? <span>{notice}</span> : null}
          </div>
        </div>
      </div>
    </div>
  )
}
