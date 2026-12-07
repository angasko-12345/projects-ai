import { useEffect, useRef, useState, type ReactNode } from "react"

import { CommandPalette } from "@/components/CommandPalette"
import { Sidebar } from "@/components/Sidebar"
import { Button } from "@/components/ui/button"
import { api, errorMessage } from "@/lib/api"
import { ChatPage } from "@/pages/ChatPage"
import { CodePage } from "@/pages/CodePage"
import { DiagnosticsPage } from "@/pages/DiagnosticsPage"
import { DocumentsPage } from "@/pages/DocumentsPage"
import { GapsPage } from "@/pages/GapsPage"
import { KnowledgePage } from "@/pages/KnowledgePage"
import { SettingsPage } from "@/pages/SettingsPage"
import { TrashPage } from "@/pages/TrashPage"
import type {
  Bootstrap,
  Conversation,
  DeleteConversationResult,
  PageId,
  Settings,
  TrashConversation,
} from "@/lib/types"

const PAGES: { id: PageId; label: string; description: string }[] = [
  { id: "chat", label: "Chat", description: "Ask the engines directly" },
  { id: "documents", label: "Documents", description: "Import, search, summarise" },
  { id: "knowledge", label: "Knowledge", description: "Topics, relations, packs" },
  { id: "code", label: "Code", description: "Repository analysis" },
  { id: "diagnostics", label: "Diagnostics", description: "Local system metrics" },
  { id: "gaps", label: "Gaps", description: "Questions no rule answered" },
  { id: "trash", label: "Trash", description: "Restore or permanently delete" },
  { id: "settings", label: "Settings", description: "Preferences and data" },
]

function BootScreen({ message }: { message: string }) {
  return (
    <div className="grid h-full place-items-center">
      <div className="text-center">
        <div className="mx-auto grid size-9 place-items-center rounded-[var(--radius-md)] border border-[var(--border-strong)] text-sm font-semibold">
          R
        </div>
        <p className="mt-3 text-sm text-[var(--text-secondary)]">{message}</p>
      </div>
    </div>
  )
}

