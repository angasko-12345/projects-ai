# Main Monorepo Memory

> Canonical state for `D:\admin\code\projects`: shared repository state, product index, repository-level context, and pointers. Product detail lives in the project-specific memory files. `AGENTS.md` remains the instruction layer.
>
> Last verified: 2026-12-07 (post-reconciliation). Previous `project.md` archived at `archive/2026-11-13-project-pre-resync.md` (SHA-256 `ec97e472c2908557b699e1bb04a4424676324c5d208cacdc0f347c9bf981fb32`).

## Repository state

> This section is the sole owner of main-monorepo branch, HEAD, divergence, total dirty count, worktree inventory, and repository-level risks. `workspace.md` indexes paths/types only; project files link here.

- Snapshot 2026-12-07 post-reconciliation (supersedes the 2026-12-06 snapshot in git history; full audit: `.agents/outputs/2026-12-06-engineering-audit.md`):
  - `origin/main` is `9791db7`: Waves 1–3 merged via PRs #108–#113 (ai-token hermeticity, mini-llm sync, histyt-clean, r-agi 2.0 + archive/trash, smf-reconcile, tasks-registry). All reconciled products are on main; the diverged duplicate lines no longer exist there.
  - `feat/histyt-refinement` still exists in the `projects` worktree (HEAD `5660a22` incl. the Dec 6 audit commits) with its original session's uncommitted files (r-agi archive overlay, mini-llm src cleanups, ai-token test) — those contents are now merged via the wave PRs, so the dirty copies are duplicates for that session to reconcile, not lost work. Do not stage broadly or clean the tree without coordinating.
  - Worktrees additionally include `D:/tmp/main-clean` (wave integration; branches `chore/main-baseline`, `fix/tasks-registry`, `fix/ai-token-tracker-hermeticity`, `feat/mini-llm-sync`, `feat/histyt-clean`, `feat/r-agi-2.0`, `chore/smf-reconcile`, `chore/ci-docs-agents-sync`).
  - Stash: none.
  - Evidence: recorded at `e80755e` (2026-11-02, Linux). Stale for mini-llm and ai-token-tracker since the wave merges (10 files changed); agentops/UGA records still describe unchanged files. Regeneration is a separate wave in the measurement environment — do not regenerate from a dirty or Windows tree.
  - `RideANoob_UI_Pack.zip` (5MB) is backed up at `D:\tmp\RideANoob_UI_Pack.zip` and intentionally not in the repo.

### Repository-level risks

- The `projects` worktree is on `feat/histyt-refinement`, whose reconciled content is merged on main but whose uncommitted duplicates remain; do not merge/rebase/reset it as part of memory maintenance.
- Evidence for mini-llm/ai-token-tracker is stale after the wave merges until regenerated in the measurement environment (Wave 5).
- Never stage broadly or clean another session's dirty tree.
- No memory operation may modify application source, tests, project documentation, configuration, `AGENTS.md`, `pending_tasks.md`, Roblox Studio, or Obsidian.

## Product index

> One-line roles and authoritative pointers. This table does not own detailed status, test counts, or verification results.

| Product | Role | Authoritative memory |
|---|---|---|
| AgentOps | Local-first orchestrator for coding-agent CLIs; PySide6 desktop client; SQLite persistence. | `architecture.md`; `roadmap.md`; evidence |
| Universal Game Agent | RL Pong agent with toy and Windows external-game paths. | Evidence; agent-scoped runbooks |
| Mini-LLM | GPT-style causal language model built from scratch. | Evidence; `mini-llm/` runbooks |
| AI Token Tracker | Local multi-agent token/cost tracker. | Evidence; agent-scoped runbooks |
| QR Generator | Expo/React Native QR application; public beta distribution. | `#qr-generator` |
| TikTok Slop Factory | Procedural vertical-video pipeline. | Evidence; `AGENTS.md` |
| history-yt | Topic-to-private-upload YouTube history pipeline. | `history-yt.md` |
| YouTube Niche Scan | Read-only YouTube API niche-research tool. | `side-workspaces.md#youtube-niche-scan` |
| Ride a Noob | Roblox simulator; separate nested Git repository and Studio place. | `ride-a-noob.md` |
| VeryTinyLLM | Small experimental language-model directory. | `side-workspaces.md#verytinyllm` |
| Kaggle LLM | Empty directory; not a product. | `side-workspaces.md#kaggle-llm` |
| R-AGI | Offline rule-based assistant with cited document Q&A; Python core + bridge + web/Qt clients. This branch (2.0) and `origin/main` (1.0) have diverged; canonical line undecided (2026-12-06 audit). | `.agents/outputs/2026-12-06-engineering-audit.md` |
| Small Model Fleet | Worker-model fleet research/training pipeline; script-style test harnesses run via `tools/run_local_tests.py` on this branch (main has a trimmed copy with no runner). | `.agents/outputs/2026-12-06-engineering-audit.md` |

