# AI Token Tracker

Local desktop GUI that shows how many AI tokens every AI agent and tool on your computer has consumed. Everything is stored in a local SQLite file; no cloud backend, no accounts.

## Requirements

- Python 3.10+
- PySide6 (`pip install PySide6`)
- On Python 3.10, `tomli` for the accounts file (`pip install tomli`; `pip install .` pulls it in automatically)

## Run

Double-click `AI-Token-Tracker.bat`, or from a terminal:

```bat
cd ai-token-tracker
python -m token_tracker
```

On launch the app syncs every registered collector (read-only against their local data) and shows three tabs:

**Dashboard**
- tokens today / last 7 days / last 30 days / all time, each with an exact vs estimated split
- the all-time card appends reported cost (`cost $X across N events`) when sources report cost; missing cost data never shows as $0.00
- daily usage chart (last 30 days, UTC days)
- three breakdown tables (by tool, by provider, by model), each with a group-by selector (tool, provider, model, agent), sortable by any column

**Sources**
- coverage indicator: `Tracked agents 10/10 · exact 10/10 · unavailable 7`
- rollup tables aggregating independently by agent, provider, and model
- collector status table: colored status dot (green exact / yellow estimated / gray unavailable / red error), source, tool, last successful sync, events imported, and the error message when the source is unavailable or a sync fails

**Recent events**
- every stored event, newest first, sortable by any column
- filter by free text (provider, model, agent, project), by provider, and by exact vs estimated
- estimated rows are marked `estimated` in amber; exact rows say `exact`

Header actions:
- `Sync sources` runs every collector (safe to repeat; idempotent, see deduplication below; the last sync result stays visible in the header)
- `Import CSV/JSON` imports a previously exported file (validated before writing, idempotent; a bad row aborts the whole import)
- `Export CSV` / `Export JSON` dump every normalized event (refuses to overwrite the tracker database itself)
- `Dark` / `Light` toggles the theme; the choice persists across restarts (QSettings)

## Collectors

All collectors read official local data read-only and import full history on every sync, so repeated syncs never duplicate events.

| Source | Data | Capability | Historical |
|---|---|---|---|
| OpenCode | `~/.local/share/opencode/opencode.db` (`OPENCODE_DB` overrides) | exact | full history |
| Kilo | `~/.kilo/share/kilo.db` or `~/.local/share/kilo/kilo.db` (`KILO_DB` overrides) | exact | full history |
| Hermes | Hermes session/usage SQLite (`HERMES_STATE_DB` overrides) | exact | full history |
| Codex | Codex rollout session files, live `sessions/` and `archived_sessions/` (`CODEX_SESSIONS` overrides) | exact | full history |
| Pi | Pi session JSONL dirs (`PI_SESSIONS` overrides) | exact | full history |
| Oh My Pi | Oh My Pi session JSONL dirs (`OMP_SESSIONS` overrides) | exact | full history |
| **GitHub Copilot** | Copilot CLI `events.jsonl` (AppData) | exact | full history |
| **Claude Code** | `~/.claude/projects/*.jsonl` (`CLAUDE_PROJECTS` overrides) | exact | full history |
| **Cline** | `~/.cline/data/sessions/*.messages.json` (`CLINE_SESSIONS` overrides) | exact | full history |
| **DeepSeek Harness** | `~/dsh/sessions/**/session.v4.jsonl.zstd` (`DSH_SESSIONS` overrides) | exact | full history |
| OpenRouter | official usage API | unavailable (HTTP 403) | — |
| Google Gemini | aggregate-only exports (double-count risk) | unavailable | — |
| OpenAI | official usage API, no key configured | unavailable | — |
| **Antigravity** | local protobuf conversations (no usage fields) | unavailable | — |
| **FreeBuff/Codebuff** | context-size telemetry only | unavailable | — |
| **free-claude-code** | empty local DB; delegates to other CLIs | unavailable | — |
| **Gemini CLI** | config only; no session data | unavailable | — |

OpenCode's message-level token sums reconcile exactly with its own session rollups, so imported events are marked **exact**. Messages or sessions without recorded usage are skipped, never guessed. Claude Code sessions carry no cost field, `<synthetic>` client placeholders (including zero-usage copies) are skipped rather than stored as zero-token requests, and Hermes rows whose pricing engine produced nothing store cost as missing (shown as `-`), never as a fabricated $0.00. Unavailable sources are shown with a gray dot and their reason in the status table; a sync that fails (locked file, missing store) shows a red error dot instead, so a transient failure is never reported as "audited and found unavailable"; estimates only ever enter the database through manual import, never from a collector.

