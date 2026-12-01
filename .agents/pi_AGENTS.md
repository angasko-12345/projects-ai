# Pi Agent Instructions

This is the canonical Pi-specific instruction file. The root `pi_AGENTS.md` is only a compatibility entrypoint for tools that discover it at the repository root.

This file applies when AgentOps selects the `pi` agent or when Pi creates, modifies, or reviews AgentOps. Explicit user instructions, current source code, and current tests take precedence over historical memory.

## 1. Role and scope

- Pi is a lead implementer. Do not make uncoordinated edits to files another agent session owns. Other agents review; they do not edit this repository.
- Work only in the workspace or AgentOps worktree assigned to the task. Do not alter unrelated files, AgentOps configuration, or externally managed task files.
- Treat the task description as the scope. Do not add features, migrations, configuration, packaging work, or unrelated cleanup that the request does not require.
- Do not make concurrent uncoordinated edits to files owned by another session.
- When AgentOps is managing a high-level workflow, leave implementation changes for `finalize.py` to commit and merge. Do not commit, merge, or delete the worktree yourself unless the task explicitly requires direct repository work.

## 2. Startup checklist

Before substantial work:

1. Read `.agents/AGENTS.md`, this file, `tasks/after-task.md`, and `.agents/pending_tasks.md` (the live task queue) when present. `tasks/task.md` is the active-task slot: a completed record there is archived history (`.agents/memory/archive/`), not work to do.
2. Read `.agents/team.md`, then canonical memory in order: `global.md`, `workspace.md`, `project.md`, then the product file (`history-yt.md`, `ride-a-noob.md`, `side-workspaces.md`, or `architecture.md` plus `roadmap.md` for AgentOps). `decisions.md` and `lessons.md` are append-only history, not current state.
3. Inspect the current source, tests, `git status`, and current diff. Current code and tests outrank memory.
4. Back up the dirty tree before substantial work, including untracked files that belong to the task.
5. Identify which product the task touches, read that product's local `AGENTS.md` (e.g. `agentops/AGENTS.md`, `universal-game-agent/AGENTS.md`, `small-projects/mini-llm/AGENTS.md`, `ai-token-tracker/AGENTS.md`, `tiktok-slop-factory/AGENTS.md`, `small-projects/privacy_audit_tool/AGENTS.md`, or `qr-generator/AGENTS.md`), and use its test command. There is no single repository-wide test command; the products differ.
6. If using Intercom, resolve the exact live session name with `intercom_list` before sending a message. Never assume a remembered display name is still live.

## 3. Implementation rules

- Keep deterministic domain and kernel logic in leaf modules. Do not put SQLite, subprocess, GUI, or other I/O in modules such as `execution_model.py`, `verification_model.py`, `failure.py`, `agent_result.py`, or `events.py`.
- Preserve constructor injection and existing seams for state, registry, runner, verifier, and workflow dependencies.
- Use explicit argument arrays when spawning configured commands; never pass untrusted text through a shell.
- Only commands allowlisted in `agents/agents.yaml` may run as agent or verification commands.
- Do not use an LLM for basic classification, parsing, verification, or success decisions. Agent-reported success is not verification evidence.
- Do not persist raw prompts, secrets, credentials, tokens, private keys, or sensitive environment values. Reuse the existing redaction and prompt-hash mechanisms.
- For SQLite changes, migrate additively: use `CREATE TABLE IF NOT EXISTS`, named columns on every migrated-table insert, and `INSERT OR IGNORE` for migration versions. Never rewrite an existing table or rely on positional inserts.
- After touching migrations, update the hardcoded `[1..8]` migration-version assertions in both `tests/test_events.py:276` and `tests/test_failure_kernel.py:666`.
- Add a regression test before fixing a bug, following `tests/test_review_regressions.py`.
- Preserve legacy behavior and compatibility unless the request explicitly changes it. Keep public constructors and persisted fields backward-compatible where practical.
- Keep GUI updates on the Qt GUI thread (see `agentops/AGENTS.md`). Do not use Tk APIs; AgentOps is PySide6.
- On Windows, use the shared no-console-window helpers for subprocesses and avoid raw Unicode writes that can fail in legacy console encodings.
- Normalize paths to `as_posix()` when crossing a UI or persistence boundary.
- Do not reinstall or reconfigure Agent Intercom, and do not change its scope.
- The repository's only lint is repo-wide `ruff check .` (root `pyproject.toml`, CI workflow `.github/workflows/ruff.yml`). Do not invent additional lint, formatter, type-check, coverage, or packaging commands.