**AgentOps correction:** the current desktop client is PySide6. The orchestration core remains stdlib-only; PySide6 is an optional `desktop` extra. Historical entries that describe a Tk client are historical only and must not be used as current architecture. The packaged executable is not assumed current; see `architecture.md` and `agentops/AGENTS.md` before shipping.

**AgentOps free-tier overhaul (2026-12-08, Linux Mint session):** Slices 1–3 landed locally on `main` (`23b371d`, `dda7747`, `3255468`, `4ceb966`; author emails rewritten to the GitHub noreply identity before push and evidence regenerated against the new hashes — see `.agents/evidence/verification.json`; not pushed — PR-based repo). `WorkerAdapter`/`ContextPacker` (`agentops/worker_adapter.py`, `context_pack.py`) model ready/cooldown/error workers and bounded handoff packs; `runtime.execution_mode: single_turn` (bundled default) makes `task`/GUI New Task run one human-in-the-loop turn, advanced by `agentops continue` / GUI Continue, with autonomous mode preserved for explicit config and programmatic `AppConfig`. GUI gained the sidebar Live Slot Strip, free-tier thread badges, Handoff, and Diff-pane Apply & Merge/Discard by reusing the existing merge/cleanup paths. `agent-bridge` was already in-repo at `small-projects/agent-bridge` (PR #137); Slice 3 added `agentops/agentops/adapters/web_bridge.py` behind `WorkerAdapter` (loopback HTTP, approval gate never auto-approved, `rate_limited`/`auth_expired`/`selector_broken` mapping) without modifying the bridge product. Evidence check is blocked only by the pre-existing untracked `ai-token-tracker/EVIDENCE_REPORT.md` (outside this task's scope).

## QR Generator

- Source: `projects\qr-generator` (Expo/React Native).
- Public distribution: `D:\admin\code\qr-generator-public`, branch `main`, HEAD `5ab0655`, **1 behind** `origin/main`.
- The tracked APK is dated 2026-10-09; QR work continues after that date, so the APK is not the current tree.
- Live Dependabot posture observed 2026-11-13 on `angasko-12345/projects-ai`: **8 high / 16 medium / 8 low** open. High-severity packages include `zod`, six `node-forge` advisories, and `filelock`. This is a security report, not a remediation plan.
- Prior dated snapshot: `qr-generator-npm-security-2026-10-17.md`. That file is evidence, not current status.
- No QR code, dependency, or release change is authorized by this memory migration.

## Support directories

| Path | Role | Notes |
|---|---|---|
| `tools\evidence` | Evidence generation and checking | `.agents/evidence/verification.json` is the current measured result; `python tools/evidence/check.py` validates it. |
| `tools\obsidian-sync` | Obsidian mirror tooling | Its post-commit hook is outside this operation and remains untouched. |
| `archive` | Static utilities | HTML and quick scripts; not an active product. |
| `agent-intercom-fix` | Agent Intercom patch/runbook | Historical fix materials; do not reinstall or reconfigure Intercom. |
| `small-projects\privacy_audit_tool` | Small utility | Inactive; no dedicated memory. |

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
