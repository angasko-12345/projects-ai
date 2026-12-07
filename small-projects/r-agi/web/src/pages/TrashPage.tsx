import { RotateCcw, Trash2 } from "lucide-react"
import { useEffect, useState } from "react"

import { ConfirmDialog } from "@/components/ConfirmDialog"
import { ErrorBanner } from "@/components/ErrorBanner"
import { PageHeader } from "@/components/PageHeader"
import { Button } from "@/components/ui/button"
import { api, errorMessage } from "@/lib/api"
import { clockTime, dayLabel, plural } from "@/lib/format"
import type {
  EmptyTrashResult,
  PurgeConversationResult,
  RestoreConversationResult,
  TrashConversation,
} from "@/lib/types"

export function TrashPage({
  trash: initialTrash,
  onTrashChanged,
}: {
  trash: TrashConversation[]
  onTrashChanged: () => void | Promise<void>
}) {
  const [trash, setTrash] = useState<TrashConversation[]>(initialTrash)
  const [loaded, setLoaded] = useState(false)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [busyEmpty, setBusyEmpty] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [purgeTarget, setPurgeTarget] = useState<TrashConversation | null>(null)
  const [confirmEmpty, setConfirmEmpty] = useState(false)

  const load = async () => {
    try {
      const payload = await api<{ trash: TrashConversation[] }>("/api/trash")
      setTrash(payload.trash)
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setLoaded(true)
    }
  }

  useEffect(() => {
    void load()
  }, [])

  // The App-level list is refreshed after every operation (and on boot), so
  // keep this page in step with it when it changes underneath us.
  useEffect(() => {
    setTrash(initialTrash)
  }, [initialTrash])

  const restore = async (conversation: TrashConversation) => {
    setBusyId(conversation.id)
    setError(null)
    setNotice(null)
    try {
      const payload = await api<RestoreConversationResult>(
        `/api/trash/${encodeURIComponent(conversation.id)}/restore`,
        { method: "POST" }
      )
      setTrash(payload.trash)
      await onTrashChanged()
      setNotice(`Restored ${conversation.title}.`)
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setBusyId(null)
    }
  }

  const purge = async () => {
    if (!purgeTarget) return
    const target = purgeTarget
    setBusyId(target.id)
    setError(null)
    setNotice(null)
    try {
      const payload = await api<PurgeConversationResult>(
        `/api/trash/${encodeURIComponent(target.id)}`,
        { method: "DELETE" }
      )
      setTrash(payload.trash)
      await onTrashChanged()
      setNotice(`Permanently deleted ${target.title}.`)
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setBusyId(null)
    }
  }

  const emptyTrash = async () => {
    setBusyEmpty(true)
    setError(null)
    setNotice(null)
    try {
      const payload = await api<EmptyTrashResult>("/api/trash", { method: "DELETE" })
      setTrash(payload.trash)
      await onTrashChanged()
      setNotice(`Permanently deleted ${plural(payload.removed, "trashed conversation")}.`)
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setBusyEmpty(false)
    }
  }

  const busy = busyId !== null || busyEmpty

  return (
    <div className="flex h-full min-h-0 flex-col">
      <PageHeader
        title="Trash"
        description="Conversations moved to trash. Restore one, or delete it permanently."
        actions={
          <Button
            size="sm"
            variant="ghost"
            className="gap-1.5 text-[var(--error)]"
            disabled={trash.length === 0 || busy}
            onClick={() => setConfirmEmpty(true)}
          >
            <Trash2 className="size-3.5" />
            Empty Trash
          </Button>
        }
      />

      <ErrorBanner message={error} />

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-[760px] px-[var(--layout-content-margin)] py-5">
          {notice ? (
            <p className="mb-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-sunken)] px-3 py-2 text-xs text-[var(--text-secondary)]">
              {notice}
            </p>
          ) : null}

          {!loaded ? (
            <p className="text-sm text-[var(--text-muted)]">Loading trash…</p>
          ) : trash.length === 0 ? (
            <div className="mt-6 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-sunken)] px-4 py-6 text-center">
              <p className="text-sm text-[var(--text-secondary)]">Trash is empty.</p>
              <p className="mt-1 text-xs leading-relaxed text-[var(--text-muted)]">
                Conversations you move to trash appear here. You can restore them until
                you delete them permanently.
              </p>
            </div>
          ) : (
            <>
              <p className="text-xs text-[var(--text-muted)]">
                {plural(trash.length, "trashed conversation")} shown here.
              </p>
              <ul className="mt-3 space-y-1.5">
                {trash.map((conversation) => (
                  <li
                    key={conversation.id}
                    className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] px-3 py-2.5"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-[13px]">{conversation.title}</p>
                        {conversation.preview ? (
                          <p className="mt-0.5 truncate text-[11px] text-[var(--text-muted)]">
                            {conversation.preview}
                          </p>
                        ) : null}
                        <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                          {plural(conversation.message_count, "message")} · Moved to
                          Trash {dayLabel(conversation.deleted_at)}{" "}
                          {clockTime(conversation.deleted_at)}
                        </p>
                      </div>
                      <div className="flex shrink-0 gap-1.5">
                        <Button
                          size="sm"
                          variant="secondary"
                          className="gap-1.5"
                          disabled={busy}
                          onClick={() => void restore(conversation)}
                        >
                          <RotateCcw className="size-3.5" />
                          Restore
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          className="gap-1.5 text-[var(--error)]"
                          disabled={busy}
                          onClick={() => setPurgeTarget(conversation)}
                        >
                          <Trash2 className="size-3.5" />
                          Delete permanently
                        </Button>
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      </div>

      <ConfirmDialog
        open={purgeTarget !== null}
        onOpenChange={(open) => {
          if (!open) setPurgeTarget(null)
        }}
        title="Delete permanently?"
        description={`"${purgeTarget?.title ?? "This conversation"}" and its messages will be permanently deleted. This cannot be undone.`}
        confirmLabel="Delete permanently"
        destructive
        onConfirm={purge}
      />

      <ConfirmDialog
        open={confirmEmpty}
        onOpenChange={setConfirmEmpty}
        title="Empty Trash?"
        description={`Empty Trash permanently deletes all trashed conversations (${plural(trash.length, "trashed conversation")} shown here). This cannot be undone.`}
        confirmLabel="Empty Trash"
        destructive
        onConfirm={emptyTrash}
      />
    </div>
  )
}
