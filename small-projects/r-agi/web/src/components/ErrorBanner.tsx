export function ErrorBanner({ message }: { message: string | null }) {
  if (!message) return null
  return (
    <p className="border-b border-[var(--border)] bg-[var(--error-soft)] px-[var(--layout-content-margin)] py-2 text-xs text-[var(--error)]">
      {message}
    </p>
  )
}
