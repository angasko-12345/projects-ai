import { Play, Save } from "lucide-react"
import { useMemo, useState } from "react"

import { PageHeader } from "@/components/PageHeader"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { api, errorMessage } from "@/lib/api"
import { plural } from "@/lib/format"
import type { CodeAnalysis, CodeImpact } from "@/lib/types"

function Metric({ label, value }: { label: string; value: number | string }) {
  return (
    <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] px-3 py-2">
      <div className="text-[11px] text-[var(--text-muted)]">{label}</div>
      <div className="mt-0.5 font-mono text-lg leading-tight">{value}</div>
    </div>
  )
}

export function CodePage() {
  const [analysis, setAnalysis] = useState<CodeAnalysis | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [filter, setFilter] = useState("")
  const [impact, setImpact] = useState<CodeImpact | null>(null)
  const [proposals, setProposals] = useState<string[]>([])
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const analyze = async () => {
    setBusy("analyze")
    setError(null)
    setNotice(null)
    setImpact(null)
    setProposals([])
    try {
      const payload = await api<CodeAnalysis>("/api/code/analyze", {
        method: "POST",
        body: {},
      })
      setAnalysis(payload)
      const first = payload.modules[0]?.path ?? null
      setSelected(first)
      if (first) await inspect(first)
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setBusy(null)
    }
  }

  const inspect = async (module: string) => {
    setSelected(module)
    setImpact(null)
    setProposals([])
    setBusy("inspect")
    try {
      const [impactPayload, proposalPayload] = await Promise.all([
        api<CodeImpact>("/api/code/impact", { method: "POST", body: { module } }),
        api<{ proposals: string[] }>("/api/code/proposals", {
          method: "POST",
          body: { module },
        }),
      ])
      setImpact(impactPayload)
      setProposals(proposalPayload.proposals)
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setBusy(null)
    }
  }

  const saveReport = async () => {
    setBusy("save")
    setNotice(null)
    try {
      const payload = await api<{ markdown: string; json: string }>("/api/code/save", {
        method: "POST",
        body: {},
      })
      setNotice(`Wrote ${payload.markdown} and ${payload.json}.`)
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setBusy(null)
    }
  }

  const visible = useMemo(() => {
    if (!analysis) return []
    const needle = filter.trim().toLowerCase()
    if (!needle) return analysis.modules
    return analysis.modules.filter(
      (module) =>
        module.path.toLowerCase().includes(needle) ||
        module.package.toLowerCase().includes(needle)
    )
  }, [analysis, filter])

  const module = analysis?.modules.find((item) => item.path === selected) ?? null
  const findings = useMemo(() => {
    if (!analysis || !selected) return []
    return analysis.findings.filter((finding) => finding.modules.includes(selected))
  }, [analysis, selected])

  return (
    <div className="flex h-full min-h-0 flex-col">
      <PageHeader
        title="Code"
        description="Read-only analysis of this repository's Python source. Nothing is imported or executed."
        actions={
          <>
            {analysis ? (
              <Button
                size="sm"
                variant="secondary"
                className="gap-1.5"
                disabled={busy === "save"}
                onClick={() => void saveReport()}
              >
                <Save className="size-3.5" />
                {busy === "save" ? "Saving…" : "Save report"}
              </Button>
            ) : null}
            <Button size="sm" className="gap-1.5" disabled={busy === "analyze"} onClick={() => void analyze()}>
              <Play className="size-3.5" />
              {busy === "analyze" ? "Analysing…" : analysis ? "Analyse again" : "Analyse"}
            </Button>
          </>
        }
      />

      {error ? (
        <p className="border-b border-[var(--border)] bg-[var(--error-soft)] px-[var(--layout-content-margin)] py-2 text-xs text-[var(--error)]">
          {error}
        </p>
      ) : null}

      {!analysis ? (
        <div className="flex min-h-0 flex-1 items-center justify-center p-8">
          <div className="max-w-[46ch] text-center">
            <p className="text-sm text-[var(--text-secondary)]">
              Nothing has been analysed in this session.
            </p>
            <p className="mt-1 text-xs leading-relaxed text-[var(--text-muted)]">
              The analyst walks the source roots, builds the import graph, checks for
              cycles, dead-code candidates and duplicate bodies. Each run is a fresh
              read of the files on disk.
            </p>
          </div>
        </div>
      ) : (
        <div className="min-h-0 flex-1 overflow-y-auto">
          <div className="mx-auto w-full max-w-[var(--layout-page-max-width)] px-[var(--layout-content-margin)] py-4">
            <div className="grid grid-cols-3 gap-2 md:grid-cols-6">
              <Metric label="Modules" value={analysis.counts.modules} />
              <Metric label="Definitions" value={analysis.counts.definitions} />
              <Metric label="Import edges" value={analysis.counts.import_edges} />
              <Metric label="Cycles" value={analysis.counts.cycles} />
              <Metric label="Definite findings" value={analysis.counts.definite_findings} />
              <Metric label="Heuristic findings" value={analysis.counts.heuristic_findings} />
            </div>
            <p className="mt-2 text-[11px] text-[var(--text-muted)]">
              Analysed at {new Date(analysis.analyzed_at).toLocaleTimeString()} ·{" "}
              {plural(analysis.counts.unresolved_imports, "unresolved import")} ·{" "}
              {plural(analysis.counts.parse_errors, "parse error")}
            </p>

            {notice ? (
              <p className="mt-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-sunken)] px-3 py-2 text-xs text-[var(--text-secondary)]">
                {notice}
              </p>
            ) : null}

            <div className="mt-4 flex min-h-0 gap-4">
              <div className="w-[280px] shrink-0">
                <Input
                  value={filter}
                  onChange={(event) => setFilter(event.target.value)}
                  placeholder="Filter modules"
                  aria-label="Filter modules"
                  className="h-8 text-xs"
                />
                <div className="mt-2 max-h-[58vh] overflow-y-auto">
                  {visible.map((item) => (
                    <button
                      key={item.path}
                      type="button"
                      onClick={() => void inspect(item.path)}
                      className={
                        "mb-0.5 block w-full rounded-[var(--radius-sm)] px-2 py-1 text-left transition-colors " +
                        (item.path === selected
                          ? "bg-[var(--surface-active)]"
                          : "hover:bg-[var(--surface-hover)]")
                      }
                    >
                      <span className="block truncate font-mono text-[12px]">
                        {item.path}
                      </span>
                      <span className="text-[11px] text-[var(--text-muted)]">
                        {item.definitions} definitions
                      </span>
                    </button>
                  ))}
                  {visible.length === 0 ? (
                    <p className="px-2 py-2 text-xs text-[var(--text-muted)]">
                      No module matches that filter.
                    </p>
                  ) : null}
                </div>
              </div>

              <div className="min-w-0 flex-1">
                {module ? (
                  <>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h2 className="font-mono text-sm">{module.path}</h2>
                      <div className="flex items-center gap-1.5">
                        <Badge variant="outline">{module.package}</Badge>
                        {module.is_test ? <Badge variant="secondary">test</Badge> : null}
                      </div>
                    </div>

                    <div className="mt-3 grid gap-3 md:grid-cols-2">
                      <div className="rounded-[var(--radius-md)] border border-[var(--border)] p-3">
                        <h3 className="text-[11px] tracking-[var(--tracking-wide)] text-[var(--text-muted)]">
                          Definitions
                        </h3>
                        <ul className="mt-1.5 space-y-0.5 font-mono text-xs text-[var(--text-secondary)]">
                          {[...module.classes, ...module.functions].slice(0, 12).map((name) => (
                            <li key={name} className="truncate">
                              {name}
                            </li>
                          ))}
                          {module.definitions === 0 ? (
                            <li className="font-sans text-[var(--text-muted)]">None at this level.</li>
                          ) : null}
                        </ul>
                      </div>

                      <div className="rounded-[var(--radius-md)] border border-[var(--border)] p-3">
                        <h3 className="text-[11px] tracking-[var(--tracking-wide)] text-[var(--text-muted)]">
                          Impact
                        </h3>
                        {impact ? (
                          <div className="mt-1.5 space-y-1 text-xs text-[var(--text-secondary)]">
                            <p>
                              Imported by {plural(impact.importers.length, "module")}
                              {impact.transitive_importers.length > 0
                                ? ` (${impact.transitive_importers.length} transitively)`
                                : ""}
                            </p>
                            <p>{plural(impact.callers.length, "caller")}</p>
                            {impact.importers.slice(0, 5).map((importer) => (
                              <p key={importer} className="truncate font-mono text-[11px]">
                                {importer}
                              </p>
                            ))}
                          </div>
                        ) : (
                          <p className="mt-1.5 text-xs text-[var(--text-muted)]">
                            {busy === "inspect" ? "Reading the graph…" : "Nothing selected."}
                          </p>
                        )}
                      </div>
                    </div>

                    <div className="mt-3">
                      <h3 className="text-[11px] tracking-[var(--tracking-wide)] text-[var(--text-muted)]">
                        Findings in this module
                      </h3>
                      {findings.length === 0 ? (
                        <p className="mt-1.5 text-xs text-[var(--text-muted)]">
                          None. That is a statement about the checks that ran, not proof
                          the module is clean.
                        </p>
                      ) : (
                        <div className="mt-1.5 space-y-1">
                          {findings.map((finding) => (
                            <div
                              key={`${finding.kind}-${finding.detail}`}
                              className="rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--surface)] px-3 py-2"
                            >
                              <div className="flex items-center gap-1.5">
                                <Badge variant="outline">{finding.kind}</Badge>
                                <span className="text-[11px] text-[var(--text-muted)]">
                                  {finding.certainty}
                                </span>
                              </div>
                              <p className="mt-1 text-xs leading-relaxed text-[var(--text-secondary)]">
                                {finding.detail}
                              </p>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>

                    <div className="mt-4">
                      <h3 className="text-[11px] tracking-[var(--tracking-wide)] text-[var(--text-muted)]">
                        Patch proposals
                      </h3>
                      {proposals.length === 0 ? (
                        <p className="mt-1.5 text-xs text-[var(--text-muted)]">
                          No patch is proposed for this module. Only dead-code
                          candidates produce one; the patch is never applied here.
                        </p>
                      ) : (
                        <pre className="code-block mt-1.5 max-h-[40vh]">
                          {proposals.join("\n\n")}
                        </pre>
                      )}
                    </div>
                  </>
                ) : (
                  <p className="text-sm text-[var(--text-muted)]">Select a module.</p>
                )}
              </div>
            </div>

            {analysis.cycles.length > 0 ? (
              <div className="mt-6">
                <h3 className="text-[11px] tracking-[var(--tracking-wide)] text-[var(--text-muted)]">
                  Import cycles
                </h3>
                <ul className="mt-1.5 space-y-1 font-mono text-xs text-[var(--text-secondary)]">
                  {analysis.cycles.map((cycle) => (
                    <li key={cycle.join(">")}>{[...cycle, cycle[0]].join(" → ")}</li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>
        </div>
      )}
    </div>
  )
}
