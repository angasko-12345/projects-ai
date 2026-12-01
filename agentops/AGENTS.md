# AgentOps product instructions

Local instructions for the `agentops/` package. The repository-wide contract lives in
`.agents/AGENTS.md` and outranks this file on process, roles, and collaboration. Where
this file and `.agents/AGENTS.md` disagree on AgentOps product facts, this file is correct.

## Identity

- A local-first orchestrator for installed coding-agent CLIs. It plans, implements,
  verifies, reviews, persists, and merges work in isolated Git worktrees.
- Runtime target: Python 3.11 or newer. Runtime dependencies are standard-library only;
  PyYAML and PyInstaller are optional extras (`.[yaml]`, `.[windows]`).
- The repository root is a container. This package is one of six Python products here; see
  `universal-game-agent/AGENTS.md`, `small-projects/mini-llm/AGENTS.md`, `ai-token-tracker/AGENTS.md`,
  `tiktok-slop-factory/AGENTS.md`, and `small-projects/privacy_audit_tool/AGENTS.md`
  for the others, plus the Node app in `qr-generator/AGENTS.md`. No product is a subproject of
  another, and a change in one is not a change in another.

## Tests

Run from `agentops/`, never from the repository root:

```bat
cd agentops
python -m unittest discover -s tests
```

- Every module under `tests/` is a `unittest.TestCase` module. `pytest` may be used for
  convenience but is not the source of truth and is not configured in the repository.
- GUI widget tests run on the Qt offscreen platform (`tests/qt_display.py`), so headless
  Linux CI and a developer machine behave identically; those classes are marked
  `@requires_qt` and are skipped only when the optional PySide6 dependency is
  absent. Production GUI code never pretends a display exists. Controller-level
  GUI logic lives in non-Qt test classes and runs everywhere.
- The current measured result for this product lives in
  `.agents/evidence/verification.json` (`product: "agentops"`), not in this file.
  Regenerate it with `python tools/evidence/generate.py agentops` from the
  repository root and check it with `python tools/evidence/check.py`. Treat any new
  failure or skip as attributable to the current work until proven otherwise. Do not
  rely on remembered counts; run the suite.
- **Bug state: no ACTIVE canonical roots.** The authoritative per-root status list is
  `.agents/memory/opencode/bugfinding/master-bug-synthesis.md` §0 — read a root's status
  there before acting on any bug, and take unfinished work from `.agents/pending_tasks.md`.
  For AgentOps specifically: every previously-open root is now FIXED, including the
  full ROOT-034 fixture-quality cluster (DBG-12 closed 2026-10-25 as `2a57b0d`);
  and ROOT-033 (Windows termination classification)
  remains HELD pending an explicit platform decision — do not implement the high-bit
  heuristic. ROOT-015..025 and ROOT-028 are DISPROVEN — do not revive them.
- There is no configured type-check or coverage command, and the repository's one CI lint is
  repo-wide `ruff check .` (root `pyproject.toml`, CI workflow `.github/workflows/ruff.yml`);
  do not invent an additional one as part of normal validation. A formatter **is** configured
  at the root — `[tool.ruff.format]`, line-length 100 — and `agentops/` is in its formatted
  set. Run `ruff format` only on files you changed, in a formatting-only commit, and never
  on a product the `exclude` list skips.
- Tests use in-memory SQLite and `tempfile`; they do not write into `.agentops/`.

## CLI

```bat
python -m agentops <command>
```

Console scripts: `agentops` -> `agentops.cli:main`, `agentops-gui` -> `agentops.gui:main`.

## Persistence

- `agentops/state.py` is the sole SQLite owner. Current additive schema is v9; v9 added
  the `agent_cooldowns` table (opt-in usage-limit cooldowns), v8 the hot-path indexes on
  `tasks` and `workflows`, and v7 the `structured_evidence` column on failures (all in the
  additive migration chain of `agentops/state.py`). Do not create a second state owner.
- `StateStore` owns SQLite with WAL, a busy timeout, and its existing locking model.
- The migration set covers workflows, tasks, agent runs, verification runs/checks/reports,
  failures, events, artifacts, worktree provenance, and the hot-path indexes.
