# Repository instructions

This is the canonical repository instruction file. The root `AGENTS.md` is only a compatibility entrypoint for tools that discover instructions at the repository root.

**NOTE: THIS MAY BE INACCURATE OR OUTDATED. DO NOT TREAT AS SOURCE OF TRUTH.**

**Scope of authority.** This file is authoritative for *how to work here* — process, roles,
commands, and cross-product rules. It is not authoritative for product state, versions, or
test counts: `.agents/memory/project.md` owns repository state, each product's local
`AGENTS.md` owns that product's facts, and `.agents/evidence/verification.json` owns measured
results. Where those disagree with this file about their own subject, they win and this file
needs correcting.

## Project identity and scope

- This repository is a container for several independent products plus the process material agents use to work on them. `.agents/memory/project.md#product-index` is the authoritative inventory — do not restate its count here; it has already gone stale twice. The products do not depend on each other, and a change in one is not a change in the other. Each product's local instruction file is named below.
  - `agentops/` — a local-first orchestrator for installed coding-agent CLIs. It plans, implements, verifies, reviews, persists, and merges work in isolated Git worktrees. See `agentops/AGENTS.md`.
  - `universal-game-agent/` — a reinforcement-learning agent that plays Pong, including a Windows-only path that plays a real external game window through screen capture and real keyboard input. See `universal-game-agent/AGENTS.md`.
  - `small-projects/mini-llm/` — a small GPT-style causal language model built from scratch with PyTorch. See `small-projects/mini-llm/AGENTS.md`.
  - `ai-token-tracker/` — a local desktop GUI that tracks AI token usage across providers and coding agents from local agent stores. See `ai-token-tracker/AGENTS.md`.
  - `tiktok-slop-factory/` — a procedural generator that renders vertical TikTok-style videos from fictional scripts: a Gemini or keyless local text backend plus locally generated FFmpeg visuals, plus `clipcheck.py`, a read-only linter that checks any finished vertical clip and its post text against a campaign brief. Its suite is pytest, includes real FFmpeg renders, and is excluded from measurement in `verification.json` — read `tiktok-slop-factory/AGENTS.md` before invoking it.
  - `small-projects/privacy_audit_tool/` — a read-only, local-first privacy footprint audit for Windows that scans locally obtained mail archives and browser data and writes evidence reports. Its suite is unittest and it is not measured in `verification.json`; see `small-projects/privacy_audit_tool/AGENTS.md`.
  - `qr-generator/` — an Expo/React Native Android QR code app (not Python): on-device generation, PNG/SVG export, and an optional Pro tier through Google Play. Its suite is Jest and it is not measured in `verification.json`; see `qr-generator/AGENTS.md`.
  - `history-yt/` — a topic-to-private-upload YouTube history pipeline. Its instructions are one level down, at `history-yt/histyt/AGENTS.md`, because that is where the package lives; `history-yt/AGENTS.md` is a discovery shim for agents launched at the product root.
  - `youtube-niche-scan/` — a read-only YouTube Data API niche-research tool. See `youtube-niche-scan/README.md`.
  - `small-projects/r-agi/` — a local offline assistant with cited document Q&A: rule-based Python core, loopback bridge, React web and PySide6 desktop clients. Its suite is pytest; see `small-projects/r-agi/README.md`.
  - `small-model-fleet/` — worker-model fleet research and training pipeline. Its tests are script-style harnesses run via `tools/run_local_tests.py` (not pytest); see `small-model-fleet/README.md`.
  - `small-projects/agent-bridge/` — a loopback-only bridge for messages, tasks, project context, and approvals between local agents, a browser companion, and an MCP client. Its suite is unittest and it is not measured in `verification.json`; see `small-projects/agent-bridge/AGENTS.md`.
  - `small-projects/verytinyllm/` — a character-level GPT learning demo, not a maintained product; see `small-projects/verytinyllm/README.md`.
  - `small-projects/tinyllm.py` — the earlier single-file form of the same character-level GPT demo.
- `rojo/ride-a-noob/` is not part of this monorepo's history: it is a separate nested Git repository, gitignored here, with its own instructions at `rojo/ride-a-noob/AGENTS.md`. Read `.agents/memory/ride-a-noob.md` before working in it.

## Canonical locations