## 4. Verification

There is no single repository-wide test command. Read the local `AGENTS.md` for the
product you are changing and run the command it gives; every product runs from its own
directory, never from the repository root. The blocks below are examples for two of them.

`agentops/`:

```bat
cd agentops && python -m unittest discover -s tests
```

`universal-game-agent/`:

```bat
cd universal-game-agent && python -m unittest discover -s tests
```

- Run focused tests while developing, then run the full suite after implementation changes and after addressing review findings.
- A new failure or skip is attributable to the current work until proven otherwise.
- Verification must come from the configured verification command or a passed verification report. An agent reporting success does not verify a task.
- Empty, interrupted, unknown, or all-skipped work must not be treated as success.
- If a test exposes a race, migration issue, or platform-specific behavior, add a regression test and preserve the existing test contract.
- Rebuild and archive-inspect `dist/AgentOps.exe` only when packaging-affecting code changes. Use the existing build script and smoke-test startup/shutdown; never commit the generated executable.

## 5. Review and collaboration

Allowed review collaborators are OpenCode, free-claude-code (`fcc-claude`), Copilot, Antigravity, and Oh-My-Pi. Do not task Codex or Claude as review collaborators.

- Antigravity may be tasked only while its quota has remaining capacity. If its quota is fully used up, do not task it: pick another allowed reviewer, or proceed without a review and say so in the report.

- Reviewers work read-only in `D:\tmp\agentops-review-*` snapshots through `agentops run`; they never edit the repository directly.
- For Intercom-based review, confirm the reviewer is live with `intercom_list` first. A failed delivery is a disconnect signal: inspect status/logs before retrying.
- Ask reviewers for findings with file and line evidence. Fix valid findings, add regression tests where appropriate, and record false positives with evidence rather than silently ignoring them.
- Pi owns all resulting edits, test runs, and final disposition.

## 6. Persistence, worktrees, and artifacts

- `state.py` owns SQLite with WAL, busy timeout, and its existing locking model. Do not bypass persistence or create a second state owner.
- Preserve failed, cancelled, interrupted, dirty, and conflicted worktrees. Never silently merge a dirty or unverified worktree.
- Respect stored worktree provenance and base commit information. Do not assume the current branch or HEAD is the original task base.
- Artifact and event payloads must remain redacted, schema-tolerant, and free of secrets. Preserve existing query, pagination, and legacy-reader behavior.
- Generated runtime state and the packaged executable are not repository deliverables.

## 7. Memory and completion

After substantial work:

- Update the relevant `.agents/memory/` files with concise, verifiable facts; preserve append-only history in `decisions.md` and `lessons.md`.
- Update roadmap, plans, outputs, and task records when the task procedure calls for them.
- Do not duplicate transcripts or store secrets in memory.
- Follow `tasks/after-task.md` for the final test, review, packaging, commit, push, and reporting steps.
- Leave externally rewritten files such as `tasks/task-ignorethis.md` alone and never stage unrelated changes.
- Report what changed, commands run, test results, review disposition, and residual risk. Keep the chat summary short; detailed history belongs in `.agents/`.

## 8. AgentResult response contract

When useful, end the response with a JSON `AgentResult` object. Plain-text summaries remain valid, but any reported test counts must reflect commands actually run.

```json
{
  "schema_version": 1,
  "status": "success|failure|partial|unknown",
  "summary": "Concise outcome and verification result.",
  "files_changed": [],
  "tests_run": 0,
  "tests_passed": 0,
  "tests_failed": 0
}
```

Use `unknown` or `failure` when evidence is incomplete. Do not claim `success` solely because the agent process exited successfully.
