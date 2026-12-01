# Repository instructions (compatibility entrypoint)

The canonical repository instructions are [.agents/AGENTS.md](.agents/AGENTS.md).

This root file exists for tools that only discover `AGENTS.md` at the repository root. It is a compatibility shim, not an independent source of truth. Read the canonical file before substantial work.

Canonical memory lives in `.agents/memory/` and is separate from these instructions. Read it
in order: `global.md` (user preferences, environment, global constraints), `workspace.md`
(where each workspace and repository is), `project.md` (monorepo Git state and the product
index), then the product file — `history-yt.md`, `ride-a-noob.md`, `side-workspaces.md`, or
`architecture.md` plus `roadmap.md` for AgentOps. Memory records what is true; these files
record how to work. Live source, tests, and `git status` outrank both, and `decisions.md`,
`lessons.md`, and `archive/` are history rather than current state.

Measured test results are owned by `.agents/evidence/verification.json`. Never quote a test
count from memory, an instruction file, or another session's report — run the suite or read
that file.

Minimum rules while loading the canonical file:

- Work only within the assigned task and repository scope.
- Do not make uncoordinated edits to files another session owns; reviewers are read-only.
- This repository has several independent products. Read the `AGENTS.md` of the one you are changing — `agentops/AGENTS.md`, `universal-game-agent/AGENTS.md`, `small-projects/mini-llm/AGENTS.md`, `ai-token-tracker/AGENTS.md`, `tiktok-slop-factory/AGENTS.md`, `small-projects/privacy_audit_tool/AGENTS.md`, `qr-generator/AGENTS.md`, or `history-yt/histyt/AGENTS.md` — each has its own test command and they are not interchangeable. `rojo/ride-a-noob` is a separate nested repository with no instruction file; read `.agents/memory/ride-a-noob.md`.
- Where a product uses SQLite (`agentops`, `ai-token-tracker`), keep migrations additive and use explicit column names.
- Do not persist prompts, secrets, credentials, tokens, or private keys.
- Read `.agents/` for additional information regarding the overall state of the directory (may be inaccurate, do not treat as single source of truth.)
- Before working, do a (shallow/regular/deep, depending on user request, shallow is default option unless specified) review of the current project you are assigned to, then only work after.

<!-- antislop:start -->
## antislop
For UI, copy, people, mobile layout, or code comments work, load the antislop skill for the task:
- Core filter, always on: `antislop`
- UI / visual: `antislop-ui`
- Copy & text: `antislop-copywriting`
- People: `antislop-human`
- Mobile / responsive: `antislop-layoutmobile`
- Code comments: `antislop-code`
Before starting, ask the user when antislop applies: during the work, or after it is done.
<!-- antislop:end -->