export default function App() {
  const [bootstrap, setBootstrap] = useState<Bootstrap | null>(null)
  const [settings, setSettings] = useState<Settings | null>(null)
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [trash, setTrash] = useState<TrashConversation[]>([])
  const [conversationId, setConversationId] = useState<string | null>(null)
  const [page, setPage] = useState<PageId>("chat")
  // Pages are mounted on first visit and then kept alive, so switching back does
  // not throw away an analysis or a half-written override.
  const [visited, setVisited] = useState<PageId[]>(["chat"])
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const booted = useRef(false)

  const applySettings = (next: Settings) => {
    setSettings(next)
    document.documentElement.dataset.theme = next.theme === "light" ? "light" : "dark"
    document.documentElement.style.setProperty("--font-scale", String(next.font_scale))
  }

  const ensureConversation = async (): Promise<string | null> => {
    try {
      const payload = await api<{ conversation: Conversation }>("/api/conversations", {
        method: "POST",
        body: { title: "New conversation" },
      })
      setConversations((current) => [payload.conversation, ...current])
      setConversationId(payload.conversation.id)
      return payload.conversation.id
    } catch (failure) {
      setError(errorMessage(failure))
      return null
    }
  }

  const refreshTrash = async () => {
    try {
      const payload = await api<{ trash: TrashConversation[] }>("/api/trash")
      setTrash(payload.trash)
    } catch {
      // Same policy as refreshConversations: a stale list is not worth hiding
      // the page the user is on behind an error banner.
    }
  }

  const load = async () => {
    setError(null)
    try {
      const payload = await api<Bootstrap>("/api/bootstrap")
      setBootstrap(payload)
      setConversations(payload.conversations)
      await refreshTrash()
      applySettings(payload.settings)
      const existing =
        payload.conversations.find((item) => item.id === conversationId) ??
        payload.conversations[0]
      if (existing) {
        setConversationId(existing.id)
      } else {
        await ensureConversation()
      }
    } catch (failure) {
      setError(errorMessage(failure))
    }
  }

  useEffect(() => {
    // StrictMode mounts twice in development; bootstrapping twice would create a
    // second empty conversation, so only the first mount may start one.
    if (booted.current) return
    booted.current = true
    void load()
    // Bootstrap once; later refreshes are explicit.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault()
        setPaletteOpen((open) => !open)
      }
    }
    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [])

  const navigate = (next: PageId) => {
    setVisited((current) => (current.includes(next) ? current : [...current, next]))
    setPage(next)
  }

  const refreshConversations = async () => {
    try {
      const payload = await api<{ conversations: Conversation[] }>("/api/conversations")
      setConversations(payload.conversations)
    } catch {
      // A stale list is not worth an error banner over the page you are using.
    }
  }

  const refreshTrashAndConversations = async () => {
    await refreshConversations()
    await refreshTrash()
  }

  // Moving a conversation to trash is a soft delete: the DELETE response
  // carries both lists, and the conversation stays restorable until purged.
  const deleteConversation = async (id: string) => {
    try {
      const payload = await api<DeleteConversationResult>(
        `/api/conversations/${encodeURIComponent(id)}`,
        { method: "DELETE" }
      )
      setConversations(payload.conversations)
      setTrash(payload.trash)
      if (id === conversationId) {
        const first = payload.conversations[0]
        if (first) {
          setConversationId(first.id)
        } else {
          await ensureConversation()
        }
      }
    } catch (failure) {
      setError(errorMessage(failure))
    }
  }

  const toggleTheme = async () => {
    if (!settings) return
    const nextTheme = settings.theme === "light" ? "dark" : "light"
    applySettings({ ...settings, theme: nextTheme })
    try {
      const payload = await api<{ settings: Settings }>("/api/settings", {
        method: "PATCH",
        body: { theme: nextTheme },
      })
      applySettings(payload.settings)
    } catch (failure) {
      setError(errorMessage(failure))
    }
  }

  if (!bootstrap || !settings) {
    return (
      <div className="h-full">
        {error ? (
          <div className="grid h-full place-items-center p-8">
            <div className="max-w-[46ch]">
              <h1 className="text-md font-medium">The local bridge is not answering</h1>
              <p className="mt-2 text-sm text-[var(--text-secondary)]">{error}</p>
              <p className="mt-2 text-xs text-[var(--text-muted)]">
                Start it with <code className="font-mono">python main.py</code>, or run{" "}
                <code className="font-mono">python main.py --port 8765</code> beside{" "}
                <code className="font-mono">bun run dev</code>.
              </p>
              <Button className="mt-4" size="sm" onClick={() => void load()}>
                Try again
              </Button>
            </div>
          </div>
        ) : (
          <BootScreen message="Reading local state…" />
        )}
      </div>
    )
  }

  const views: Record<PageId, ReactNode> = {
    chat: (
      <ChatPage
        conversationId={conversationId}
        showTimestamps={settings.show_timestamps}
        ttsEnabled={bootstrap.capabilities.tts}
        sendOnEnter={settings.send_on_enter}
        typingIndicator={settings.typing_indicator}
        onConversationsChanged={() => void refreshConversations()}
      />
    ),
    documents: <DocumentsPage conversationId={conversationId} onDocumentsChanged={load} />,
    knowledge: <KnowledgePage onKnowledgeChanged={load} />,
    code: <CodePage />,
    diagnostics: <DiagnosticsPage />,
    gaps: <GapsPage />,
    trash: (
      <TrashPage trash={trash} onTrashChanged={refreshTrashAndConversations} />
    ),
    settings: (
      <SettingsPage
        app={bootstrap.app}
        settings={settings}
        capabilities={bootstrap.capabilities}
        onSettings={applySettings}
        onDataChanged={load}
      />
    ),
  }

  return (
    <div className="flex h-full overflow-hidden">
      <Sidebar
        page={page}
        conversations={conversations}
        activeConversationId={conversationId}
        version={bootstrap.app.version}
        isDark={settings.theme !== "light"}
        onSelectPage={navigate}
        onSelectConversation={(id) => {
          setConversationId(id)
          navigate("chat")
        }}
        onNewConversation={() => {
          void ensureConversation()
          navigate("chat")
        }}
        onDeleteConversation={(id) => void deleteConversation(id)}
        onToggleTheme={() => void toggleTheme()}
      />

      <main className="flex min-w-0 flex-1 flex-col bg-[var(--bg)]">
        {error ? (
          <p className="border-b border-[var(--border)] bg-[var(--error-soft)] px-[var(--layout-content-margin)] py-2 text-xs text-[var(--error)]">
            {error}
          </p>
        ) : null}

        {visited.map((id) => (
          <div
            key={id}
            className={id === page ? "h-full min-h-0" : "hidden"}
            aria-hidden={id !== page}
          >
            {views[id]}
          </div>
        ))}
      </main>

      <CommandPalette
        open={paletteOpen}
        onOpenChange={setPaletteOpen}
        pages={PAGES}
        conversations={conversations}
        onNavigate={navigate}
        onOpenConversation={(id) => {
          setConversationId(id)
          navigate("chat")
        }}
      />
    </div>
  )
}
