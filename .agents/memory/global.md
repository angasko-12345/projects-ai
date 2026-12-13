# Global Memory

> Canonical shared context for the `D:\admin\code` workspace (main repository `D:\admin\code\projects`). Read this first, then `workspace.md`, then `project.md`, then the project-specific memory. `AGENTS.md` files remain the instruction layer; they are not memory.
>
> Last verified: 2026-11-13.

## User preferences

- **Preferred form of address: Sam Altman.** Use this name when addressing the user unless they change it. This is a user preference, not a model name or a runtime identity.
- Be brief and direct. Prefer concrete facts, paths, commands, and decisions over general advice.
- Use plain language. Correct mistakes plainly; do not bury corrections in acknowledgement language.
- Verify collaborator or agent claims against the workspace before treating them as facts.
- Resolve disagreements between agents directly, using current source, tests, and Git history as evidence.
- Preserve history. Archive before rewriting; do not silently delete useful records.
- Ask only when a decision is genuinely blocking or would materially expand scope.

## Environment

- Host: Windows, accessed through git-bash. Use POSIX commands and forward slashes.
- Workspace root: `D:\admin\code`.
- Main Git repository: `D:\admin\code\projects`.
- Temporary files and caches: `D:\tmp`.
- Python is available in product-local virtual environments; `D:\admin\code\content-experiments\history-yt\.venv\Scripts\python.exe` is Python 3.14.7 (history-yt was extracted standalone 2026-12-13).
- Chrome is installed.
- Live agent-home root: `D:\admin\code\cli_files`. Several `~` paths are symlinks into it; treat those as live storage, not mirrors.

## Global constraints

- Never store secrets, API keys, tokens, passwords, credentials, private keys, or secret values in memory.
- Do not copy individual outreach leads or personal information into memory. Outreach records stay aggregate-only.
- Never use broad staging (`git add -A`), reset, checkout, restore, clean, stash, or commit operations without explicit authorization.
- Do not modify application source, tests, project documentation, configuration, environment files, `AGENTS.md`, `pending_tasks.md`, Roblox Studio, or Obsidian as part of memory maintenance.
- Do not restart the Hermes gateway without separate authorization.
- Use explicit paths and verify archives/backups before overwriting anything.
- A dirty working tree is normal in this workspace. Do not treat `HEAD` as the working state; do not clean unrelated changes.
- The Obsidian vault and its synchronization hook are outside this memory operation and remain untouched.

## Long-term context

- The workspace is a multi-project container, not a single application. The main monorepo holds several independent Python products and a nested Roblox repository; QR Generator, TikTok Slop Factory, history-yt, and the YouTube niche-scan research tool were extracted to standalone repositories (`D:\admin\code\qr-generator` and `D:\admin\code\content-experiments`).
- AgentOps is the largest product and the source of most architecture and roadmap history; see `architecture.md` and `roadmap.md`.
- Side workspaces and the separate QR public distribution repository are indexed in `workspace.md`.
- The memory system was resynchronized on 2026-11-13. Older `buffy.md` and `project.md` content is preserved in `.agents/memory/archive/`.

## Memory protocol

### Read order

1. `global.md` — shared preferences, environment, constraints, protocol.
2. `workspace.md` — where each workspace/repository is and which memory owns it.
3. `project.md` — main-monorepo state and product index.
4. The project-specific file: `history-yt.md` (extracted product), `ride-a-noob.md`, or `side-workspaces.md`.
5. The relevant `AGENTS.md` for instructions and commands. Instructions outrank memory for how to work; live source/tests outrank both for what is true.

### Ownership

- `global.md` owns durable user preferences, environment, global constraints, long-term context, memory protocol, and dated runtime snapshots.
- `workspace.md` owns workspace/repository paths, types, relationships, and authoritative-memory pointers. It does not own detailed Git status.
- `project.md` owns main-monorepo Git state and the product index.
- `history-yt.md` (extracted product) owns historical history-yt implementation, architecture, verification, product risks, product-specific working-tree changes, and next inspection targets. It references `project.md` for shared repository state; current work happens in the standalone repository at `D:\admin\code\content-experiments`.
- `ride-a-noob.md` owns the separate Roblox repository's Git state, Studio context, architecture, constraints, and queue.
- `side-workspaces.md` owns `outreach`, `youtube-niche-scan` (extracted product, standalone at `D:\admin\code\content-experiments`), and `verytinyllm` detail, plus historical notes for removed workspaces. It links to `workspace.md` for paths/types.
- `architecture.md` owns AgentOps technical architecture only.
- `roadmap.md` owns the AgentOps roadmap only.
- `decisions.md` and `lessons.md` are append-only historical records, not current-state authorities.
- `audit.md` and the dated QR security file are historical evidence, not current instructions.
- Codex and Hermes own their own live memory files; project memory points to them and does not copy them.

### Rules

- One authoritative owner per fact. Other files link to the owner rather than reproducing the value.
- Use pointers with a file and heading where possible, e.g. `See project.md#repository-state`.
- Date every snapshot and label it: verified, documented but not re-verified, self-reported, historical, or intended future.
- Do not maintain competing project-status copies. Product files own detail; `project.md` owns the index and shared Git state.
- Append to `decisions.md` and `lessons.md`; never rewrite old entries.
- Treat agent-scoped memory as runbooks and session records. It never overrides the canonical owner.
- If two files disagree, the ownership table above decides; reduce the non-owner to a pointer.
- Do not claim live-agent synchronization until the agent's live store has been read back and, where relevant, reload has been verified.

## Agent memory locations

| Agent | Live location | Status |
|---|---|---|
| Codex | `~/.codex` → `cli_files/codex/home`; files under `memories/` | Live, generated memory; `memories/` is its own Git repository. |
| Hermes | `HERMES_HOME=D:\admin\code\cli_files\hermes`; `memories/MEMORY.md` and `USER.md` | Live; `MEMORY.md` capped at 2,200 characters; `USER.md` at 1,375. |
| Kilo | Runtime data at `~/.local/share/kilo`; project-scoped memory at `cli_files/kilo/memory/projects-70e550643ac4/` (`manifest.json` names `D:\admin\code\projects`) | Live, generated, and owned by Kilo itself — it holds `project.md`, `corrections.md`, `environment.md`, `index.kmem`, and session records. Do not hand-edit it. Its contents are agent-local facts, not canonical memory. |
| Oh-My-Pi | `~/.omp` → `cli_files/oh-my-pi/home` | Memory is `mnemopi` DB-backed; no safe markdown target. |
| Oh-My-Hermes | `OMH_HOME=cli_files/ohmyhermes/home` | `memory/consolidation.json` is a generated handoff, not an agent memory store. |
| Claude/OpenCode/Cline/Copilot/Gemini/Pi | `cli_files/<agent>/home` | Instruction files or no persistent memory found; do not treat `AGENTS.md`/`CLAUDE.md` as memory. |

## Runtime snapshots

### 2026-11-13

- Runtime self-report: Buffy on the DeepSeek V4.1 Flash Fast model.
- Source: session runtime self-report.
- Status: **self-reported, not independently verified.**
- This is a dated snapshot, not permanent identity. Do not infer capabilities, permissions, or behavior from it. Re-check before relying on it for a material decision.
- Keep this separate from the preferred form of address. “Sam Altman” is a user preference; it does not name the model or prove identity.