- Migrations are additive only: `CREATE TABLE IF NOT EXISTS`, explicit column names on
  every migrated-table insert, and `INSERT OR IGNORE` for migration versions. Never
  rewrite an existing table and never rely on positional inserts.
- After touching migrations, update the hardcoded `[1..9]` migration-version assertions in
  `tests/test_events.py`, `tests/test_failure_kernel.py`, and `tests/test_state_indexes.py`
  (`range(1, 10)` and the upgrade loop bound). Adding a migration means updating all of them.
- `.agentops/` under this product's repository root is where runtime state and logs live.
  It is generated state, not a repository deliverable.
- Artifact and event payloads stay redacted, schema-tolerant, and free of secrets.
  Reuse the existing redaction and prompt-hash mechanisms; never persist raw prompts,
  credentials, tokens, or private keys.

## Architecture map

- Entry points: `agentops/cli.py`, the `agentops.gui` package (console script
  `agentops-gui` -> `agentops.gui:main`, `main()` in `gui/__init__.py`), and threaded
  `agentops/gui_controller/` (package: `serializers.py`, per-concern controller mixins,
  `controller.py` composing `AgentOpsController`; patch collaborators at
  `agentops.gui_controller.NAME`, which the mixins resolve at call time). `agentops_gui.py` is the package-aware PyInstaller
  launcher; freezing the `agentops.gui` package modules directly breaks relative imports.
- Onboarding: `agentops/init_config.py` (`agentops init`: evidence-only stack detection,
  writes `<repo>/.agentops/config.yaml`, never overwrites without `--force`) and
  `agentops/doctor.py` (`agentops doctor`: read-only readiness report through injectable
  `which`/`run`/`platform` seams, `--json` schema `agentops.doctor/v1`). Config precedence
  (`config.resolve_config_source`): `--config` > repo config > user config > bundled. The
  bundled `agents.yaml` is repository-neutral; the personal fleet lives in
  `examples/hacir-fleet.yaml`.
- Orchestration: `agentops/workflow.py` runs the standard plan -> implementation ->
  verification -> review flow and custom dependency-checked DAGs.
- Agent selection: `agentops/registry.py` (PATH discovery, role preference),
  `agentops/agent_adapter.py` (per-agent command and capability behavior), and
  `agentops/routing.py` (deterministic, explainable routing with fallback).
  Opt-in routing gates: `agentops/headroom.py` (leaf; evaluates ai-token-tracker's
  `headroom --json` v1 document into reject/deprioritize verdicts, fail-open on a
  missing/stale/unknown-schema document) with its I/O in `agentops/headroom_source.py`,
  and usage-limit cooldowns (`usage_limits` config, `FailureCategory.USAGE_LIMIT`,
  `agent_cooldowns` table). Both reach `AgentRouter.route` as `gate_verdicts`.
- Execution: `agentops/runner.py` delegates process lifecycle to the shared
  `agentops/runtime.py` layer.
- Verification: `agentops/verification_kernel.py` executes configured profiles with
  sequential or safe-parallel checks, fail-fast or continue-on-failure, timeouts, and
  cancellation. `agentops/verification.py` preserves the legacy allowlisted command path
  and is still imported by the CLI and GUI.
- Failure handling: `agentops/failure.py` provides deterministic classification, bounded
  repair, and recovery decisions.
- Success model: `agentops/execution_model.py` is authoritative. Process success, agent
  success, verification, review, merge, and workflow readiness are separate gates.
  READY is a conjunction over a *single* valid verification task: one task must be
  terminal PASSED, `verified=True`, and carry evidence. Evidence found only on a
  different verification task does not satisfy it.
- `gui_controller.retry_merge()` is an explicit manual recovery path for an
  already-reviewed worktree, not a readiness gate. It enforces clean worktree,
  managed `agentops/*` branch, and provenance-validated merge. The normal flow
  gates merges on `result.ready`.
- Git integration: `agentops/git.py` and `agentops/finalize.py` manage isolated
  worktrees, commit/merge behavior, provenance, and conflict preservation. Dirty bases,
  changed base commits, and conflicts are refused or preserved, never silently merged.
