import { useEffect, useState } from "react"

import { ErrorBanner } from "@/components/ErrorBanner"
import { PageHeader } from "@/components/PageHeader"
import { Button } from "@/components/ui/button"
import { api, errorMessage } from "@/lib/api"
import { plural } from "@/lib/format"
import type { GapGroup } from "@/lib/types"

export function GapsPage() {
  const [gaps, setGaps] = useState<GapGroup[]>([])
  const [total, setTotal] = useState(0)
  const [error, setError] = useState<string | null>(null)

  const load = async () => {
    try {
      const payload = await api<{ gaps: GapGroup[]; total: number }>("/api/gaps")
      setGaps(payload.gaps)
      setTotal(payload.total)
    } catch (failure) {
      setError(errorMessage(failure))
    }
  }

  useEffect(() => {
    void load()
  }, [])

  const clear = async () => {
    setError(null)
    try {
      const payload = await api<{ removed: number }>("/api/gaps", { method: "DELETE" })
      setGaps([])
      setTotal(0)
      if (payload.removed === 0) setError(null)
    } catch (failure) {
      setError(errorMessage(failure))
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <PageHeader
        title="Gaps"
        description="Questions no rule answered. They stay on this machine, and clearing them deletes every row."
      />

      <ErrorBanner message={error} />

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-[760px] px-[var(--layout-content-margin)] py-5">
          <div className="flex items-center justify-between">
            <p className="text-xs text-[var(--text-muted)]">
              {total === 0 ? "No refusals recorded yet." : plural(total, "refusal")}
            </p>
            <Button
              size="sm"
              variant="ghost"
              disabled={total === 0}
              onClick={() => void clear()}
            >
              Clear all
            </Button>
          </div>

          {gaps.length > 0 ? (
            <ul className="mt-3 space-y-1.5">
              {gaps.map((gap) => (
                <li
                  key={gap.question}
                  className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] px-3 py-2.5"
                >
                  <div className="flex items-baseline justify-between gap-3">
                    <p className="min-w-0 flex-1 text-[13px]">{gap.question}</p>
                    <span className="shrink-0 font-mono text-xs text-[var(--text-muted)]">
                      ×{gap.count}
                    </span>
                  </div>
                  {gap.nearest ? (
                    <p className="mt-1 text-[11px] leading-relaxed text-[var(--text-muted)]">
                      Closest topics offered: {gap.nearest}
                    </p>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : (
            <div className="mt-6 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-sunken)] px-4 py-6 text-center">
              <p className="text-sm text-[var(--text-secondary)]">
                Nothing has been refused in this database.
              </p>
              <p className="mt-1 text-xs leading-relaxed text-[var(--text-muted)]">
                Ask something the rule library does not cover and it will appear here,
                with the nearest topics it offered.
              </p>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
