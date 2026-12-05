import { RefreshCw } from "lucide-react"
import { useEffect, useState } from "react"

import { PageHeader } from "@/components/PageHeader"
import { Button } from "@/components/ui/button"
import { api, errorMessage } from "@/lib/api"
import type { DiagnosticsSnapshot, Metric } from "@/lib/types"

function MetricCard({ metric }: { metric: Metric }) {
  return (
    <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] p-3">
      <div className="flex items-baseline justify-between">
        <span className="text-[11px] text-[var(--text-muted)]">{metric.label}</span>
        <span className="font-mono text-lg leading-none">{metric.value}</span>
      </div>
      {metric.percent !== null ? (
        <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-[var(--surface-sunken)]">
          <div
            className="h-full"
            style={{
              width: `${Math.max(0, Math.min(100, metric.percent))}%`,
              background:
                metric.level === "error"
                  ? "var(--error)"
                  : metric.level === "warning"
                    ? "var(--warning)"
                    : "var(--accent)",
            }}
          />
        </div>
      ) : null}
      <p className="mt-2 text-[11px] leading-relaxed text-[var(--text-muted)]">
        {metric.detail}
      </p>
    </div>
  )
}

function Rows({ title, rows }: { title: string; rows: [string, string][] }) {
  return (
    <div>
      <h3 className="text-[11px] tracking-[var(--tracking-wide)] text-[var(--text-muted)]">
        {title}
      </h3>
      <dl className="mt-1.5 divide-y divide-[var(--border)] rounded-[var(--radius-md)] border border-[var(--border)]">
        {rows.map(([label, value]) => (
          <div key={label} className="flex gap-4 px-3 py-1.5 text-xs">
            <dt className="w-[170px] shrink-0 text-[var(--text-muted)]">{label}</dt>
            <dd className="min-w-0 break-all text-[var(--text-secondary)]">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  )
}

export function DiagnosticsPage() {
  const [snapshot, setSnapshot] = useState<DiagnosticsSnapshot | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const refresh = async () => {
    setBusy(true)
    setError(null)
    try {
      setSnapshot(await api<DiagnosticsSnapshot>("/api/diagnostics"))
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    void refresh()
  }, [])

  return (
    <div className="flex h-full min-h-0 flex-col">
      <PageHeader
        title="Diagnostics"
        description="Read from this machine. Nothing is polled in the background."
        actions={
          <Button
            size="sm"
            variant="secondary"
            className="gap-1.5"
            disabled={busy}
            onClick={() => void refresh()}
          >
            <RefreshCw className="size-3.5" />
            {busy ? "Reading…" : "Refresh"}
          </Button>
        }
      />

      {error ? (
        <p className="border-b border-[var(--border)] bg-[var(--error-soft)] px-[var(--layout-content-margin)] py-2 text-xs text-[var(--error)]">
          {error}
        </p>
      ) : null}

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-[var(--layout-page-max-width)] space-y-5 px-[var(--layout-content-margin)] py-5">
          {snapshot ? (
            <>
              <div className="grid gap-2 md:grid-cols-3">
                <MetricCard metric={snapshot.cpu} />
                <MetricCard metric={snapshot.memory} />
                <MetricCard metric={snapshot.disk} />
              </div>
              <p className="text-[11px] text-[var(--text-muted)]">
                Captured at {snapshot.captured_at} · uptime {snapshot.uptime}
                {snapshot.available ? "" : " · psutil is not installed"}
              </p>
              <div className="grid gap-5 md:grid-cols-2">
                <Rows title="System" rows={snapshot.system_rows} />
                <div className="space-y-5">
                  <Rows title="Runtime" rows={snapshot.runtime_rows} />
                  <Rows title="Process" rows={snapshot.process_rows} />
                </div>
              </div>
            </>
          ) : (
            <p className="text-sm text-[var(--text-muted)]">Reading local metrics…</p>
          )}
        </div>
      </div>
    </div>
  )
}