- Observability: `agentops/events.py` and `agentops/artifacts.py` provide versioned
  timeline and artifact records.
- `tasks.py`, `execution_model.py`, `verification_model.py`, `failure.py`,
  `agent_result.py`, and `events.py` are leaves. They hold pure validation and
  deterministic rules and must not perform SQLite, subprocess, or GUI I/O.

## Data flow

Task or workflow -> isolated `agentops/<slug>-<rand>` worktree -> plan -> implement ->
verify -> review -> `finalize.py` commit/merge. A conflict creates a persistent debugging
task and preserves the worktree. Verification evidence, not agent-reported success, marks
a task verified. Empty, interrupted, unknown, or all-skipped work is never success.

## Conventions

- Every bug fix gets a regression test first, following
  `tests/test_review_regressions.py`.
- Only commands allowlisted in `agents/agents.yaml` may run as agent or verification
  commands. The bundled file is JSON-valid YAML so it works without PyYAML.
- Use explicit argument arrays when spawning configured commands; never pass untrusted
  text through a shell. Prompts are substituted into the `{prompt}` argument of an
  allowlisted command, and the runner reduces the process environment it hands to the
  child.
- Do not use an LLM for basic classification, parsing, verification, or success decisions.
- Preserve constructor injection and the existing seams for state, registry, runner,
  verifier, and workflow dependencies. Tests rely on fake runners, mocked registries, and
  in-memory SQLite; do not introduce global services.
- Keep GUI updates on the Qt GUI thread. Controllers read synchronously, so widgets submit
  them through `gui/bridge.py`, which runs the work on a worker pool and delivers results
  as Qt signals; long-running operations belong on controller or background threads.
- Keep presentation boundaries explicit: `StateStore` returns DTOs and plain data to the
  controller and CLI. GUI-facing serialization belongs in `gui_controller/serializers.py`, not in Qt
  widgets or raw SQLite row handling.
- Normalize paths to `as_posix()` when crossing a UI or persistence boundary.
- Preserve legacy behavior and compatibility unless the request changes it. Several
  dataclasses intentionally maintain positional constructor behavior.
- Do not reinstall or reconfigure Agent Intercom and do not change its scope.

## Windows and packaging

- On Windows, subprocesses launched by the GUI or the frozen executable must use the shared
  no-console-window helper: `spawn_options()` in `agentops/runtime.py`, which applies
  `CREATE_NO_WINDOW` there. `runner.py` and `verification_kernel.py` reach it through
  `ProcessRuntime`; `agent_run.py` and `registry.py` carry their own spawn
  policy. `agentops/runner.py` contains no such helper — it delegates to `ProcessRuntime`.
  Do not add ad-hoc process flags.
- Avoid raw Unicode writes that can fail in legacy console encodings.
- Packaged executable: `agentops/dist/AgentOps.exe`. It is gitignored; ship it as a
  release asset and never commit it.
- Build from `agentops/` after installing the Windows extras:
  `python scripts/build_windows_exe.py`, driven by `AgentOps.spec`.
- Rebuild and archive-inspect only when packaging-affecting code changes. A successful
  PyInstaller build is not proof of a working bundle: verify the archive contains
  `agentops.*`, PySide6, SQLite, and `agents/agents.yaml`, then smoke-test startup and
  shutdown and confirm process exit.
- Stop lingering `AgentOps.exe` processes before rebuilding. A locked executable causes
  rebuild failures.

## Known defects

Recorded so they are not rediscovered as if new. Fix them deliberately, not incidentally.

- `agentops.egg-info/` is regenerable build residue that goes stale; it is not in the
  working tree. It is correctly gitignored via `agentops/.gitignore:7` (`*.egg-info/`) and
  reappears on build. Do not read version or entry-point data from it.
- `tests/test_storage_dtos_worktree_refs.py` is named for a `storage_dtos.py` module that
  no longer exists; the DTO serializers it imports (`serialize_task`, `serialize_workflow`,
  `serialize_worktree_ref`) live in `gui_controller/serializers.py`, and `WorktreeRef` lives in
  `git.py`. The name is a fossil.
