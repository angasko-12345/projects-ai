import {
  Activity,
  BookOpen,
  Code2,
  FileText,
  MessageSquare,
  Moon,
  Plus,
  Search,
  Settings2,
  Sun,
  Target,
  Trash2,
} from "lucide-react"
import { useMemo, useState } from "react"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { dayLabel } from "@/lib/format"
import type { Conversation, PageId } from "@/lib/types"
import { cn } from "@/lib/utils"

const PAGES: { id: PageId; label: string; icon: typeof MessageSquare }[] = [
  { id: "chat", label: "Chat", icon: MessageSquare },
  { id: "documents", label: "Documents", icon: FileText },
  { id: "knowledge", label: "Knowledge", icon: BookOpen },
  { id: "code", label: "Code", icon: Code2 },
  { id: "diagnostics", label: "Diagnostics", icon: Activity },
  { id: "gaps", label: "Gaps", icon: Target },
  { id: "trash", label: "Trash", icon: Trash2 },
  { id: "settings", label: "Settings", icon: Settings2 },
]

export function Sidebar({
  page,
  conversations,
  activeConversationId,
  version,
  isDark,
  onSelectPage,
  onSelectConversation,
  onNewConversation,
  onDeleteConversation,
  onToggleTheme,
}: {
  page: PageId
  conversations: Conversation[]
  activeConversationId: string | null
  version: string
  isDark: boolean
  onSelectPage: (page: PageId) => void
  onSelectConversation: (id: string) => void
  onNewConversation: () => void
  onDeleteConversation: (id: string) => void
  onToggleTheme: () => void
}) {
  const [query, setQuery] = useState("")

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase()
    if (!needle) return conversations
    return conversations.filter(
      (conversation) =>
        conversation.title.toLowerCase().includes(needle) ||
        conversation.preview.toLowerCase().includes(needle)
    )
  }, [conversations, query])

  return (
    <aside className="flex w-[var(--layout-sidebar-width)] shrink-0 flex-col border-r border-[var(--border)] bg-[var(--bg-elevated)]">
      <div className="flex items-center gap-2 px-4 pt-4 pb-3">
        <div
          aria-hidden
          className="grid size-7 place-items-center rounded-[var(--radius-md)] border border-[var(--border-strong)] text-xs font-semibold tracking-[var(--tracking-wide)]"
        >
          R
        </div>
        <div className="min-w-0">
          <div className="text-sm font-semibold tracking-[var(--tracking-tight)]">
            R-AGI
          </div>
          <div className="text-[11px] text-[var(--text-muted)]">
            Local · rule-based · no LLM
          </div>
        </div>
      </div>

      <div className="space-y-2 px-3">
        <Button
          variant="secondary"
          className="w-full justify-start gap-2"
          onClick={onNewConversation}
        >
          <Plus className="size-4" />
          New conversation
        </Button>
        <div className="relative">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
          <Input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Filter conversations"
            aria-label="Filter conversations"
            className="h-8 pl-8 text-xs"
          />
        </div>
      </div>

      <nav className="mt-3 space-y-0.5 px-3" aria-label="Pages">
        {PAGES.map((item) => {
          const Icon = item.icon
          const active = page === item.id
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => onSelectPage(item.id)}
              aria-current={active ? "page" : undefined}
              className={cn(
                "flex h-8 w-full items-center gap-2 rounded-[var(--radius-md)] px-2 text-left text-[13px] transition-colors",
                active
                  ? "bg-[var(--surface-active)] text-[var(--text-primary)]"
                  : "text-[var(--text-secondary)] hover:bg-[var(--surface-hover)] hover:text-[var(--text-primary)]"
              )}
            >
              <Icon className="size-4" />
              <span className="truncate">{item.label}</span>
            </button>
          )
        })}
      </nav>

      <div className="mt-4 flex min-h-0 flex-1 flex-col">
        <div className="px-4 pb-1 text-[11px] tracking-[var(--tracking-wide)] text-[var(--text-muted)]">
          Conversations
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
          {filtered.length === 0 ? (
            <p className="px-2 py-3 text-xs leading-relaxed text-[var(--text-muted)]">
              {conversations.length === 0
                ? "No conversations yet. Start one above."
                : "Nothing matches that filter."}
            </p>
          ) : (
            filtered.map((conversation) => (
              <div
                key={conversation.id}
                className={cn(
                  "group relative mb-0.5 rounded-[var(--radius-md)] transition-colors",
                  conversation.id === activeConversationId
                    ? "bg-[var(--surface-active)]"
                    : "hover:bg-[var(--surface-hover)]"
                )}
              >
                <button
                  type="button"
                  onClick={() => onSelectConversation(conversation.id)}
                  className="block w-full py-1.5 pr-8 pl-2 text-left"
                >
                  <span className="block truncate text-[13px] text-[var(--text-primary)]">
                    {conversation.title}
                  </span>
                  <span className="mt-0.5 block truncate text-[11px] text-[var(--text-muted)]">
                    {dayLabel(conversation.updated_at)} ·{" "}
                    {conversation.message_count} messages
                  </span>
                </button>
                <Button
                  variant="ghost"
                  size="icon-xs"
                  aria-label={`Move ${conversation.title} to Trash`}
                  title="Move to Trash"
                  onClick={() => onDeleteConversation(conversation.id)}
                  className="absolute top-1/2 right-1 -translate-y-1/2 text-[var(--text-muted)] opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100 hover:text-[var(--error)] focus-visible:opacity-100"
                >
                  <Trash2 className="size-3.5" />
                </Button>
              </div>
            ))
          )}
        </div>
      </div>

      <div className="flex items-center justify-between border-t border-[var(--border)] px-3 py-2">
        <span className="text-[11px] text-[var(--text-muted)]">v{version}</span>
        <Button
          variant="ghost"
          size="sm"
          onClick={onToggleTheme}
          className="gap-1.5 text-xs text-[var(--text-secondary)]"
        >
          {isDark ? <Sun className="size-3.5" /> : <Moon className="size-3.5" />}
          {isDark ? "Light" : "Dark"}
        </Button>
      </div>
    </aside>
  )
}
