import { FileUp, Trash2 } from "lucide-react"
import { useEffect, useRef, useState, type ReactNode } from "react"

import { ConfirmDialog } from "@/components/ConfirmDialog"
import { ErrorBanner } from "@/components/ErrorBanner"
import { PageHeader } from "@/components/PageHeader"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Switch } from "@/components/ui/switch"
import { api, errorMessage } from "@/lib/api"
import { plural } from "@/lib/format"
import type {
  AppInfo,
  ArchiveExport,
  ArchiveImportResult,
  MemoryFact,
  SettingSchemaEntry,
  Settings,
} from "@/lib/types"

function Row({
  label,
  description,
  children,
}: {
  label: string
  description?: string
  children: ReactNode
}) {
  return (
    <div className="flex items-center gap-4 border-b border-[var(--border)] px-3 py-2.5 last:border-b-0">
      <div className="min-w-0 flex-1">
        <div className="text-[13px]">{label}</div>
        {description ? (
          <div className="mt-0.5 text-[11px] leading-relaxed text-[var(--text-muted)]">
            {description}
          </div>
        ) : null}
      </div>
      <div className="shrink-0">{children}</div>
    </div>
  )
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h2 className="text-[11px] tracking-[var(--tracking-wide)] text-[var(--text-muted)]">
        {title}
      </h2>
      <div className="mt-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)]">
        {children}
      </div>
    </section>
  )
}

