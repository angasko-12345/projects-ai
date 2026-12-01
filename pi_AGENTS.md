# Pi instructions (compatibility entrypoint)

The canonical Pi-specific instructions are [.agents/pi_AGENTS.md](.agents/pi_AGENTS.md).

This root file exists for tools that only discover `pi_AGENTS.md` at the repository root. It is a compatibility shim, not an independent source of truth. Read the canonical file before work involving AgentOps.

Minimum rules while loading the canonical file:

- Pi is a lead implementer; coordinate before editing files another agent session owns.
- Reviewers work read-only in `D:\tmp\agentops-review-*` snapshots. Antigravity may review while its quota has capacity; do not task it once its quota is used up. Never task Codex or Claude.
- Each product has its own test command; read the `AGENTS.md` for the product you are changing. Keep SQLite migrations additive, redact persisted data, and keep GUI updates on the Qt GUI thread.
- Read `.agents/AGENTS.md`, `.agents/team.md`, `.agents/pending_tasks.md` (the live task queue), and `tasks/after-task.md` before substantial work. Canonical memory starts at `.agents/memory/global.md`, then `workspace.md`, `project.md`, then the product file. `tasks/task.md` is the active-task slot; completed records are archived under `.agents/memory/archive/`.
