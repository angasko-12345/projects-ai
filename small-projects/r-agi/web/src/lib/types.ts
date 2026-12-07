export type PageId =
  | "chat"
  | "documents"
  | "knowledge"
  | "code"
  | "diagnostics"
  | "gaps"
  | "settings"

export interface Conversation {
  id: string
  title: string
  created_at: string
  updated_at: string
  preview: string
  message_count: number
}

export interface StoredMessage {
  id: number
  role: "user" | "assistant" | "system"
  content: string
  kind: string
  created_at: string
  meta: Record<string, unknown>
}

export interface SourceRef {
  kind: string
  name: string
  locator: string
  score: number
}

export interface TraceStep {
  label: string
  detail: string
  data: Record<string, unknown>
}

export interface Reply {
  sources: SourceRef[]
  trace: TraceStep[]
  confidence: number
  timings: Record<string, number>
}

export interface ConversationDetail {
  conversation: Conversation
  messages: StoredMessage[]
}

export interface ChatResult extends ConversationDetail {
  reply: Reply
}

export interface AppInfo {
  name: string
  full_name: string
  version: string
  build: string
  tagline: string
  description: string
  disclaimer: string
  project_root: string
  data_dir: string
  started_at: string
}

export interface Settings {
  theme: string
  sarcasm_level: number
  tts_enabled: boolean
  tts_rate: number
  voice_input_enabled: boolean
  vosk_model_path: string
  send_on_enter: boolean
  show_timestamps: boolean
  document_citations: boolean
  typing_indicator: boolean
  font_scale: number
  active_document_id: number
  "feature.specificity_tiebreak": boolean
  "feature.coverage_rescue": boolean
  "feature.relations": boolean
  "feature.context_persistence": boolean
  "feature.feedback": boolean
  "feature.reasoning": boolean
  [key: string]: string | number | boolean
}

export interface SettingSchemaEntry {
  key: string
  label: string
  description: string
  section: string
  control: "theme" | "switch" | "range" | "text" | "none"
  clients: string[]
  timing: "immediate" | "restart"
  default: string | number | boolean
}

export interface Bootstrap {
  app: AppInfo
  settings: Settings
  conversations: Conversation[]
  capabilities: {
    tts: boolean
    stt: boolean
    voice_detail: string
  }
}

export interface DocumentRecord {
  id: number
  name: string
  path: string
  kind: string
  pages: number
  words: number
  created_at: string
  last_opened_at: string
  characters: number
  first_line: string
}

export interface DocumentText {
  id: number
  name: string
  text: string
  pages: number
  page: number
  text_pages: number
  characters: number
  truncated: boolean
}

export interface DocumentMatch {
  line: number
  position: number
  snippet: string
}

export interface KnowledgeTopicSummary {
  key: string
  title: string
  verification: string
  source: string
  tags: string[]
}

export interface KnowledgeSummary {
  entries: number
  edges: number
  edge_relations: Record<string, number>
  by_verification: Record<string, number>
  topics: KnowledgeTopicSummary[]
}

export interface KnowledgeLink {
  key: string
  relation: string
  note: string
  inverse: boolean
}

export interface KnowledgeOverride {
  entry_key: string
  title: string
  body: string
  source: string
  verification: string
  curated_title: string
  curated_body: string
  created_at: string
  active: boolean
}

export interface KnowledgeTopic {
  key: string
  title: string
  body: string
  keywords: string[]
  aliases: string[]
  synonyms: string[]
  tags: string[]
  source: string
  updated: string
  verification: string
  provenance: string
  related: KnowledgeLink[]
  override: KnowledgeOverride | null
}

export interface PackFile {
  path: string
  name: string
  sha256: string
  entry_count: number
  imported_at: string
  enabled: boolean
}

export interface CodeModule {
  path: string
  package: string
  is_test: boolean
  classes: string[]
  functions: string[]
  definitions: number
}

export interface CodeFinding {
  kind: string
  certainty: string
  detail: string
  modules: string[]
  symbols: string[]
}

export interface CodeAnalysis {
  counts: Record<string, number>
  modules: CodeModule[]
  findings: CodeFinding[]
  cycles: string[][]
  analyzed_at: string
}

export interface CodeImpact {
  module: string
  importers: string[]
  transitive_importers: string[]
  callers: string[]
}

export interface Metric {
  label: string
  value: string
  detail: string
  percent: number | null
  level: string
}

export interface DiagnosticsSnapshot {
  cpu: Metric
  memory: Metric
  disk: Metric
  system_rows: [string, string][]
  runtime_rows: [string, string][]
  process_rows: [string, string][]
  captured_at: string
  available: boolean
  uptime: string
  uptime_seconds: number
}

export interface GapGroup {
  question: string
  count: number
  nearest: string
  last_seen: string
}

export interface MemoryFact {
  id: number
  fact: string
  category: string
  source: string
  created_at: string
  updated_at: string
}