## Headroom (remaining limits, headless)

`python -m token_tracker headroom` reports how much of each provider's usage window is used and when it resets, from data already on the machine. It never estimates a limit from token counts, never reads a stored login or OAuth token, and never stores a key. It is separate from the GUI and the usage database: no PySide6 import, no writes to `usage.db`.

```powershell
cd ai-token-tracker
python -m token_tracker headroom                 # short table, times in local time
python -m token_tracker headroom --json          # versioned JSON (schema below)
python -m token_tracker headroom --json --out "$env:LOCALAPPDATA\ai-token-tracker\headroom.json"
```

Options: `--offline` (skip network sources), `--codex-dir DIR`, `--claude-file FILE`, `--stale-after SECONDS`, `--max-codex-files N` (default 40), `--out FILE` (atomic write, for a consumer that reads a file). Exit code is 0 whenever a document is produced, including when every source is missing; 2 on bad arguments.

### Sources

| Provider | Source (`source`) | What is read | Needs |
|---|---|---|---|
| `codex` | `codex-rollout` | `payload.rate_limits` on `event_msg`/`token_count` lines in the newest Codex rollout files (`sessions/` and `archived_sessions/`, same discovery as the usage collector, `CODEX_SESSIONS` overrides) | nothing; read-only |
| `claude` | `claude-statusline` | the local ledger written by the opt-in status line tee (below) | installing the tee once |
| `openrouter` | `openrouter-key` | `GET https://openrouter.ai/api/v1/key` | `OPENROUTER_API_KEY` already set in the environment; otherwise skipped. The key goes only to OpenRouter and is never written or printed |

Known gaps, reported rather than filled in:
- `codex exec` and API-key Codex sessions write `rate_limits: null`; if those are the only recent rollouts, Codex is `no_data`.
- Claude Code exposes `rate_limits` only to the status line, only for Pro/Max (or a spend-limited gateway), and only after the first response. Headless `claude -p` runs no status line, so it never feeds the ledger.
- One Codex and one Claude account per machine are assumed; per-account keys are future work.

### Claude status line tee (opt-in)

`token_tracker/statusline_tee.py` is stdlib-only and runs as a plain script from any directory. It reads the status line JSON from stdin, appends `{observed_at, session_id, claude_version, rate_limits}` to the ledger when `rate_limits` is present, then runs your existing status line command with the same stdin and passes its stdout and exit code through unchanged. A failure to write the ledger never breaks the status line. The ledger is capped at about 1 MB (rewritten with the newest 500 records).

Ledger location: `TOKEN_TRACKER_CLAUDE_STATUSLINE`, else `TOKEN_TRACKER_LIMITS_DIR/claude-statusline.jsonl`, else `%LOCALAPPDATA%\ai-token-tracker\limits\claude-statusline.jsonl` on Windows (`$XDG_STATE_HOME`, default `~/.local/state`, elsewhere).

In `~/.claude/settings.json` (forward slashes; Claude Code runs the command through Git Bash or PowerShell):

```json
{
  "statusLine": {
    "type": "command",
    "command": "python C:/path/to/projects-ai/ai-token-tracker/token_tracker/statusline_tee.py --command \"powershell -NoProfile -File C:/Users/you/.claude/statusline.ps1\""
  }
}
```

Without `--command` (or `-- argv...`) the tee prints a short `5h 23% | 7d 41%` line itself. To uninstall, put your original command back.

### JSON schema (`schema_version` 1)

Stable contract for consumers such as an AgentOps routing gate. Fields are only ever added within version 1; a rename, removal or meaning change bumps `schema_version`. Consumers should reject an unknown `schema` or a `schema_version` they do not know, and treat that like a missing file.

```json
{
  "schema": "ai-token-tracker/headroom",
  "schema_version": 1,
  "generated_at": "2027-01-15T08:00:00Z",
  "thresholds": {"warn_percent": 80.0, "critical_percent": 95.0},
  "providers": [
    {
      "provider": "codex",
      "source": "codex-rollout",
      "status": "ok",
      "detail": "newest snapshot per window from 12 newest rollout file(s)",
      "location": "C:\\Users\\you\\.codex\\sessions",
      "warnings": [],
      "windows": [
        {
          "source": "codex-rollout",
          "window": "5h",
          "limit_id": "codex",
          "window_minutes": 300,
          "unit": "percent",
          "used": 62.0,
          "limit": 100.0,
          "remaining": 38.0,
          "used_percent": 62.0,
          "resets_at": "2027-01-15T09:00:00Z",
          "resets_at_basis": "reported",
          "reset_interval": null,
          "as_of": "2027-01-15T07:50:00Z",
          "age_seconds": 600,
          "freshness": "fresh",
          "state": "ok",
          "reached": false,
          "elapsed_percent": 76.667,
          "pace": 0.809,
          "plan_type": "plus"
        }
      ]
    }
  ]
}
```

