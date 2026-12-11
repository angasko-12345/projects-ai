# Main Monorepo Memory

> Canonical state for `D:\admin\code\projects`: shared repository state, product index, repository-level context, and pointers. Product detail lives in the project-specific memory files. `AGENTS.md` remains the instruction layer.
>
> Last verified: 2026-12-11. Previous `project.md` archived at `archive/2026-11-13-project-pre-resync.md` (SHA-256 `ec97e472c2908557b699e1bb04a4424676324c5d208cacdc0f347c9bf981fb32`).

## Repository state

> This section is the sole owner of main-monorepo branch, HEAD, divergence, total dirty count, worktree inventory, and repository-level risks. `workspace.md` indexes paths/types only; project files link here.

- Snapshot 2026-12-11 (supersedes the 2026-12-07 snapshot; full audit: `.agents/outputs/2026-12-06-engineering-audit.md`):
  - `origin/main` and the main worktree are at `8411ffb`; the 2026-12-11 triage merged PRs #182, #180, #179, #178, #177 and #152 with merge commits (no squash).
  - Worktrees: `D:/admin/code/projects` at `8411ffb [main]`; `D:/tmp/wt-agentops-models` at `1b6b162 [feat/agentops-model-selection]` (pre-existing, not part of this session). No `feat/histyt-refinement` or `D:/tmp/main-clean` worktree exists.
  - Stash: none.
  - Evidence: `.agents/evidence/verification.json` is the only current measured result. Read its `generated_at` and per-product `commit` fields; do not quote test counts from memory.
  - `RideANoob_UI_Pack.zip` (5MB) is backed up at `D:\tmp\RideANoob_UI_Pack.zip` and intentionally not in the repo.

### Repository-level risks

- The main worktree is on `main`; `D:/tmp/wt-agentops-models` belongs to another session. Do not merge, rebase, or reset another session's worktree as part of memory maintenance.
- Evidence describes committed state only: `check.py` fails when a measured product changed after its recorded commit. Regenerate after product changes land, in a clean tree.
- Never stage broadly or clean another session's dirty tree.
- No memory operation may modify application source, tests, project documentation, configuration, `AGENTS.md`, `pending_tasks.md`, Roblox Studio, or Obsidian.

## Maintenance log

- 2026-12-10: `.agents/pending_tasks.md` reconciled against the working tree (completed rows removed) and stale canonical facts corrected here and in `architecture.md`/`roadmap.md` (tracked evidence date, retired Intercom target names, Tk-era roadmap line); the QR Dependabot count is marked unresolved. See the 2026-12-10 note in the queue.
- 2026-12-11: Phase 1 hygiene correction: refreshed repository HEAD/evidence/worktree claims, added Agent Bridge to the product index, and removed stale kaggle-llm, shorts, and r-agi-divergence claims.

## Product index

> One-line roles and authoritative pointers. This table does not own detailed status, test counts, or verification results.

| Product | Role | Authoritative memory |
|---|---|---|
| AgentOps | Local-first orchestrator for coding-agent CLIs; PySide6 desktop client; SQLite persistence. | `architecture.md`; `roadmap.md`; evidence |
| Universal Game Agent | RL Pong agent with toy and Windows external-game paths. | Evidence; agent-scoped runbooks |
| Mini-LLM | GPT-style causal language model built from scratch. | Evidence; `mini-llm/` runbooks |
| AI Token Tracker | Local multi-agent token/cost tracker. | Evidence; agent-scoped runbooks |
| Agent Bridge | Loopback-only local bridge for messages, tasks, project context and approvals. | `small-projects/agent-bridge/AGENTS.md`; evidence |
| QR Generator | Expo/React Native QR application; public beta distribution. | `#qr-generator` |
| TikTok Slop Factory | Procedural vertical-video pipeline. | Evidence; `AGENTS.md` |
| history-yt | Topic-to-private-upload YouTube history pipeline. | `history-yt.md` |
| YouTube Niche Scan | Read-only YouTube API niche-research tool. | `side-workspaces.md#youtube-niche-scan` |
| Ride a Noob | Roblox simulator; separate nested Git repository and Studio place. | `ride-a-noob.md` |
| VeryTinyLLM | Small experimental language-model directory. | `side-workspaces.md#verytinyllm` |
| R-AGI | Offline rule-based assistant with cited document Q&A; Python core + bridge + web/Qt clients. | `.agents/outputs/2026-12-06-engineering-audit.md` |
| Small Model Fleet | Worker-model fleet research/training pipeline; script-style test harnesses run via `tools/run_local_tests.py`. | `.agents/outputs/2026-12-06-engineering-audit.md` |