- Repository instructions: `.agents/AGENTS.md` (this file — universal contract)
- AgentOps product instructions: `agentops/AGENTS.md`
- universal-game-agent product instructions: `universal-game-agent/AGENTS.md`
- Pi-specific instructions: `.agents/pi_AGENTS.md`
- Oh My Pi instructions: `.agents/memory/oh-my-pi/ohmypiagents.md`
- Team and collaboration policy: `.agents/team.md`
- Canonical memory: `.agents/memory/`
- Canonical memory entry points, in read order: `.agents/memory/global.md` → `.agents/memory/workspace.md` → `.agents/memory/project.md` → the product file (`history-yt.md`, `ride-a-noob.md`, or `side-workspaces.md`). `global.md` owns user preferences, environment, and global constraints; `workspace.md` owns the path/inventory map; `project.md` owns monorepo state.
- Instructions versus memory: instruction files — this one and the product files — say **how to work**. Memory files say **what is true**. Never put a mutable fact in an instruction file, and never put a rule in a memory file.
- Live bug ledger: `.agents/memory/opencode/bugfinding/master-bug-synthesis.md` §0
- Live task queue: `.agents/pending_tasks.md`
- Active task file: `tasks/task.md` — the active-task slot: the single current task, or a pointer to the queue. Completed task records are preserved verbatim under `.agents/memory/archive/` and are never re-executed.
- Agent-scoped memory: `.agents/memory/opencode/`, `.agents/memory/oh-my-pi/`, `.agents/memory/cline/` — runbooks and session records only; each has a `README.md` describing its scope
- Plans and outputs: `.agents/plans/` and `.agents/outputs/`
- Agent skills: `.agents/skills/`
- Root `AGENTS.md` and `pi_AGENTS.md` are compatibility shims and must not be treated as independent sources of truth.

Read the local `AGENTS.md` for whichever product the task touches, in addition to this file.

## Startup checklist

Before substantial work:

1. Read `.agents/AGENTS.md`, `.agents/pi_AGENTS.md` when applicable, `.agents/team.md`, `tasks/after-task.md`, and `.agents/pending_tasks.md` — the live task queue. `tasks/task.md` is the active-task slot: a file there containing a completed record is history (archived under `.agents/memory/archive/`), not work to do.
2. Read canonical memory in order: `global.md`, `workspace.md`, `project.md`, then the product file — `history-yt.md`, `ride-a-noob.md`, `side-workspaces.md`, or `architecture.md` plus `roadmap.md` for AgentOps. `decisions.md` and `lessons.md` are append-only history: read them for context, never as current state.
3. Inspect current source, tests, `git status`, and the current diff. Current source, tests, and explicit user instructions outrank memory.
4. Back up the dirty tree before substantial work, including relevant untracked files.
5. Identify which product the task touches, read that product's `AGENTS.md`, and use its test command. There is no single repository-wide test command; the products differ.
6. If using Intercom, resolve the exact live session name before messaging. A failed delivery is a disconnect signal.

## Commands

There is no single repository-wide test command. Each product has its own, and each runs
from its own directory rather than from the repository root. Read the local
`AGENTS.md` before running anything.

| Product | Test command |
|---|---|
| `agentops/` | `cd agentops` then `python -m unittest discover -s tests` |
| `universal-game-agent/` | `cd universal-game-agent` then `python -m unittest discover -s tests` |
| `small-projects/mini-llm/` | `cd small-projects/mini-llm` then `python -m unittest discover -s tests` |
| `ai-token-tracker/` | `cd ai-token-tracker` then `python -m unittest discover -s tests` |
| `small-projects/r-agi/` | `cd small-projects/r-agi` then `python -m pytest tests -q` |
| `small-model-fleet/` | `cd small-model-fleet` then `python tools/run_local_tests.py` (script-style harnesses, not pytest) |
| `small-projects/agent-bridge/` | `cd small-projects/agent-bridge` then `python -m unittest discover -s tests` |
| `tiktok-slop-factory/` | `cd tiktok-slop-factory` then `python -m pytest tests -q` (pytest, not unittest; real FFmpeg renders; `--backend local` needs no key but is not an offline mode — see `tiktok-slop-factory/AGENTS.md` before running) |
| `small-projects/privacy_audit_tool/` | `cd small-projects/privacy_audit_tool` then `python -m unittest discover -s tests` |
| `qr-generator/` | `cd qr-generator` then `npm test` (Jest, not Python; run `npm run typecheck` and `npm run lint` too — see `qr-generator/AGENTS.md`) |
| `history-yt/` | `cd history-yt` then `python -m pytest tests -q` (fake providers only; see `history-yt/histyt/AGENTS.md`) |

