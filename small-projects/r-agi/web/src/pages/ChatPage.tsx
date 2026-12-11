import { Copy, Download, Send, Volume2 } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"

import { Markdown } from "@/components/Markdown"
import { PageHeader } from "@/components/PageHeader"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { api, errorMessage } from "@/lib/api"
import { clockTime, seconds } from "@/lib/format"
import { badgeForMessage } from "@/lib/provenance"
import type {
  ChatResult,
  ConversationDetail,
  Reply,
  SourceRef,
  StoredMessage,
  TraceStep,
} from "@/lib/types"
import { cn } from "@/lib/utils"

const SUGGESTIONS = [
  "Solve 2x + 3 = 7",
  "What is photosynthesis?",
  "Plot sin(x) from -6 to 6",
  "Explain SQLite",
]

/** Distance from the bottom, in pixels, that still counts as "following". */
const FOLLOW_THRESHOLD = 96

function imageUrl(meta: Record<string, unknown>): string | null {
  const path = meta.image_path
  if (typeof path !== "string" || !path) return null
  const name = path.split(/[\\/]/).pop()
  return name ? `/api/files/plots/${encodeURIComponent(name)}` : null
}

function readTrace(meta: Record<string, unknown>): TraceStep[] {
  return Array.isArray(meta.trace) ? (meta.trace as TraceStep[]) : []
}

function readSources(meta: Record<string, unknown>): SourceRef[] {
  if (!Array.isArray(meta.sources)) return []
  return meta.sources.flatMap((entry) => {
    if (typeof entry !== "object" || entry === null || Array.isArray(entry)) {
      return []
    }
    const candidate = entry as Record<string, unknown>
    if (typeof candidate.kind !== "string" || typeof candidate.name !== "string") {
      return []
    }
    return [
      {
        kind: candidate.kind,
        name: candidate.name,
        locator: typeof candidate.locator === "string" ? candidate.locator : "",
        score: typeof candidate.score === "number" ? candidate.score : 0,
      },
    ]
  })
}

function supportText(support: unknown): string {
  if (support === "derived") {
    return "Derived: each step below is a rule applied to recorded premises."
  }
  if (support === "sourced") {
    return "Sourced: the answer cites a recorded reference."
  }
  return "Direct: no derivation steps were recorded for this answer."
}

