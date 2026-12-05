import { BookOpen, PackageOpen, Pencil, Search, Trash2 } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"

import { ConfirmDialog } from "@/components/ConfirmDialog"
import { PageHeader } from "@/components/PageHeader"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { api, errorMessage, readFileAsBase64 } from "@/lib/api"
import { plural } from "@/lib/format"
import type {
  KnowledgeSummary,
  KnowledgeTopic,
  PackFile,
} from "@/lib/types"

export function KnowledgePage({ onKnowledgeChanged }: { onKnowledgeChanged: () => void }) {
  const [summary, setSummary] = useState<KnowledgeSummary | null>(null)
  const [topic, setTopic] = useState<KnowledgeTopic | null>(null)
  const [packs, setPacks] = useState<PackFile[]>([])
  const [packProblems, setPackProblems] = useState<string[]>([])
  const [view, setView] = useState<"topics" | "packs">("topics")
  const [filter, setFilter] = useState("")
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [editing, setEditing] = useState(false)
  const [draftTitle, setDraftTitle] = useState("")
  const [draftBody, setDraftBody] = useState("")
  const [busy, setBusy] = useState<string | null>(null)
  const [confirmPack, setConfirmPack] = useState<PackFile | null>(null)
  const packInputRef = useRef<HTMLInputElement | null>(null)

  const loadSummary = async () => {
    try {
      const payload = await api<KnowledgeSummary>("/api/knowledge")
      setSummary(payload)
      setPackProblems(payload.pack_problems)
      return payload
    } catch (failure) {
      setError(errorMessage(failure))
      return null
    }
  }

  const loadPacks = async () => {
    try {
      const payload = await api<{ packs: PackFile[]; problems: string[] }>(
        "/api/knowledge/packs"
      )
      setPacks(payload.packs)
      setPackProblems(payload.problems)
    } catch (failure) {
      setError(errorMessage(failure))
    }
  }

  const openTopic = async (key: string) => {
    setBusy("topic")
    setError(null)
    try {
      const payload = await api<KnowledgeTopic>(
        `/api/knowledge/topic/${encodeURIComponent(key)}`
      )
      setTopic(payload)
      setDraftTitle(payload.title)
      setDraftBody(payload.body)
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setBusy(null)
    }
  }

  useEffect(() => {
    void (async () => {
      const payload = await loadSummary()
      void loadPacks()
      if (payload && payload.topics.length > 0) {
        await openTopic(payload.topics[0].key)
      }
    })()
    // Initial load only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const visibleTopics = useMemo(() => {
    if (!summary) return []
    const needle = filter.trim().toLowerCase()
    if (!needle) return summary.topics
    return summary.topics.filter(
      (item) =>
        item.title.toLowerCase().includes(needle) ||
        item.key.toLowerCase().includes(needle) ||
        item.tags.some((tag) => tag.toLowerCase().includes(needle))
    )
  }, [summary, filter])

  const saveOverride = async () => {
    if (!topic) return
    setBusy("override")
    setError(null)
    try {
      const payload = await api<KnowledgeTopic>("/api/knowledge/overrides", {
        method: "POST",
        body: { entry_key: topic.key, title: draftTitle, body: draftBody },
      })
      setTopic(payload)
      setEditing(false)
      setNotice("Override saved. The curated text is kept underneath it.")
      void loadSummary()
      onKnowledgeChanged()
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setBusy(null)
    }
  }

  const removeOverride = async () => {
    if (!topic) return
    setBusy("override")
    try {
      await api(`/api/knowledge/overrides/${encodeURIComponent(topic.key)}`, {
        method: "DELETE",
      })
      await openTopic(topic.key)
      setNotice("Override removed; the curated text is active again.")
      void loadSummary()
      onKnowledgeChanged()
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setBusy(null)
    }
  }

  const importPack = async (file: File | undefined) => {
    if (!file) return
    setBusy("pack")
    setError(null)
    try {
      const data = await readFileAsBase64(file)
      const payload = await api<{ imported: string; entries: number }>(
        "/api/knowledge/packs/import",
        { method: "POST", body: { name: file.name, data } }
      )
      setNotice(`Imported ${payload.imported} with ${plural(payload.entries, "entry", "entries")}.`)
      await loadPacks()
      await loadSummary()
      onKnowledgeChanged()
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setBusy(null)
    }
  }

  const togglePack = async (pack: PackFile) => {
    setBusy(pack.path)
    try {
      await api("/api/knowledge/packs", {
        method: "PATCH",
        body: { path: pack.path, enabled: !pack.enabled },
      })
      await loadPacks()
      await loadSummary()
      onKnowledgeChanged()
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setBusy(null)
    }
  }

  const deletePack = async (pack: PackFile) => {
    try {
      await api("/api/knowledge/packs", {
        method: "DELETE",
        body: { path: pack.path },
      })
      setNotice(`Removed ${pack.name}.`)
      await loadPacks()
      await loadSummary()
      onKnowledgeChanged()
    } catch (failure) {
      setError(errorMessage(failure))
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <PageHeader
        title="Knowledge"
        description={
          summary
            ? `${plural(summary.entries, "topic")} · ${plural(summary.edges, "curated relation")} · ${plural(packs.length, "pack")}`
            : "Curated topics, relationships, packs and overrides."
        }
        actions={
          <>
            <Button
              size="sm"
              variant={view === "topics" ? "secondary" : "ghost"}
              className="gap-1.5"
              onClick={() => setView("topics")}
            >
              <BookOpen className="size-3.5" />
              Topics
            </Button>
            <Button
              size="sm"
              variant={view === "packs" ? "secondary" : "ghost"}
              className="gap-1.5"
              onClick={() => {
                setView("packs")
                void loadPacks()
              }}
            >
              <PackageOpen className="size-3.5" />
              Packs
            </Button>
          </>
        }
      />

      {error ? (
        <p className="border-b border-[var(--border)] bg-[var(--error-soft)] px-[var(--layout-content-margin)] py-2 text-xs text-[var(--error)]">
          {error}
        </p>
      ) : null}

      {view === "topics" ? (
        <div className="flex min-h-0 flex-1">
          <div className="flex w-[280px] shrink-0 flex-col border-r border-[var(--border)]">
            <div className="relative p-2">
              <Search className="pointer-events-none absolute top-1/2 left-4 size-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
              <Input
                value={filter}
                onChange={(event) => setFilter(event.target.value)}
                placeholder="Filter topics"
                aria-label="Filter topics"
                className="h-8 pl-8 text-xs"
              />
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
              {visibleTopics.map((item) => (
                <button
                  key={item.key}
                  type="button"
                  onClick={() => void openTopic(item.key)}
                  className={
                    "mb-0.5 block w-full rounded-[var(--radius-md)] px-2 py-1.5 text-left transition-colors " +
                    (topic?.key === item.key
                      ? "bg-[var(--surface-active)]"
                      : "hover:bg-[var(--surface-hover)]")
                  }
                >
                  <span className="block truncate text-[13px]">{item.title}</span>
                  <span className="block truncate text-[11px] text-[var(--text-muted)]">
                    {item.verification} · {item.source}
                  </span>
                </button>
              ))}
              {visibleTopics.length === 0 ? (
                <p className="px-2 py-3 text-xs text-[var(--text-muted)]">
                  No topic matches that filter.
                </p>
              ) : null}
            </div>
          </div>

          <div className="min-w-0 flex-1 overflow-y-auto">
            {topic ? (
              <div className="mx-auto w-full max-w-[var(--layout-card-max-width)] px-[var(--layout-content-margin)] py-5">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0">
                    <h2 className="text-lg font-medium">{topic.title}</h2>
                    <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                      {topic.provenance}
                    </p>
                  </div>
                  <div className="flex shrink-0 gap-1.5">
                    {topic.override ? (
                      <Button
                        size="sm"
                        variant="ghost"
                        className="text-[var(--error)]"
                        disabled={busy === "override"}
                        onClick={() => void removeOverride()}
                      >
                        Remove override
                      </Button>
                    ) : null}
                    <Button
                      size="sm"
                      variant="secondary"
                      className="gap-1.5"
                      onClick={() => {
                        setDraftTitle(topic.title)
                        setDraftBody(topic.body)
                        setEditing(true)
                      }}
                    >
                      <Pencil className="size-3.5" />
                      Edit
                    </Button>
                  </div>
                </div>

                <div className="mt-2 flex flex-wrap items-center gap-1.5">
                  <Badge variant="outline">{topic.verification}</Badge>
                  <Badge variant="outline">{topic.source}</Badge>
                  <span className="text-[11px] text-[var(--text-muted)]">
                    updated {topic.updated}
                  </span>
                </div>

                <p className="mt-4 text-md leading-[1.7] whitespace-pre-wrap">
                  {topic.body}
                </p>

                {topic.tags.length > 0 ? (
                  <p className="mt-4 text-[11px] text-[var(--text-muted)]">
                    tags: {topic.tags.join(", ")}
                  </p>
                ) : null}

                <div className="mt-6">
                  <h3 className="text-[11px] tracking-[var(--tracking-wide)] text-[var(--text-muted)]">
                    Curated relations
                  </h3>
                  {topic.related.length === 0 ? (
                    <p className="mt-1.5 text-xs text-[var(--text-muted)]">
                      No curated edge touches this topic.
                    </p>
                  ) : (
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {topic.related.map((link) => (
                        <button
                          key={`${link.relation}-${link.key}`}
                          type="button"
                          onClick={() => void openTopic(link.key)}
                          title={link.note}
                          className="rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--surface)] px-2 py-1 text-xs text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]"
                        >
                          <span className="text-[var(--text-muted)]">{link.relation}</span>{" "}
                          {link.key}
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                {notice ? (
                  <p className="mt-5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-sunken)] px-3 py-2 text-xs text-[var(--text-secondary)]">
                    {notice}
                  </p>
                ) : null}
              </div>
            ) : (
              <div className="flex h-full items-center justify-center p-8">
                <p className="text-sm text-[var(--text-muted)]">Select a topic.</p>
              </div>
            )}
          </div>
        </div>
      ) : (
        <div className="min-h-0 flex-1 overflow-y-auto">
          <div className="mx-auto w-full max-w-[var(--layout-card-max-width)] px-[var(--layout-content-margin)] py-5">
            <div className="flex items-center justify-between gap-3">
              <div>
                <h2 className="text-md font-medium">User packs</h2>
                <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                  A pack is a JSON file of topics. Curated keys cannot be replaced by
                  a pack; use an override for that.
                </p>
              </div>
              <div className="shrink-0">
                <input
                  ref={packInputRef}
                  type="file"
                  accept=".json"
                  className="hidden"
                  onChange={(event) => void importPack(event.target.files?.[0])}
                />
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={busy === "pack"}
                  onClick={() => packInputRef.current?.click()}
                >
                  {busy === "pack" ? "Importing…" : "Import pack"}
                </Button>
              </div>
            </div>

            {packs.length === 0 ? (
              <p className="mt-4 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] p-4 text-sm text-[var(--text-secondary)]">
                No packs imported. The curated library is the only source.
              </p>
            ) : (
              <div className="mt-4 space-y-1.5">
                {packs.map((pack) => (
                  <div
                    key={pack.path}
                    className="flex items-center gap-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] px-3 py-2"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-[13px]">{pack.name}</div>
                      <div className="text-[11px] text-[var(--text-muted)]">
                        {plural(pack.entry_count, "entry", "entries")} ·{" "}
                        {pack.enabled ? "enabled" : "disabled"} · {pack.sha256.slice(0, 12)}
                      </div>
                    </div>
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={busy === pack.path}
                      onClick={() => void togglePack(pack)}
                    >
                      {pack.enabled ? "Disable" : "Enable"}
                    </Button>
                    <Button
                      size="icon-sm"
                      variant="ghost"
                      aria-label={`Delete ${pack.name}`}
                      title={`Delete ${pack.name}`}
                      onClick={() => setConfirmPack(pack)}
                    >
                      <Trash2 className="size-3.5" />
                    </Button>
                  </div>
                ))}
              </div>
            )}

            {packProblems.length > 0 ? (
              <div className="mt-5 rounded-[var(--radius-md)] border border-[var(--warning)]/40 bg-[var(--warning-soft)] p-3">
                <h3 className="text-xs font-medium text-[var(--warning)]">
                  Files that were skipped
                </h3>
                <ul className="mt-1.5 list-disc space-y-1 pl-4 text-xs text-[var(--text-secondary)]">
                  {packProblems.map((problem) => (
                    <li key={problem}>{problem}</li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>
        </div>
      )}

      <Dialog open={editing} onOpenChange={setEditing}>
        <DialogContent className="sm:max-w-[560px]">
          <DialogHeader>
            <DialogTitle>Override “{topic?.title}”</DialogTitle>
            <DialogDescription>
              Your text replaces the curated body for this topic. The original is kept
              so removing the override restores it exactly.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            <Input
              value={draftTitle}
              onChange={(event) => setDraftTitle(event.target.value)}
              aria-label="Topic title"
            />
            <Textarea
              value={draftBody}
              onChange={(event) => setDraftBody(event.target.value)}
              rows={10}
              aria-label="Topic body"
              className="max-h-[46vh] font-mono text-xs"
            />
          </div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setEditing(false)}>
              Cancel
            </Button>
            <Button disabled={busy === "override" || !draftBody.trim()} onClick={() => void saveOverride()}>
              {busy === "override" ? "Saving…" : "Save override"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={confirmPack !== null}
        onOpenChange={(open) => {
          if (!open) setConfirmPack(null)
        }}
        title={`Delete ${confirmPack?.name ?? "this pack"}?`}
        description="The pack file and its database record are removed, and the knowledge library is rebuilt without it."
        confirmLabel="Delete pack"
        destructive
        onConfirm={async () => {
          if (confirmPack) await deletePack(confirmPack)
          setConfirmPack(null)
        }}
      />
    </div>
  )
}
