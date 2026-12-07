import { useEffect, useMemo, useState } from "react"

import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import type { Conversation, PageId } from "@/lib/types"

export function CommandPalette({
  open,
  onOpenChange,
  pages,
  conversations,
  onNavigate,
  onOpenConversation,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  pages: { id: PageId; label: string; description: string }[]
  conversations: Conversation[]
  onNavigate: (page: PageId) => void
  onOpenConversation: (id: string) => void
}) {
  const [query, setQuery] = useState("")

  useEffect(() => {
    if (open) setQuery("")
  }, [open])

  const needle = query.trim().toLowerCase()

  const matchedPages = useMemo(
    () =>
      pages.filter(
        (page) =>
          !needle ||
          page.label.toLowerCase().includes(needle) ||
          page.description.toLowerCase().includes(needle)
      ),
    [pages, needle]
  )

  const matchedConversations = useMemo(() => {
    if (!needle) return conversations.slice(0, 5)
    return conversations
      .filter((conversation) => conversation.title.toLowerCase().includes(needle))
      .slice(0, 6)
  }, [conversations, needle])

  const firstPage = matchedPages[0]
  const firstConversation = matchedConversations[0]

  const submit = () => {
    if (firstPage) {
      onNavigate(firstPage.id)
      onOpenChange(false)
    } else if (firstConversation) {
      onOpenConversation(firstConversation.id)
      onOpenChange(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent showCloseButton={false} className="gap-0 p-0">
        <DialogTitle className="sr-only">Go to</DialogTitle>
        <div className="border-b border-[var(--border)] p-2">
          <Input
            autoFocus
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault()
                submit()
              }
            }}
            placeholder="Go to a page or conversation"
            aria-label="Go to a page or conversation"
            className="h-9 border-0 bg-transparent text-sm shadow-none focus-visible:ring-0"
          />
        </div>
        <div className="max-h-[320px] overflow-y-auto p-1.5">
          {matchedPages.length > 0 ? (
            <div className="mb-1">
              <p className="px-2 py-1 text-[11px] text-[var(--text-muted)]">Pages</p>
              {matchedPages.map((page) => (
                <button
                  key={page.id}
                  type="button"
                  onClick={() => {
                    onNavigate(page.id)
                    onOpenChange(false)
                  }}
                  className="flex w-full items-baseline gap-2 rounded-[var(--radius-sm)] px-2 py-1.5 text-left hover:bg-[var(--surface-hover)]"
                >
                  <span className="text-[13px]">{page.label}</span>
                  <span className="truncate text-[11px] text-[var(--text-muted)]">
                    {page.description}
                  </span>
                </button>
              ))}
            </div>
          ) : null}
          {matchedConversations.length > 0 ? (
            <div>
              <p className="px-2 py-1 text-[11px] text-[var(--text-muted)]">
                Conversations
              </p>
              {matchedConversations.map((conversation) => (
                <button
                  key={conversation.id}
                  type="button"
                  onClick={() => {
                    onOpenConversation(conversation.id)
                    onOpenChange(false)
                  }}
                  className="flex w-full items-center justify-between gap-2 rounded-[var(--radius-sm)] px-2 py-1.5 text-left hover:bg-[var(--surface-hover)]"
                >
                  <span className="truncate text-[13px]">{conversation.title}</span>
                  <span className="shrink-0 text-[11px] text-[var(--text-muted)]">
                    {conversation.message_count}
                  </span>
                </button>
              ))}
            </div>
          ) : null}
          {matchedPages.length === 0 && matchedConversations.length === 0 ? (
            <p className="px-2 py-4 text-xs text-[var(--text-muted)]">
              Nothing matches “{query}”.
            </p>
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  )
}