function Reasoning({ meta }: { meta: Record<string, unknown> }) {
  const trace = readTrace(meta)
  const sources = readSources(meta)
  if (trace.length === 0 && sources.length === 0) return null

  return (
    <details className="mt-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-[12px] text-[var(--text-secondary)]">
      <summary className="cursor-pointer select-none text-[var(--text-muted)] hover:text-[var(--text-primary)]">
        Why?
      </summary>
      <p className="mt-2 text-[var(--text-muted)]">{supportText(meta.support)}</p>
      {sources.length > 0 ? (
        <div className="mt-2">
          <p className="font-medium text-[var(--text-secondary)]">Sources</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-4">
            {sources.map((source, index) => (
              <li key={`${source.kind}-${source.name}-${index}`}>
                {source.name}
                {source.locator ? (
                  <span className="text-[var(--text-muted)]"> · {source.locator}</span>
                ) : null}
                <span className="text-[var(--text-muted)]"> · {source.kind}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {trace.length > 0 ? (
        <div className="mt-2">
          <p className="font-medium text-[var(--text-secondary)]">Steps</p>
          <ol className="mt-1 list-decimal space-y-1 pl-4">
            {trace.map((step, index) => {
              const rule = typeof step.data?.rule === "string" ? step.data.rule : null
              const premises = Array.isArray(step.data?.premises)
                ? (step.data.premises as unknown[]).map(String)
                : []
              return (
                <li key={`${step.label}-${index}`}>
                  <span className="font-medium">{step.label}</span>
                  {step.detail ? <span> — {step.detail}</span> : null}
                  {rule ? (
                    <span className="block text-[var(--text-muted)]">Rule: {rule}</span>
                  ) : null}
                  {premises.length > 0 ? (
                    <span className="block text-[var(--text-muted)]">
                      Premises: {premises.join("; ")}
                    </span>
                  ) : null}
                </li>
              )
            })}
          </ol>
        </div>
      ) : null}
    </details>
  )
}

export function ChatPage({
  conversationId,
  showTimestamps,
  ttsEnabled,
  sendOnEnter,
  typingIndicator,
  onConversationsChanged,
}: {
  conversationId: string | null
  showTimestamps: boolean
  ttsEnabled: boolean
  sendOnEnter: boolean
  typingIndicator: boolean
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
  const [announcement, setAnnouncement] = useState("")

  const scrollRef = useRef<HTMLDivElement | null>(null)
  const composerRef = useRef<HTMLTextAreaElement | null>(null)
  // Every request belongs to the conversation generation it started in. A reply
  // for a conversation the user has since left is dropped instead of overwriting
  // the transcript they are now reading.
  const generation = useRef(0)
  const loadAbort = useRef<AbortController | null>(null)
  const sendAbort = useRef<AbortController | null>(null)
  const followBottom = useRef(true)

  const load = useCallback(async () => {
    const id = ++generation.current
    loadAbort.current?.abort()
    sendAbort.current?.abort()
    if (!conversationId) {
      setMessages([])
      setTitle("Chat")
      setLoading(false)
      setLoadError(null)
      return
    }
    const controller = new AbortController()
    loadAbort.current = controller
    setLoading(true)
    setLoadError(null)
    try {
      const detail = await api<ConversationDetail>(
        `/api/conversations/${encodeURIComponent(conversationId)}`,
        { signal: controller.signal }
      )
      if (id !== generation.current) return
      setMessages(detail.messages)
      setTitle(detail.conversation.title)
    } catch (error) {
      if (id !== generation.current || isAbort(error)) return
      setLoadError(errorMessage(error))
      setAnnouncement(`Could not load this conversation. ${errorMessage(error)}`)
    } finally {
      if (id === generation.current) setLoading(false)
    }
  }, [conversationId])

  useEffect(() => {
    setLastReply(null)
    setSendError(null)
    setNotice(null)
    setPendingSince(null)
    followBottom.current = true
    void load()
  }, [load])

  useEffect(() => {
    return () => {
      loadAbort.current?.abort()
      sendAbort.current?.abort()
    }
  }, [])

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
    if (node && followBottom.current) node.scrollTop = node.scrollHeight
  }, [messages, pendingSince])

  const pending = pendingSince !== null

  const onScroll = () => {
    const node = scrollRef.current
    if (!node) return
    followBottom.current =
      node.scrollHeight - node.scrollTop - node.clientHeight < FOLLOW_THRESHOLD
  }

  const send = async (text: string) => {
    const clean = text.trim()
    if (!clean || !conversationId || pending) return
    const id = generation.current
    const controller = new AbortController()
    sendAbort.current?.abort()
    sendAbort.current = controller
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
    // The user's own words appear immediately. No assistant text is ever shown
    // before the engine produced it.
    setMessages((current) => [...current, optimistic])
    followBottom.current = true
    setPendingSince(performance.now())
    setAnnouncement("R-AGI is working.")
    try {
      const result = await api<ChatResult>("/api/chat", {
        method: "POST",
        body: { conversation_id: conversationId, message: clean },
        signal: controller.signal,
      })
      if (id !== generation.current) return
      setMessages(result.messages)
      setLastReply(result.reply)
      setTitle(result.conversation.title)
      setAnnouncement("R-AGI replied.")
      onConversationsChanged()
    } catch (error) {
      if (id !== generation.current || isAbort(error)) return
      setMessages((current) => current.filter((item) => item.id !== optimistic.id))
      // The composer was cleared optimistically; a failed send gives the words back.
      setDraft((current) => current || clean)
      setSendError(errorMessage(error))
      setAnnouncement(`The answer failed. ${errorMessage(error)}`)
    } finally {
      if (id === generation.current) {
        setPendingSince(null)
        composerRef.current?.focus()
      }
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

  const sendHint = sendOnEnter
    ? "Enter to send · Shift+Enter for a new line"
    : "Ctrl+Enter to send · Enter for a new line"

  const exportTranscript = useCallback(async () => {
    if (!conversationId) return
    try {
      const payload = await api<{ filename: string; markdown: string }>(
        `/api/conversations/${encodeURIComponent(conversationId)}/export`
      )
      const url = URL.createObjectURL(
        new Blob([payload.markdown], { type: "text/markdown;charset=utf-8" })
      )
      const anchor = document.createElement("a")
      anchor.href = url
      anchor.download = payload.filename
      anchor.click()
      URL.revokeObjectURL(url)
    } catch (failure) {
      setLoadError(`Could not export this conversation. ${errorMessage(failure)}`)
    }
  }, [conversationId])

  const submitFromComposer = () => {
    if (sendOnEnter) return
    void send(draft)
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
        actions={
          <Button
            size="sm"
            variant="secondary"
            className="gap-1.5"
            disabled={!conversationId}
            onClick={() => void exportTranscript()}
          >
            <Download className="size-3.5" />
            Export
          </Button>
        }
      />

      <div className="sr-only" aria-live="polite" role="status">
        {announcement}
      </div>

      <div ref={scrollRef} onScroll={onScroll} className="min-h-0 flex-1 overflow-y-auto">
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
            // Provenance comes from the persisted meta, so a live reply and a
            // reload of the same conversation show the same badges.
            const badges = isUser
              ? []
              : badgeForMessage(message.kind, message.meta.sources)
            return (
              <div
                key={message.id}
                className={cn("flex flex-col", isUser ? "items-end" : "items-stretch")}
              >
                <div className="mb-1 flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-muted)]">
                  <span className="font-medium text-[var(--text-secondary)]">
                    {isUser ? "You" : "R-AGI"}
                  </span>
                  {showTimestamps ? <span>{clockTime(message.created_at)}</span> : null}
                  {badges.map((badge) => (
                    <Badge key={badge.label} variant={badge.variant}>
                      {badge.label}
                    </Badge>
                  ))}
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
                    <Reasoning meta={message.meta} />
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
              {typingIndicator ? `Working · ${elapsed.toFixed(1)} s` : "Working"}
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
            <div
              role="alert"
              className="rounded-[var(--radius-md)] border border-[var(--error)]/40 bg-[var(--error-soft)] p-3 text-sm text-[var(--error)]"
            >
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
                const plainEnter = event.key === "Enter" && !event.shiftKey
                if (plainEnter && sendOnEnter) {
                  event.preventDefault()
                  void send(draft)
                  return
                }
                if (plainEnter && !sendOnEnter && (event.ctrlKey || event.metaKey)) {
                  event.preventDefault()
                  submitFromComposer()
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
            <span>{sendHint}</span>
            {notice ? <span>{notice}</span> : null}
          </div>
        </div>
      </div>
    </div>
  )
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError"
}