All timestamps are UTC ISO-8601 (`Z`). `providers` always lists `codex`, `claude`, `openrouter`, in that order.

Provider fields:

| Field | Meaning |
|---|---|
| `provider` | `codex`, `claude` or `openrouter` |
| `source` | where the readings come from (table above) |
| `status` | `ok` (has windows), `no_data` (source present, no limit readings), `not_configured` (source absent or opt-in not set up), `skipped` (`--offline`), `error` (source could not be read; `detail` says why) |
| `detail`, `location` | human explanation; the file/dir/URL read (never a key) |
| `warnings` | skipped malformed lines or windows, counted |
| `windows` | one entry per window, empty unless `status` is `ok` |

Window fields:

| Field | Meaning |
|---|---|
| `window` | label by length, never by slot: `5h`, `weekly`, other `Nh`/`Nd`; `spend` (Claude gateway spend limit); OpenRouter `key_credits`, `budget`, `free_daily_requests` |
| `limit_id` | provider's quota id: Codex `codex`/`premium`/...; Claude `five_hour`/`seven_day`/`spend_limit`; OpenRouter `key_limit`, the budget `scope`, `free_model_daily_requests` |
| `window_minutes` | window length, or `null` when the provider does not state one |
| `unit` | `percent` (used/limit out of 100), `usd`, or `requests` |
| `used`, `limit`, `remaining` | in `unit`; `null` when not reported |
| `used_percent` | 0-100 (can exceed 100 for spend), `null` when not derivable |
| `resets_at` | when the window resets; `null` when not reported (never guessed) |
| `resets_at_basis` | `reported`, or `documented_utc_day` for OpenRouter free requests (resets at 00:00 UTC per OpenRouter's docs) |
| `reset_interval` | provider-stated period (`daily`/`weekly`/`monthly`) when given |
| `as_of`, `age_seconds` | when the reading was observed, and how old it is now |
| `freshness` | `fresh`; `stale` (older than a quarter of the window, capped at 6 h; 1 h when the length is unknown; `--stale-after` overrides); `expired` (`resets_at` has passed, so the reading describes a window that is over); `unknown` (no observation time) |
| `state` | `ok` < 80% <= `warn` < 95% <= `critical`; `exhausted` at >= 100% or when Codex reports `rate_limit_reached_type` (applied to that snapshot's fullest window); `unknown` when expired or no percentage. A `stale` reading keeps its state: usage inside a window only rises until the reset, so a stale value is a lower bound |
| `reached` | the provider said this limit was hit |
| `elapsed_percent`, `pace` | how far through the window `as_of` was, and `used_percent / elapsed_percent` (> 1 means ahead of a sustainable rate); `null` when the window length or reset is unknown, or the window expired |
| `plan_type` | Codex plan (`plus`, `pro`, ...) when reported |

Suggested gate reading (not built here): route away from a window in `exhausted`/`critical`; treat `unknown`, `stale`, `no_data`, `not_configured` and `error` as "no trustworthy signal" under the gate's own policy; never read a missing number as 0%.

## Per-account limits, usage and handoff

`python -m token_tracker usage` and the GUI Dashboard report progress against limits you configure in an accounts file (below). Headroom (above) reports provider-reported readings. These limits are the user's own estimates: the app assumes no built-in provider limit and never claims a configured limit is an official provider limit.

### Accounts file

The accounts file is `$AI_TOKEN_TRACKER_ACCOUNTS` if that variable is set, else `~/.ai-token-tracker/accounts.toml`. If the file is missing, no limits are tracked and the app still works.

```toml
[[account]]
name = "claude-main"
tool = "claude"
window = "5h"
match = { path = "D:/projects/my-app", session_dir = "C:/Users/you/.claude/projects" }
limit_tokens = 500000
limit_messages = 100
warn_percent = 80
critical_percent = 95
reset_anchor = "first_message"
```

| Key | Meaning |
|---|---|
| `name` | account name, unique in the file; used by `handoff --account NAME` |
| `tool` | collector source, for example `claude`, `codex` or `opencode` |
| `window` | `5h`, `weekly` or `monthly` |
| `match` | optional; `path` and `session_dir` are both optional inside it. `path` is a project path prefix, matched on path-segment boundaries |
| `limit_tokens`, `limit_messages` | tokens / messages allowed in one window. `0` or absent means unset |
| `warn_percent`, `critical_percent` | thresholds in percent. Defaults: 80 and 95 |
| `reset_anchor` | `"first_message"` for a rolling window, or a fixed table: `{ weekday = "mon", time = "09:00" }` (weekly) or `{ day = 1, time = "00:00" }` (monthly) |

Loading is strict. An unknown tool, an unknown key, a duplicate account name, a bad anchor, or `warn_percent >= critical_percent` is an error.

### Windows and states

A rolling `first_message` window starts at the first message in the window and rolls forward from there. Weekly and monthly windows can instead use a fixed anchor (table above). Progress is the maximum of the token percent and the message percent when both limits are set.

| State | Meaning |
|---|---|
| `ok` | progress is below `warn_percent` |
| `warning` | progress has reached `warn_percent` but is below `critical_percent` |
| `critical` | progress has reached `critical_percent` but is below 100% |
| `exhausted` | progress is 100% or more |
| `idle` | a rolling window has expired; progress is 0% and the next window starts on the next message |
| `no-limit` | no limit is configured for the account |
| `no-data` | no events are recorded for that source yet |

The Dashboard `Account limits` pane shows a gauge per configured account. Tray notifications fire once per window per threshold crossed (`warn_percent`, then `critical_percent`; 80% / 95% by default).

### CLI: usage

```
python -m token_tracker usage
python -m token_tracker usage --json
python -m token_tracker usage --accounts PATH --db PATH
```

`usage` prints a human table. `--accounts PATH` and `--db PATH` are optional. `--json` prints one document with schema `ai-token-tracker/usage`, version 1, for AgentOps routing:

```json
{
  "schema": "ai-token-tracker/usage",
  "schema_version": 1,
  "generated_at": "2027-01-15T08:00:00Z",
  "accounts": [
    {
      "account_name": "claude-main",
      "tool": "claude",
      "window": "5h",
      "state": "warning",
      "window_start": "2027-01-15T06:00:00Z",
      "resets_at": "2027-01-15T11:00:00Z",
      "used_tokens": 400000,
      "used_messages": 82,
      "limit_tokens": 500000,
      "limit_messages": 100,
      "token_pct": 80.0,
      "message_pct": 82.0,
      "pct": 82.0,
      "warn_percent": 80,
      "critical_percent": 95,
      "events_total": 82,
      "limit_is_estimate": true
    }
  ]
}
```

`limit_is_estimate` is `true` on every entry: the limit came from your accounts file, not from the provider.

### Handoff note

A handoff note collects enough of the current session to paste into the next session when you switch agents or accounts.

In the GUI, the header `Handoff note…` button opens a picker. It works with zero accounts configured: the picker lists configured accounts plus detected local sessions (`claude`, `codex`, `opencode`, `kilo`, …), and a hint line shows the accounts file path in use. The preview dialog offers `Copy` and `Save…`.

From the CLI:

```powershell
python -m token_tracker handoff --account claude-main
python -m token_tracker handoff --source codex [--path <project dir>] [--session-dir <dir>] [--out <file>]
```

With no `--out`, the note is written to `./handoff-<YYYY-MM-DD>.md`. The note contains:

- a header saying to paste the note into the next session
- an account / tool / window usage line
- a session and transcript line
- the working directory, plus git branch and status
- the original task (the first user message)
- files touched
- the last 5 user/assistant turns (trimmed)
- open TODOs / next steps from the last assistant message

If a source has no readable message text, or no session yet, generation still succeeds: the note carries the account usage line and git status from `match.path`, and an explicit `transcript: unavailable for <tool>` line. Generation fails only when the source is unknown, or when neither a session nor a `match.path` exists.

Extraction is read-only. It never reads credentials or auth files and never modifies agent configuration. Supported sources: Claude/Codex/Pi/OhMyPi/Cline/DSH session files, OpenCode/Kilo SQLite transcripts, Hermes session metadata (the rollup database has no message text), and Copilot, best-effort from session events.

## Agent vs provider, and deduplication

An agent and a provider are tracked independently: OpenCode -> OpenRouter -> model X and OMP -> OpenRouter -> model X are one agent attribution each, one shared provider. Content identity of a canonical usage event is `request_id` when a source provides one, otherwise a fallback key of provider + model + token counts + timestamp bucketed to 5 seconds. Content dedup applies only across different sources (the same underlying request seen from two sources collapses into one row, keeping the first-seen attribution); two events from the same source with different ids are never content-merged, and zero-token rows stay distinct.

## Configuration

Each collector looks for its source in layers, most specific first:

1. **Per-source environment variable** — `OPENCODE_DB`, `KILO_DB`, `HERMES_STATE_DB`, `CODEX_SESSIONS`, `PI_SESSIONS`, `OMP_SESSIONS`, `CLAUDE_PROJECTS`, `CLINE_SESSIONS`, `DSH_SESSIONS`. Point one at the source's own store and that source reads nothing else.
2. **The source's standard local path** — e.g. `~/.claude/projects`, `~/.codex/sessions`, Cline's `~/.cline/data/sessions`, Copilot's `%APPDATA%/Code/User/globalStorage/github.copilot-chat/session-state`.
3. **The per-agent data directory** — an optional directory holding collected agent trees laid out as `<data_dir>/<agent>/home/...`: `kilo/home/share/kilo.db`, `claude/home/projects`, `cline/home/data/sessions`, `dsh/sessions`, `pi/home/agent/sessions`, `oh-my-pi/home/agent/sessions`, `codex/home/sessions`, `hermes/state.db`, `copilot/home/session-state`.

Layer 3 is configured by, in order:

- the `TOKEN_TRACKER_DATA_DIR` environment variable, or
- `data_dir` in the config file — `%APPDATA%/ai-token-tracker/config.json` on Windows, `$XDG_CONFIG_HOME/ai-token-tracker/config.json` (else `~/.config/...`) everywhere else:

```json
{"data_dir": "~/.ai-token-tracker/cli_files"}
```

- otherwise it defaults to your home directory, so `~/kilo/home/share/kilo.db` and friends are checked before the collector reports the source as missing.

A configured location that does not exist is an error, not a silent fallback to the default: the source's status shows a red error dot naming the variable or config file and the path, so a typo never looks like "that agent is not installed". `~` is expanded in configured values.

## Database

Default location:

- `D:/ai-token-tracker/usage.db` when `D:` exists (Windows preferred location)
- otherwise `%LOCALAPPDATA%/ai-token-tracker/usage.db`

Override with the `AI_TOKEN_TRACKER_DB` environment variable.
If it names a directory, the tracker stores `usage.db` inside it.

## OpenCode data source

Reads OpenCode's own database (`~/.local/share/opencode/opencode.db`, `OPENCODE_DB` overrides), assistant messages only, `data.tokens` per message joined with `session.directory` for the project. OpenCode's message-level token sums reconcile exactly with its own session rollups, so imported events are marked **exact**. Messages without recorded usage are skipped, never guessed.

## Token accounting

`total = input + output + cache_read + cache_write + reasoning` (reasoning is a separate component in OpenCode's own totals, verified against its `tokens.total` on sampled messages).

Collector-verified inclusive/exclusive semantics:
- **GitHub Copilot**: `usage.inputTokens` is the total including cache reads/writes; `tokenDetails.input.tokenCount` is the exclusive non-cached input (`33 + 436512 + 75452 == 511997` in the live store) and is used directly. `usage.outputTokens` includes reasoning.
- **Claude Code**: Anthropic semantics, `input_tokens` excludes cache, `output_tokens` includes thinking (split out).
- **Codex**: `usage.input_tokens` includes cached input; `output_tokens` includes reasoning; both split. Per rollout file one record type is read: `token_usage_record` when present (newer CLIs also write `event_msg`/`token_count` for the same responses, which is then ignored so nothing counts twice), otherwise `token_count` (`info.last_token_usage`, or the delta of `info.total_token_usage`; repeated snapshots skipped). The sibling of the found sessions dir (`sessions` <-> `archived_sessions`) is scanned too; a rollout present in both is read once, live copy first.
- **Cline**: `inputTokens` includes cache reads/writes; split.
- **Hermes**: API-counted rollups where `input + output + cache_read + cache_write = api-reported total`.

## Tests

```bat
cd ai-token-tracker
python -m unittest discover -s tests
```