export function SettingsPage({
  app,
  settings,
  capabilities,
  onSettings,
  onDataChanged,
}: {
  app: AppInfo
  settings: Settings
  capabilities: { tts: boolean; stt: boolean; voice_detail: string }
  onSettings: (settings: Settings) => void
  onDataChanged: () => Promise<void>
}) {
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [scale, setScale] = useState(settings.font_scale)
  const [memories, setMemories] = useState<MemoryFact[]>([])
  const [features, setFeatures] = useState<SettingSchemaEntry[]>([])
  const [featuresLoaded, setFeaturesLoaded] = useState(false)
  const [confirm, setConfirm] = useState<null | "conversations" | "memory" | "reset">(
    null
  )
  const [exportBusy, setExportBusy] = useState(false)
  const [importBusy, setImportBusy] = useState(false)
  const [importOpen, setImportOpen] = useState(false)
  const [pendingArchive, setPendingArchive] = useState<unknown>(null)
  const archiveFileRef = useRef<HTMLInputElement | null>(null)

  const loadMemories = async () => {
    try {
      const payload = await api<{ memories: MemoryFact[] }>("/api/memory")
      setMemories(payload.memories)
    } catch (failure) {
      setError(errorMessage(failure))
    }
  }

  useEffect(() => {
    void loadMemories()
  }, [])

  // Labels, descriptions and the accepted key come from the server registry, so
  // this section cannot drift from the settings the bridge stores.
  useEffect(() => {
    void (async () => {
      try {
        const payload = await api<{ settings: SettingSchemaEntry[] }>(
          "/api/settings/schema"
        )
        setFeatures(payload.settings.filter((entry) => entry.section === "Features"))
      } catch (failure) {
        setError(errorMessage(failure))
      } finally {
        setFeaturesLoaded(true)
      }
    })()
  }, [])

  useEffect(() => {
    setScale(settings.font_scale)
  }, [settings.font_scale])

  useEffect(() => {
    document.documentElement.style.setProperty("--font-scale", String(scale))
  }, [scale])

  const update = async (changes: Record<string, string | number | boolean>) => {
    setError(null)
    setNotice(null)
    try {
      const payload = await api<{ settings: Settings }>("/api/settings", {
        method: "PATCH",
        body: changes,
      })
      onSettings(payload.settings)
    } catch (failure) {
      setError(errorMessage(failure))
    }
  }

  const act = async (action: string, message: string) => {
    setError(null)
    try {
      await api("/api/settings/action", { method: "POST", body: { action } })
      await onDataChanged()
      await loadMemories()
      setNotice(message)
    } catch (failure) {
      setError(errorMessage(failure))
    }
  }

  const exportArchive = async () => {
    setExportBusy(true)
    setError(null)
    setNotice(null)
    try {
      const payload = await api<ArchiveExport>("/api/archive")
      const date =
        payload.exported_at?.slice(0, 10) || new Date().toISOString().slice(0, 10)
      const filename = `r-agi-archive-${date}.json`
      const url = URL.createObjectURL(
        new Blob([JSON.stringify(payload, null, 2)], {
          type: "application/json;charset=utf-8",
        })
      )
      const anchor = document.createElement("a")
      anchor.href = url
      anchor.download = filename
      anchor.click()
      URL.revokeObjectURL(url)
      setNotice(`Exported ${filename}.`)
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setExportBusy(false)
    }
  }

  const stageImport = async (file: File | undefined) => {
    if (!file) return
    setError(null)
    setNotice(null)
    try {
      const parsed: unknown = JSON.parse(await file.text())
      setPendingArchive(parsed)
      setImportOpen(true)
    } catch (failure) {
      // A malformed file never reaches the bridge; say what the parser said.
      setError(errorMessage(failure))
    } finally {
      if (archiveFileRef.current) archiveFileRef.current.value = ""
    }
  }

  const runImport = async () => {
    setImportBusy(true)
    setError(null)
    setNotice(null)
    try {
      const payload = await api<ArchiveImportResult>("/api/archive", {
        method: "POST",
        body: { archive: pendingArchive },
      })
      await onDataChanged()
      await loadMemories()
      const imported = payload.imported
      setNotice(
        `Imported ${plural(imported.conversations, "conversation")}, ` +
          `${plural(imported.messages, "message")}, ` +
          `${plural(imported.documents, "document")}, ` +
          `${plural(imported.memories, "memory", "memories")}, and ` +
          `${plural(imported.settings, "setting")}.`
      )
    } catch (failure) {
      // Bridge validation wording (for example "That file is not an R-AGI
      // backup.") is shown as sent. No success is claimed on failure.
      setError(errorMessage(failure))
    } finally {
      setImportBusy(false)
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <PageHeader
        title="Settings"
        description="Stored in the same SQLite preferences the desktop client reads."
      />

      <ErrorBanner message={error} />

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-[720px] space-y-5 px-[var(--layout-content-margin)] py-5">
          {notice ? (
            <p className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-sunken)] px-3 py-2 text-xs text-[var(--text-secondary)]">
              {notice}
            </p>
          ) : null}

          <Section title="Appearance">
            <Row label="Theme" description="Both themes use the same monochrome palette.">
              <div className="flex gap-1">
                {["dark", "light"].map((theme) => (
                  <Button
                    key={theme}
                    size="sm"
                    variant={settings.theme === theme ? "secondary" : "ghost"}
                    onClick={() => void update({ theme })}
                  >
                    {theme === "dark" ? "Dark" : "Light"}
                  </Button>
                ))}
              </div>
            </Row>
            <Row
              label="Interface scale"
              description={`Type scaled to ${Math.round(scale * 100)}%.`}
            >
              <input
                type="range"
                min={0.85}
                max={1.35}
                step={0.05}
                value={scale}
                aria-label="Interface scale"
                className="w-[160px] accent-[var(--accent)]"
                onChange={(event) => setScale(Number(event.target.value))}
                onPointerUp={() => void update({ font_scale: scale })}
                onKeyUp={() => void update({ font_scale: scale })}
              />
            </Row>
          </Section>

          <Section title="Answers">
            <Row
              label="Sarcasm level"
              description="0 is flat, 5 is as dry as the personality engine gets."
            >
              <input
                type="range"
                min={0}
                max={5}
                step={1}
                value={settings.sarcasm_level}
                aria-label="Sarcasm level"
                className="w-[160px] accent-[var(--accent)]"
                onChange={(event) =>
                  void update({ sarcasm_level: Number(event.target.value) })
                }
              />
            </Row>
            <Row
              label="Show timestamps"
              description="Clock time beside each message in the transcript."
            >
              <Switch
                checked={settings.show_timestamps}
                onCheckedChange={(checked) => void update({ show_timestamps: checked })}
                aria-label="Show timestamps"
              />
            </Row>
            <Row
              label="Document citations"
              description="Answer cross-document questions with the page or line a sentence came from."
            >
              <Switch
                checked={settings.document_citations}
                onCheckedChange={(checked) =>
                  void update({ document_citations: Boolean(checked) })
                }
                aria-label="Document citations"
              />
            </Row>
          </Section>

          <Section title="Voice">
            <Row
              label="Text-to-speech"
              description={capabilities.voice_detail}
            >
              <Badge variant="outline">{capabilities.tts ? "available" : "not installed"}</Badge>
            </Row>
            <Row label="Speech rate" description={`${settings.tts_rate} words per minute.`}>
              <input
                type="range"
                min={120}
                max={260}
                step={5}
                value={settings.tts_rate}
                aria-label="Speech rate"
                className="w-[160px] accent-[var(--accent)]"
                onChange={(event) => void update({ tts_rate: Number(event.target.value) })}
              />
            </Row>
            <Row
              label="Microphone input"
              description={
                capabilities.stt
                  ? "Optional speech-to-text is installed. Microphone capture is a desktop-client feature; the web client does not record audio."
                  : "Speech input needs the optional vosk and sounddevice packages. The web client does not record audio either way."
              }
            >
              <Badge variant="outline">{capabilities.stt ? "installed" : "optional"}</Badge>
            </Row>
          </Section>

          <Section title="Chat">
            <Row
              label="Send on Enter"
              description={
                settings.send_on_enter
                  ? "Enter sends the message; Shift+Enter adds a line."
                  : "Enter adds a line; Ctrl+Enter sends the message."
              }
            >
              <Switch
                checked={settings.send_on_enter}
                onCheckedChange={(checked) =>
                  void update({ send_on_enter: Boolean(checked) })
                }
                aria-label="Send on Enter"
              />
            </Row>
            <Row
              label="Typing indicator"
              description="Show an animated placeholder while an answer is being computed."
            >
              <Switch
                checked={settings.typing_indicator}
                onCheckedChange={(checked) =>
                  void update({ typing_indicator: Boolean(checked) })
                }
                aria-label="Typing indicator"
              />
            </Row>
          </Section>

          <Section title="Features">
            {features.map((feature) => (
              <Row key={feature.key} label={feature.label} description={feature.description}>
                <Switch
                  checked={Boolean(settings[feature.key])}
                  onCheckedChange={(checked) =>
                    void update({ [feature.key]: Boolean(checked) })
                  }
                  aria-label={feature.label}
                />
              </Row>
            ))}
            {featuresLoaded && features.length === 0 ? (
              <div className="px-3 py-2.5 text-[11px] leading-relaxed text-[var(--text-muted)]">
                The feature list could not be loaded. Reload the page to try again.
              </div>
            ) : null}
            <div className="px-3 py-2.5 text-[11px] leading-relaxed text-[var(--text-muted)]">
              Flags are written to the same preferences the desktop client reads. The
              router is structural in this build and is always on.
            </div>
          </Section>

          <Section title="Memory">
            <div className="px-3 py-2.5">
              <div className="flex items-center justify-between">
                <div>
                  <div className="text-[13px]">Remembered facts</div>
                  <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                    Written by "remember …" in chat. {plural(memories.length, "fact")}.
                  </div>
                </div>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={memories.length === 0}
                  onClick={() => setConfirm("memory")}
                >
                  Clear all
                </Button>
              </div>
              {memories.length > 0 ? (
                <ul className="mt-2 max-h-[220px] space-y-1 overflow-y-auto">
                  {memories.map((memory) => (
                    <li
                      key={memory.id}
                      className="flex items-start gap-2 rounded-[var(--radius-sm)] border border-[var(--border)] px-2 py-1.5"
                    >
                      <div className="min-w-0 flex-1">
                        <p className="text-xs text-[var(--text-secondary)]">{memory.fact}</p>
                        <p className="text-[11px] text-[var(--text-muted)]">
                          {memory.category} · {memory.source}
                        </p>
                      </div>
                      <Button
                        size="icon-xs"
                        variant="ghost"
                        aria-label="Delete memory"
                        title="Delete memory"
                        onClick={() =>
                          void (async () => {
                            try {
                              const payload = await api<{ memories: MemoryFact[] }>(
                                `/api/memory/${memory.id}`,
                                { method: "DELETE" }
                              )
                              setMemories(payload.memories)
                            } catch (failure) {
                              setError(errorMessage(failure))
                            }
                          })()
                        }
                      >
                        <Trash2 className="size-3.5" />
                      </Button>
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          </Section>

          <Section title="Data">
            <input
              ref={archiveFileRef}
              type="file"
              accept=".json,application/json"
              className="hidden"
              aria-label="Import archive file"
              onChange={(event) => void stageImport(event.target.files?.[0])}
            />
            <Row
              label="Export archive"
              description="Download conversations, documents, memories and settings as one JSON file."
            >
              <Button
                size="sm"
                variant="secondary"
                disabled={exportBusy}
                onClick={() => void exportArchive()}
              >
                {exportBusy ? "Exporting…" : "Export archive"}
              </Button>
            </Row>
            <Row
              label="Import archive"
              description="Merge a backup exported by R-AGI. Imported items get new ids, so importing the same file again duplicates them."
            >
              <Button
                size="sm"
                variant="secondary"
                className="gap-1.5"
                disabled={importBusy}
                onClick={() => archiveFileRef.current?.click()}
              >
                <FileUp className="size-3.5" />
                Import archive
              </Button>
            </Row>
            <Row
              label="Clear conversations"
              description="Deletes every conversation and its messages. Documents and memory stay."
            >
              <Button size="sm" variant="ghost" onClick={() => setConfirm("conversations")}>
                Clear
              </Button>
            </Row>
            <Row
              label="Reset settings"
              description="Restores every preference to its shipped default, including the theme."
            >
              <Button size="sm" variant="ghost" onClick={() => setConfirm("reset")}>
                Reset
              </Button>
            </Row>
          </Section>

          <Section title="About">
            <Row label="Version" description={app.description}>
              <span className="font-mono text-xs text-[var(--text-secondary)]">
                {app.version} · {app.build}
              </span>
            </Row>
            <Row label="Project folder">
              <span className="max-w-[320px] truncate font-mono text-[11px] text-[var(--text-muted)]">
                {app.project_root}
              </span>
            </Row>
            <Row label="Data folder">
              <span className="max-w-[320px] truncate font-mono text-[11px] text-[var(--text-muted)]">
                {app.data_dir}
              </span>
            </Row>
            <div className="px-3 py-2.5 text-[11px] leading-relaxed text-[var(--text-muted)]">
              {app.disclaimer}
            </div>
          </Section>
        </div>
      </div>

      <ConfirmDialog
        open={confirm !== null}
        onOpenChange={(open) => {
          if (!open) setConfirm(null)
        }}
        title={
          confirm === "conversations"
            ? "Delete every conversation?"
            : confirm === "memory"
              ? "Clear remembered facts?"
              : "Reset every setting?"
        }
        description={
          confirm === "conversations"
            ? "This removes all conversations and messages from the database. It cannot be undone."
            : confirm === "memory"
              ? "Every remembered fact is deleted. The knowledge library is untouched."
              : "Theme, scale, sarcasm, voice and document preferences return to their defaults."
        }
        confirmLabel={confirm === "reset" ? "Reset" : "Delete"}
        destructive
        onConfirm={async () => {
          if (confirm === "conversations") await act("clear-conversations", "Conversations cleared.")
          if (confirm === "memory") await act("clear-memory", "Remembered facts cleared.")
          if (confirm === "reset") await act("reset-settings", "Settings reset to defaults.")
        }}
      />

      <ConfirmDialog
        open={importOpen}
        onOpenChange={(open) => {
          setImportOpen(open)
          if (!open) setPendingArchive(null)
        }}
        title="Import this archive?"
        description="Import merges this archive into the current data. Conversations, documents, memories and settings are added with new ids, so importing the same file again creates duplicates."
        confirmLabel="Import archive"
        onConfirm={runImport}
      />
    </div>
  )
}
