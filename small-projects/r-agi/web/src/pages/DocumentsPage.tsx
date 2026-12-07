import { ChevronLeft, ChevronRight, FileUp, Pencil, Search, Trash2 } from "lucide-react"
import { useEffect, useRef, useState } from "react"

import { ConfirmDialog } from "@/components/ConfirmDialog"
import { ErrorBanner } from "@/components/ErrorBanner"
import { PageHeader } from "@/components/PageHeader"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { api, errorMessage, readFileAsBase64 } from "@/lib/api"
import { plural } from "@/lib/format"
import type { DocumentMatch, DocumentRecord } from "@/lib/types"

export function DocumentsPage({
  conversationId,
  onDocumentsChanged,
}: {
  conversationId: string | null
  onDocumentsChanged: () => void
}) {
  const [documents, setDocuments] = useState<DocumentRecord[]>([])
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [text, setText] = useState("")
  const [query, setQuery] = useState("")
  const [matches, setMatches] = useState<DocumentMatch[]>([])
  const [summary, setSummary] = useState("")
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [textPage, setTextPage] = useState(1)
  const [textPages, setTextPages] = useState(1)
  const [renaming, setRenaming] = useState(false)
  const [nameDraft, setNameDraft] = useState("")

  const fileRef = useRef<HTMLInputElement | null>(null)

  const selected = documents.find((item) => item.id === selectedId) ?? null

  const load = async (selectId?: number) => {
    try {
      const payload = await api<{ documents: DocumentRecord[] }>("/api/documents")
      setDocuments(payload.documents)
      if (selectId !== undefined) {
        setSelectedId(selectId)
      } else if (
        payload.documents.length > 0 &&
        !payload.documents.some((item) => item.id === selectedId)
      ) {
        setSelectedId(payload.documents[0].id)
      }
      if (payload.documents.length === 0) setSelectedId(null)
    } catch (failure) {
      setError(errorMessage(failure))
    }
  }

  useEffect(() => {
    void load()
    // The list is refreshed on demand; loading once on mount is enough.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    setTextPage(1)
    setRenaming(false)
  }, [selectedId])

  useEffect(() => {
    setText("")
    setMatches([])
    setSummary("")
    if (selectedId === null) return
    let cancelled = false
    void (async () => {
      try {
        const payload = await api<{ text: string; page: number; text_pages: number }>(
          `/api/documents/${selectedId}/text?page=${textPage}`
        )
        if (!cancelled) {
          setText(payload.text)
          setTextPages(payload.text_pages)
        }
      } catch (failure) {
        if (!cancelled) setError(errorMessage(failure))
      }
    })()
    return () => {
      cancelled = true
    }
  }, [selectedId, textPage])

  const importFile = async (file: File | undefined) => {
    if (!file) return
    setBusy("import")
    setError(null)
    setNotice(null)
    try {
      const data = await readFileAsBase64(file)
      const payload = await api<{ document: DocumentRecord; documents: DocumentRecord[] }>(
        "/api/documents/import",
        { method: "POST", body: { name: file.name, data } }
      )
      setDocuments(payload.documents)
      setSelectedId(payload.document.id)
      setNotice(`Imported ${payload.document.name}.`)
      onDocumentsChanged()
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setBusy(null)
      if (fileRef.current) fileRef.current.value = ""
    }
  }

  const runSearch = async () => {
    if (!selected || !query.trim()) return
    setBusy("search")
    setError(null)
    setSummary("")
    try {
      const payload = await api<{ matches: DocumentMatch[] }>(
        `/api/documents/${selected.id}/search`,
        { method: "POST", body: { query: query.trim() } }
      )
      setMatches(payload.matches)
      setNotice(
        payload.matches.length === 0
          ? `No line in ${selected.name} contains “${query.trim()}”.`
          : `${plural(payload.matches.length, "match", "matches")} in ${selected.name}.`
      )
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setBusy(null)
    }
  }

  const runSummary = async () => {
    if (!selected) return
    setBusy("summary")
    setError(null)
    setMatches([])
    try {
      const payload = await api<{ summary: string }>(
        `/api/documents/${selected.id}/summarize`,
        { method: "POST", body: { sentences: 5 } }
      )
      setSummary(payload.summary)
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setBusy(null)
    }
  }

  const useInChat = async () => {
    if (!selected) return
    if (!conversationId) {
      setError("Open a conversation before setting a document for chat.")
      return
    }
    setBusy("activate")
    setError(null)
    try {
      await api(`/api/documents/${selected.id}/activate`, {
        method: "POST",
        body: { conversation_id: conversationId },
      })
      setNotice(`${selected.name} is now the active document for this conversation.`)
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setBusy(null)
    }
  }

  const rename = async () => {
    if (!selected) return
    setError(null)
    try {
      const payload = await api<{ document: DocumentRecord; documents: DocumentRecord[] }>(
        `/api/documents/${selected.id}`,
        { method: "PATCH", body: { name: nameDraft.trim() } }
      )
      setDocuments(payload.documents)
      setRenaming(false)
      setNotice(`Renamed to ${payload.document.name}.`)
      onDocumentsChanged()
    } catch (failure) {
      setError(errorMessage(failure))
    }
  }

  const remove = async () => {
    if (!selected) return
    try {
      const payload = await api<{ documents: DocumentRecord[] }>(
        `/api/documents/${selected.id}`,
        { method: "DELETE" }
      )
      setDocuments(payload.documents)
      setSelectedId(payload.documents[0]?.id ?? null)
      setNotice(`Removed ${selected.name} from the library.`)
      onDocumentsChanged()
    } catch (failure) {
      setError(errorMessage(failure))
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <PageHeader
        title="Documents"
        description="Import text or PDF files, search them, summarise them, and ask questions against them."
        actions={
          <>
            <input
              ref={fileRef}
              type="file"
              accept=".txt,.md,.markdown,.csv,.json,.log,.rst,.pdf,.docx,.html,.htm"
              className="hidden"
              onChange={(event) => void importFile(event.target.files?.[0])}
            />
            <Button
              size="sm"
              className="gap-1.5"
              disabled={busy === "import"}
              onClick={() => fileRef.current?.click()}
            >
              <FileUp className="size-3.5" />
              {busy === "import" ? "Importing…" : "Import file"}
            </Button>
          </>
        }
      />

      <ErrorBanner message={error} />

      <div className="flex min-h-0 flex-1 flex-col md:flex-row">
        <div className="flex max-h-[38%] w-full shrink-0 flex-col border-b border-[var(--border)] md:max-h-none md:w-[300px] md:border-r md:border-b-0">
          <div className="flex-1 overflow-y-auto p-2">
            {documents.length === 0 ? (
              <div className="px-3 py-6">
                <p className="text-sm text-[var(--text-secondary)]">No documents yet.</p>
                <p className="mt-1 text-xs leading-relaxed text-[var(--text-muted)]">
                  Text, Markdown, CSV, JSON, LOG, RST, HTML, DOCX and PDF are
                  readable. Scanned PDFs need OCR, which this app does not include.
                </p>
              </div>
            ) : (
              documents.map((document) => (
                <button
                  key={document.id}
                  type="button"
                  onClick={() => setSelectedId(document.id)}
                  className={
                    "mb-0.5 block w-full rounded-[var(--radius-md)] px-2 py-1.5 text-left transition-colors " +
                    (document.id === selectedId
                      ? "bg-[var(--surface-active)]"
                      : "hover:bg-[var(--surface-hover)]")
                  }
                >
                  <span className="flex items-baseline justify-between gap-2">
                    <span className="truncate text-[13px]">{document.name}</span>
                    <span className="shrink-0 text-[11px] text-[var(--text-muted)]">
                      {document.kind}
                    </span>
                  </span>
                  <span className="mt-0.5 block truncate text-[11px] text-[var(--text-muted)]">
                    {plural(document.words, "word")}
                    {document.kind === "pdf" ? ` · ${plural(document.pages, "page")}` : ""}
                  </span>
                </button>
              ))
            )}
          </div>
        </div>

        <div className="min-w-0 flex-1 overflow-y-auto">
          {selected ? (
            <div className="mx-auto w-full max-w-[var(--layout-card-max-width)] px-[var(--layout-content-margin)] py-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <h2 className="truncate text-lg font-medium">{selected.name}</h2>
                  <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                    {[
                      selected.kind.toUpperCase(),
                      plural(selected.words, "word"),
                      plural(selected.characters, "character"),
                      ...(selected.kind === "pdf" ? [plural(selected.pages, "page")] : []),
                    ].join(" · ")}
                  </p>
                </div>
                <div className="flex shrink-0 flex-wrap gap-1.5">
                  <Button
                    size="sm"
                    variant="secondary"
                    className="gap-1.5"
                    aria-label="Rename document"
                    onClick={() => {
                      setNameDraft(selected.name)
                      setRenaming(true)
                    }}
                  >
                    <Pencil className="size-3.5" />
                    Rename
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={busy === "activate"}
                    onClick={() => void useInChat()}
                  >
                    Use for chat
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="gap-1.5 text-[var(--error)]"
                    onClick={() => setConfirmDelete(true)}
                  >
                    <Trash2 className="size-3.5" />
                    Remove
                  </Button>
                </div>
              </div>

              {renaming ? (
                <form
                  className="mt-3 flex flex-wrap gap-2"
                  onSubmit={(event) => {
                    event.preventDefault()
                    void rename()
                  }}
                >
                  <Input
                    value={nameDraft}
                    onChange={(event) => setNameDraft(event.target.value)}
                    aria-label="New document name"
                    className="h-9 max-w-sm text-sm"
                    autoFocus
                  />
                  <Button size="sm" type="submit" disabled={!nameDraft.trim()}>
                    Save name
                  </Button>
                  <Button
                    size="sm"
                    type="button"
                    variant="ghost"
                    onClick={() => setRenaming(false)}
                  >
                    Cancel
                  </Button>
                </form>
              ) : null}

              {notice ? (
                <p className="mt-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-sunken)] px-3 py-2 text-xs text-[var(--text-secondary)]">
                  {notice}
                </p>
              ) : null}

              <div className="mt-4 flex gap-2">
                <div className="relative flex-1">
                  <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
                  <Input
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") void runSearch()
                    }}
                    placeholder="Search inside this document"
                    aria-label="Search inside this document"
                    className="h-9 pl-8 text-sm"
                  />
                </div>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={busy === "search" || !query.trim()}
                  onClick={() => void runSearch()}
                >
                  {busy === "search" ? "Searching…" : "Search"}
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={busy === "summary"}
                  onClick={() => void runSummary()}
                >
                  {busy === "summary" ? "Summarising…" : "Summarise"}
                </Button>
              </div>

              {matches.length > 0 ? (
                <div className="mt-3 space-y-1">
                  {matches.map((match) => (
                    <div
                      key={`${match.line}-${match.position}`}
                      className="rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--surface)] px-3 py-2"
                    >
                      <div className="text-[11px] text-[var(--text-muted)]">
                        line {match.line}
                      </div>
                      <div className="mt-0.5 font-mono text-xs text-[var(--text-secondary)]">
                        {match.snippet}
                      </div>
                    </div>
                  ))}
                </div>
              ) : null}

              {summary ? (
                <div className="mt-4 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] p-3">
                  <h3 className="text-[11px] tracking-[var(--tracking-wide)] text-[var(--text-muted)]">
                    Extractive summary
                  </h3>
                  <p className="mt-1.5 text-sm leading-relaxed whitespace-pre-wrap">
                    {summary}
                  </p>
                  <p className="mt-2 text-[11px] text-[var(--text-muted)]">
                    Sentences chosen by frequency and position. Not a paraphrase.
                  </p>
                </div>
              ) : null}

              <div className="mt-5">
                <h3 className="text-[11px] tracking-[var(--tracking-wide)] text-[var(--text-muted)]">
                  Preview
                </h3>
                <pre className="mt-1.5 max-h-[46vh] overflow-auto rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-sunken)] p-3 font-mono text-xs leading-relaxed whitespace-pre-wrap">
                  {text ? text : "Reading…"}
                </pre>
                {textPages > 1 ? (
                  <div className="mt-2 flex items-center justify-between gap-2">
                    <Button
                      size="sm"
                      variant="ghost"
                      className="gap-1"
                      disabled={textPage <= 1}
                      onClick={() => setTextPage(textPage - 1)}
                    >
                      <ChevronLeft className="size-3.5" />
                      Previous
                    </Button>
                    <span className="text-xs text-[var(--text-muted)]">
                      Page {textPage} of {textPages}
                    </span>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="gap-1"
                      disabled={textPage >= textPages}
                      onClick={() => setTextPage(textPage + 1)}
                    >
                      Next
                      <ChevronRight className="size-3.5" />
                    </Button>
                  </div>
                ) : null}
              </div>
            </div>
          ) : (
            <div className="flex h-full items-center justify-center p-8">
              <p className="max-w-[40ch] text-center text-sm text-[var(--text-muted)]">
                Import a document to see it here. Nothing is uploaded anywhere; the
                bridge writes it inside this project's data folder.
              </p>
            </div>
          )}
        </div>
      </div>

      <ConfirmDialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title={`Remove ${selected?.name ?? "this document"}?`}
        description="It leaves the library and the database. A file the bridge imported is deleted from data/uploads; a file imported from elsewhere on disk stays where it is."
        confirmLabel="Remove"
        destructive
        onConfirm={remove}
      />
    </div>
  )
}