Treat any new failure or skip as attributable to the current work until proven otherwise.
An empty, interrupted, all-skipped, or unknown run is never a pass. CI runs one lint,
repo-wide `ruff check .` (root `pyproject.toml`, workflow `.github/workflows/ruff.yml`,
pinned ruff 0.17.2).

A formatter **is** configured — `[tool.ruff.format]` in the root `pyproject.toml`,
line-length 100, double quotes. It covers `agentops/`, `ai-token-tracker/`,
`small-projects/mini-llm/`, `tools/` and the root `.py` files, and deliberately excludes
`universal-game-agent/`, `qr-generator/`, `tiktok-slop-factory/` and
`small-projects/privacy_audit_tool/` via its `exclude` list. CI enforces it with
`ruff format --check .` in `.github/workflows/ruff.yml`; run `ruff format` only on files
you changed, in their own formatting-only commit, and never reformat an excluded product. There is no configured type-check or coverage command — do not
invent one.

CLI entry points are also per-product and are documented in the local files.

### Verification evidence: the only place a test count lives

The current, measured result for each measured product is recorded in
`.agents/evidence/verification.json` — product, command, test count, skipped
count, failures and errors, pass or fail, the UTC time of the run, the commit
that was measured, the interpreter and platform, and whether the working tree
was clean at the time. Each product's record carries **its own** commit, so
re-measuring one product cannot re-date the others. Nothing else in this
repository may quote a test count as current: an instruction file that carries
its own number is a claim that will outlive the evidence behind it, and this
repository already had several such claims disagreeing with each other and with
reality.

- Regenerate from an actual run: `python tools/evidence/generate.py` (add a
  product name to measure one).
- Verify what is recorded is still true: `python tools/evidence/check.py`. It
  fails when the evidence is malformed, when a file under a measured product
  changed after the recorded commit, when the run was made in a dirty tree, or
  when an instruction file restates a count.
- The checker is itself tested, including a corruption test that breaks a
  recorded value and asserts the checker notices:
  `python -m unittest discover -s tools/evidence -t tools/evidence`.

A green suite is a measurement, not a fact. Before citing a number, run the
suite or read the evidence file; never copy a number out of a memory file, a
commit message, or another session's report.

## Non-negotiable conventions

