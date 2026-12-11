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

Follow the startup checklist in `.agents/AGENTS.md`. Before substantial AgentOps work, also read `.agents/team.md`, `tasks/after-task.md`, and the relevant `.agents/memory/` files.

## 3. Implementation rules

Universal implementation rules (leaf modules, constructor injection, explicit argv, allowlisted commands, secrets, and additive migrations) are in `.agents/AGENTS.md`. AgentOps-specific rules follow.
- After touching migrations, update the hardcoded `[1..9]` migration-version assertions in both `tests/test_events.py:311` and `tests/test_failure_kernel.py:854`.
- Add a regression test before fixing a bug, following `tests/test_review_regressions.py`.
- Preserve legacy behavior and compatibility unless the request explicitly changes it. Keep public constructors and persisted fields backward-compatible where practical.
- Keep GUI updates on the Qt GUI thread (see `agentops/AGENTS.md`). Do not use Tk APIs; AgentOps is PySide6.
- On Windows, use the shared no-console-window helpers for subprocesses and avoid raw Unicode writes that can fail in legacy console encodings.
- Normalize paths to `as_posix()` when crossing a UI or persistence boundary.
- Do not reinstall or reconfigure Agent Intercom, and do not change its scope.
- The repository's only lint is repo-wide `ruff check .` (root `pyproject.toml`, CI workflow `.github/workflows/ruff.yml`). Do not invent additional lint, formatter, type-check, coverage, or packaging commands.

## 4. Verification

Follow the command table in `.agents/AGENTS.md`; every product runs from its own
directory. For AgentOps, run `cd agentops && python -m unittest discover -s tests`.

- Run focused tests while developing, then run the full suite after implementation changes and after addressing review findings.
- A new failure or skip is attributable to the current work until proven otherwise.
- Verification must come from the configured verification command or a passed verification report. An agent reporting success does not verify a task.
- Empty, interrupted, unknown, or all-skipped work must not be treated as success.
- If a test exposes a race, migration issue, or platform-specific behavior, add a regression test and preserve the existing test contract.
- Rebuild and archive-inspect `dist/AgentOps.exe` only when packaging-affecting code changes. Use the existing build script and smoke-test startup/shutdown; never commit the generated executable.

## 5. Review and collaboration

Follow the review-collaboration policy in `.agents/AGENTS.md`. Pi owns all resulting edits, test runs, and final disposition.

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