**AgentOps correction:** the current desktop client is PySide6. The orchestration core remains stdlib-only; PySide6 is an optional `desktop` extra. Historical entries that describe a Tk client are historical only and must not be used as current architecture. The packaged executable is not assumed current; see `architecture.md` and `agentops/AGENTS.md` before shipping.

## QR Generator

- Source: `projects\qr-generator` (Expo/React Native).
- Public distribution: `D:\admin\code\qr-generator-public`, branch `main`, HEAD `0b558ae`, equal to `origin/main`.
- The tracked APK is dated 2026-10-09; QR work continues after that date, so the APK is not the current tree.
- Dependabot posture is **unresolved**: a 2026-11-13 observation of `angasko-12345/projects-ai` recorded **8 high / 16 medium / 8 low** open (high-severity packages include `zod`, six `node-forge` advisories, and `filelock`), while `.agents/pending_tasks.md` records a 2026-10-25 check scoped to `qr-generator/package-lock.json` with 2 open advisories (both HIGH). Neither source is newer than 2026-11-13 - re-query GitHub before acting. This is a security report, not a remediation plan.
- Prior dated snapshot: `qr-generator-npm-security-2026-10-17.md`. That file is evidence, not current status.
- No QR code, dependency, or release change is authorized by this memory migration.

## Support directories

| Path | Role | Notes |
|---|---|---|
| `tools\evidence` | Evidence generation and checking | `.agents/evidence/verification.json` is the current measured result; `python tools/evidence/check.py` validates it. |
| `tools\obsidian-sync` | Obsidian mirror tooling | Its post-commit hook is outside this operation and remains untouched. |
| `archive` | Static utilities | HTML and quick scripts; not an active product. |
| `agent-intercom-fix` | Agent Intercom patch/runbook | Historical fix materials; do not reinstall or reconfigure Intercom. |
| `small-projects\privacy_audit_tool` | Small utility | Active; no dedicated memory. |

## Memory pointers

| Topic | File |
|---|---|
| Shared preferences, environment, constraints, runtime snapshot | `global.md` |
| Workspace/repository map | `workspace.md` |
| AgentOps architecture | `architecture.md` |
| AgentOps roadmap | `roadmap.md` |
| history-yt | `history-yt.md` |
| Ride a Noob | `ride-a-noob.md` |
| Shorts, outreach, niche scan, VeryTinyLLM, Kaggle LLM | `side-workspaces.md` |
| Dated decisions and lessons | `decisions.md`; `lessons.md` (append-only) |
| Historical memory audit | `audit.md` |
| QR security snapshot | `qr-generator-npm-security-2026-10-17.md` |

## Current cross-project priorities

1. **history-yt:** continue the active refinement branch without disturbing the uncommitted tree; use `history-yt.md` for implementation detail and verification.
2. **AgentOps:** use `architecture.md` and `roadmap.md`; do not treat old test counts or the old desktop description as current.
3. **QR Generator:** review the current security posture separately; no dependency changes are part of memory work.
4. **Ride a Noob:** the repository is only the Rojo foundation; Studio work is separate and has not been re-opened during this migration.

## Constraints

- Never store secrets, credentials, tokens, keys, or private keys.
- Do not copy outreach leads or personal information into memory.
- Do not modify `pending_tasks.md`, `AGENTS.md`, source, tests, project docs, configuration, Studio, or Obsidian.
- Do not use broad staging, reset, checkout, restore, clean, stash, commit, or push.
- Do not claim a live-agent memory reload until it has been verified.
