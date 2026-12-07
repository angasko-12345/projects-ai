/**
 * Provenance badges for one assistant message.
 *
 * Pure and unit-testable: the badge list depends only on the message `kind`
 * and the `sources` recorded for it, live on a reply or persisted in message
 * meta after a reload. The rules are deliberately narrow. A badge names a
 * recorded source subsystem; it never invents one, and there is no confidence
 * anywhere in this file: the bridge reports `confidence` as a constant 1.0
 * deterministic status, not a probability.
 */

export type ProvenanceBadgeVariant = "outline" | "destructive"

export interface ProvenanceBadge {
  label: string
  variant: ProvenanceBadgeVariant
}

/** One badge per distinct recorded source kind, in this fixed order. */
const SOURCE_BADGES: { kind: string; label: string }[] = [
  { kind: "fact", label: "Structured fact" },
  { kind: "math", label: "SymPy · exact" },
  { kind: "document", label: "Document citation" },
  { kind: "knowledge", label: "Curated knowledge" },
  { kind: "rule", label: "Derived by rule" },
  { kind: "memory", label: "Memory" },
  { kind: "diagnostics", label: "Diagnostics" },
  { kind: "task", label: "Task" },
  { kind: "acquisition", label: "Acquisition" },
]

/** Message kinds that claim a source, so a missing record reads as unknown. */
const UNKNOWN_SOURCE_KINDS = new Set(["knowledge", "math", "plot"])

/**
 * The source kinds actually present in `sources`. Anything that is not an
 * object with a recognised string `kind` is ignored, so malformed persisted
 * meta degrades to the kind-based fallback instead of throwing.
 */
function presentSourceKinds(sources: unknown): Set<string> {
  const present = new Set<string>()
  if (!Array.isArray(sources)) return present
  const recognised = new Set(SOURCE_BADGES.map((badge) => badge.kind))
  for (const entry of sources) {
    if (typeof entry !== "object" || entry === null || Array.isArray(entry)) {
      continue
    }
    const kind = (entry as { kind?: unknown }).kind
    if (typeof kind === "string" && recognised.has(kind)) present.add(kind)
  }
  return present
}

/**
 * Badges for an assistant message of the given reply/storage `kind`.
 *
 * - `fallback` says so plainly: "No answer".
 * - Otherwise one badge per distinct recorded source kind, in the fixed
 *   order above.
 * - With no recorded source, `document` still says "Document", and the kinds
 *   that claim a source (`knowledge`, `math`, `plot`) say "Unknown source"
 *   rather than guessing. Every other kind gets no badge.
 */
export function badgeForMessage(
  kind: string,
  sources: unknown
): ProvenanceBadge[] {
  if (kind === "fallback") return [{ label: "No answer", variant: "destructive" }]

  const present = presentSourceKinds(sources)
  const badges = SOURCE_BADGES.filter((badge) => present.has(badge.kind)).map(
    (badge) => ({ label: badge.label, variant: "outline" as const })
  )
  if (badges.length > 0) return badges

  if (kind === "document") return [{ label: "Document", variant: "outline" }]
  if (UNKNOWN_SOURCE_KINDS.has(kind)) {
    return [{ label: "Unknown source", variant: "outline" }]
  }
  return []
}
