# Main Monorepo Memory

> Canonical state for `D:\admin\code\projects`: shared repository state, product index, repository-level context, and pointers. Product detail lives in the project-specific memory files. `AGENTS.md` remains the instruction layer.
>
> Last verified: 2026-11-13. Previous `project.md` archived at `archive/2026-11-13-project-pre-resync.md` (SHA-256 `ec97e472c2908557b699e1bb04a4424676324c5d208cacdc0f347c9bf981fb32`).

## Repository state

> This section is the sole owner of main-monorepo branch, HEAD, divergence, total dirty count, worktree inventory, and repository-level risks. `workspace.md` indexes paths/types only; project files link here.

- Branch: `feat/histyt-refinement`.
- HEAD: `e454851` (“histyt: visual spec and per-scene archive resolution”).
- `main`: `4bde881`.
- Divergence: **28 ahead / 24 behind** `main` at the 2026-11-13 migration start.
- Dirty tree: **53 porcelain entries** at migration start — 24 modified tracked files and 29 untracked entries. This includes pre-existing history-yt source/test changes, both instruction files, Ride a Noob planning outputs, untracked Rojo tooling, and small-projects experiments. The memory migration adds its own files under `.agents/memory`; re-run `git status` before relying on the count.
- Worktrees: 6 total; **2 prunable** (`C:/Users/admin/WorkBuddy/Worktrees/projects/issue-12-review-verdict-gates-9f19a4cc` and `D:/admin/code/pr21-worktree`). Do not prune them as part of memory work.
- Stash: none.
- `HEAD` is **not** the working state. The history-yt changes are uncommitted on top of `e454851`.

### Repository-level risks

- The branch is substantially behind `main`; do not merge, rebase, reset, or checkout as part of memory maintenance.
- The dirty tree includes another session's work and untracked planning/tooling files. Never stage broadly or clean the tree.
- Two worktrees are marked prunable. Pruning is a separate Git operation requiring authorization.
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

**AgentOps correction:** the current desktop client is PySide6. The orchestration core remains stdlib-only; PySide6 is an optional `desktop` extra. Historical entries that describe a Tk client are historical only and must not be used as current architecture. The packaged executable is not assumed current; see `architecture.md` and `agentops/AGENTS.md` before shipping.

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