- Do not make uncoordinated edits to files another agent session owns — coordinate first. Reviewers work read-only in `D:\tmp\agentops-review-*` snapshots and never edit the repository directly.
- Allowed review collaborators are OpenCode, free-claude-code (`fcc-claude`), Copilot, Antigravity, and Oh-My-Pi. Do not task Codex or Claude as review collaborators.
- Antigravity may be tasked as a reviewer only while its quota has remaining capacity. If its quota is fully used up, do not task it: pick another allowed reviewer, or proceed without a review and say so in the report.
- Do not persist raw prompts, secrets, credentials, tokens, private keys, or sensitive environment values in any product, log, artifact, or memory file. Reuse existing redaction and prompt-hash mechanisms.
- Write every agent temp file — dirty-tree backups, review snapshots, tarballs, commit-message files, scratch logs — under `D:\tmp\`, never in the C: user-profile temp. This is a 2026-10-21 user rule. Historical `/tmp/...` paths in memory files record where past backups happened to live, not where new ones go.
- Write a regression test before fixing a bug, and follow the pattern the product's local `AGENTS.md` names.
- Keep deterministic classification, parsing, and verification logic in leaf modules without SQLite, subprocess, or GUI I/O.
- On Windows, use the shared no-console-window helpers for subprocesses and avoid raw Unicode writes that can fail in legacy console encodings. (agentops)
- Normalize paths to `as_posix()` when crossing a UI or persistence boundary. (agentops)
- Agent-reported success is never verification evidence. A task is verified by a passed verification command or a passed verification report.
- Do not reinstall or reconfigure Agent Intercom and do not change its scope.
- Leave externally rewritten files such as `tasks/task-ignorethis.md` alone. Do not stage unrelated changes.
- Product-specific rules — migration and test-file conventions, GUI threading, packaging, and anything tagged `(agentops)` — are stated in each product's local `AGENTS.md` and apply only to that product.

## Product architecture and packaging

Architecture maps, data flow, and packaging rules are product-specific and are documented
in each product's local `AGENTS.md`:

- `agentops/AGENTS.md` — entry points, orchestration, agent selection, execution,
  verification, failure handling, persistence, Git integration, observability, the leaf-module
  rule, the task-to-merge data flow, and the Windows PyInstaller packaging and
  archive-inspection procedure.
- `universal-game-agent/AGENTS.md` — the deliberate layer dependency direction, the
  Gymnasium toy path versus the Windows-only external path, configuration and checkpoint
  handling, and the CLI entry points.
- `ai-token-tracker/AGENTS.md` — the collector registry, the no-estimation policy, SQLite storage with idempotent sync, and the PySide6 GUI entry point.

Read the relevant local file before changing code in a product. Do not add product
architecture back into this file.

<!-- antislop:start -->
## antislop

For UI, copy, people, mobile layout, or code comments work, load the antislop skill for the
task. These skills live in `.agents/skills/` and are tracked in git:

- Core filter, always on: `antislop`
- UI / visual: `antislop-ui`
- Copy & text: `antislop-copywriting`
- People: `antislop-human`
- Mobile / responsive: `antislop-layoutmobile`
- Code comments: `antislop-code`

Before starting, ask the user when antislop applies: during the work, or after it is done.
<!-- antislop:end -->

## Memory and completion

After substantial work, update the relevant `.agents/memory/` files with concise, verifiable facts. Preserve append-only history in `decisions.md` and `lessons.md`. Update plans, outputs, and task records only when the task procedure calls for it. Do not duplicate transcripts or store secrets.

## Memory hierarchy

- The live bug ledger is `.agents/memory/opencode/bugfinding/master-bug-synthesis.md` §0.
  Read a root's status there before acting on any bug; §9 of that file is SUPERSEDED.
  Current state (2026-10-25): **zero ACTIVE and zero PARTIALLY FIXED roots** across all
  38 canonical roots — 23
  FIXED (including ROOT-034, closed with the DBG-12 cancellation-test fix `2a57b0d`),
  2 CONTRACT GAP / ACCEPTED DEBT (ROOT-011,
  ROOT-026), 1 HELD (ROOT-033), 12 DISPROVEN. This file deliberately does not restate
  per-root statuses; the ledger is the only place that list lives. Do not treat ROOT-015
  through ROOT-025 or ROOT-028 as bugs — they are DISPROVEN and must not be revived.
- The live task queue is `.agents/pending_tasks.md`. It holds only unfinished work.
- Historical audit reports remain evidence, not current instructions. Never revise them in
  place and never treat one as a work queue.
- Agent-scoped memory never overrides canonical memory. When `.agents/memory/cline/`,
  `.agents/memory/oh-my-pi/`, or `.agents/memory/opencode/` disagrees with a canonical
  `.agents/memory/*.md` file, the canonical file wins and the agent-scoped file needs
  correcting.

## Precedence, nested scope, and history

When two sources disagree, the higher entry wins and the lower one is corrected — not
silently deleted:

1. Platform, host, and safety requirements.
2. The user's explicit instruction for the current task.
3. Live source code, tests, and `git status`.
4. The product's local `AGENTS.md`, for that product's own facts.
5. This file, for process, roles, and commands.
6. `.agents/memory/global.md` → `workspace.md` → `project.md` → product memory.
7. Agent-scoped memory under `.agents/memory/<agent>/`.
8. `.agents/memory/archive/`, `decisions.md`, `lessons.md`, `audit.md`, and dated evidence
   files — history only.

**Which instructions apply to the current directory.** Load order is per agent and is not
universal. Codex concatenates `AGENTS.md` from the repository root down to the working
directory, and the deeper file wins on conflict. Claude Code loads the launch directory and
every directory above it, then a subdirectory file only once it touches a file there.
OpenCode combines the global file with the walk from the working directory up to the project
root, and finds nested files on read. Copilot uses the nearest file.

**A file inside `.agents/` is auto-loaded by nobody** — several agents explicitly ignore that
directory. Anything that must load without being asked has to sit in a directory an agent
starts in. That is why `AGENTS.md` exists at the repository root and at each product root,
and why `history-yt/AGENTS.md` exists as a shim.

**Historical versus current.** A file with a date in its name, a "Last verified" line older
than the current work, a commit hash, or a place under `archive/` is history. Never read a
count, a version, or a status out of one and present it as current.
