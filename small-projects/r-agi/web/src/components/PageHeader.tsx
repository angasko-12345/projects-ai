import type { ReactNode } from "react"

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string
  description: string
  actions?: ReactNode
}) {
  return (
    <header className="flex h-[var(--layout-header-height)] shrink-0 items-center gap-4 border-b border-[var(--border)] px-[var(--layout-content-margin)]">
      <div className="min-w-0">
        <h1 className="truncate text-md font-medium text-[var(--text-primary)]">
          {title}
        </h1>
        <p className="truncate text-xs text-[var(--text-muted)]">{description}</p>
      </div>
      {actions ? <div className="ml-auto flex shrink-0 items-center gap-2">{actions}</div> : null}
    </header>
  )
}
