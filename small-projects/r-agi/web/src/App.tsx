import { useEffect, useRef, useState } from "react"

import { CommandPalette } from "@/components/CommandPalette"
import { Sidebar } from "@/components/Sidebar"
import { Button } from "@/components/ui/button"
import { api, errorMessage } from "@/lib/api"
import { ChatPage } from "@/pages/ChatPage"
import { CodePage } from "@/pages/CodePage"
import { DiagnosticsPage } from "@/pages/DiagnosticsPage"
import { DocumentsPage } from "@/pages/DocumentsPage"
import { KnowledgePage } from "@/pages/KnowledgePage"
import { SettingsPage } from "@/pages/SettingsPage"
import type { Bootstrap, Conversation, PageId, Settings } from "@/lib/types"

const PAGES: { id: PageId; label: string; description: string }[] = [
  { id: "chat", label: "Chat", description: "Ask the engines directly" },
  { id: "documents", label: "Documents", description: "Import, search, summarise" },
  { id: "knowledge", label: "Knowledge", description: "Topics, relations, packs" },
  { id: "code", label: "Code", description: "Repository analysis" },
  { id: "diagnostics", label: "Diagnostics", description: "Local system metrics" },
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

  const load = async () => {
    setError(null)
    try {
      const payload = await api<Bootstrap>("/api/bootstrap")
      setBootstrap(payload)
      setConversations(payload.conversations)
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

  const refreshAll = async () => {
    await load()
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
        onToggleTheme={() => void toggleTheme()}
      />

      <main className="flex min-w-0 flex-1 flex-col bg-[var(--bg)]">
        {error ? (
          <p className="border-b border-[var(--border)] bg-[var(--error-soft)] px-[var(--layout-content-margin)] py-2 text-xs text-[var(--error)]">
            {error}
          </p>
        ) : null}

        {PAGES.filter((item) => visited.includes(item.id)).map((item) => (
          <div
            key={item.id}
            className={item.id === page ? "h-full min-h-0" : "hidden"}
            aria-hidden={item.id !== page}
          >
            {item.id === "chat" ? (
              <ChatPage
                conversationId={conversationId}
                showTimestamps={settings.show_timestamps}
                ttsEnabled={bootstrap.capabilities.tts}
                onConversationsChanged={() => void refreshConversations()}
              />
            ) : null}
            {item.id === "documents" ? (
              <DocumentsPage
                conversationId={conversationId}
                onDocumentsChanged={() => void refreshAll()}
              />
            ) : null}
            {item.id === "knowledge" ? (
              <KnowledgePage onKnowledgeChanged={() => void refreshAll()} />
            ) : null}
            {item.id === "code" ? <CodePage /> : null}
            {item.id === "diagnostics" ? <DiagnosticsPage /> : null}
            {item.id === "settings" ? (
              <SettingsPage
                app={bootstrap.app}
                settings={settings}
                capabilities={bootstrap.capabilities}
                onSettings={applySettings}
                onDataChanged={refreshAll}
              />
            ) : null}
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
