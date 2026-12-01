# Copilot instructions for `projects-ai`

> Scope: the repository-wide rules and commands below apply to every product. The
> **Architecture** and **Repository-specific conventions** sections describe `agentops/`
> only; for any other product, read that product's `AGENTS.md` first.

## Repository focus

This repository contains several independent products, plus the process material agents use
to work on them. `.agents/memory/project.md#product-index` is the authoritative inventory;
the list below is a summary and deliberately does not carry a count.

- `agentops/` — a local-first orchestrator for installed coding-agent CLIs.
- `universal-game-agent/` — a reinforcement-learning agent that plays Pong, including a
  Windows-only path that plays a real external game window through screen capture and
  real keyboard input.
- `small-projects/mini-llm/` — a small GPT-style causal language model built from
  scratch with PyTorch (BPE tokenizer, hand-written Transformer, CPU/cloud-GPU
  training loop).
- `ai-token-tracker/` — a local desktop GUI that tracks AI token usage across providers
  and coding agents from local agent stores.
- `tiktok-slop-factory/` — a procedural generator that renders vertical TikTok-style
  videos from fictional scripts, plus `clipcheck.py`, a read-only clip/brief linter.
- `small-projects/privacy_audit_tool/` — a read-only, local-first Windows privacy
  footprint audit; it writes evidence reports and deletes nothing.
- `qr-generator/` — an Expo/React Native Android QR application (Node, not Python).
- `history-yt/` — a topic-to-private-upload YouTube history pipeline. Its instructions
  are one level down at `history-yt/histyt/AGENTS.md`; `history-yt/AGENTS.md` is the
  discovery shim.
- `rojo/ride-a-noob/` — a Roblox simulator in a separate nested Git repository with its
  own history and commit rules; it has no instruction file, so read
  `.agents/memory/ride-a-noob.md`.

No product depends on another. **The Architecture and Repository-specific conventions
sections below cover `agentops/` only.** For any other product, read that product's
`AGENTS.md` first — they are not interchangeable.

Canonical agent instructions are `.agents/AGENTS.md` (universal contract) with per-product
files beside each product. Agent memory is `.agents/memory/` and is separate from
instructions: read `global.md`, then `workspace.md`, then `project.md`, then the product
file (`history-yt.md`, `ride-a-noob.md`, `side-workspaces.md`, or `architecture.md` plus
`roadmap.md` for AgentOps). `decisions.md`, `lessons.md`, and `archive/` are history, not
current state. Current source, tests, and explicit user instructions take precedence over
memory.

## Build, test, and verification commands

There is no single repository-wide test command; the products differ. Run commands from the
product's own directory, never from the repository root; read each product's `AGENTS.md`
for anything the table does not cover.

| Product | Test command | Runtime |
|---|---|---|
| `agentops/` | `cd agentops` then `python -m unittest discover -s tests` | Python 3.11+, no required third-party runtime dependencies |
| `universal-game-agent/` | `cd universal-game-agent` then `python -m unittest discover -s tests` | requires `torch`, `gymnasium`, `numpy`, `pyyaml`, `mss` |
| `small-projects/mini-llm/` | `cd small-projects/mini-llm` then `python -m unittest discover -s tests` | CPU only; requires `torch`, `tokenizers`, `numpy` |
| `ai-token-tracker/` | `cd ai-token-tracker` then `python -m unittest discover -s tests` | Python 3.10+; GUI requires PySide6 |
| `tiktok-slop-factory/` | `cd tiktok-slop-factory` then `python -m pytest tests -q` | pytest, not unittest; real FFmpeg renders; excluded from `verification.json` |
| `small-projects/privacy_audit_tool/` | `cd small-projects/privacy_audit_tool` then `python -m unittest discover -s tests` | stdlib only; not measured in `verification.json` |
| `qr-generator/` | `cd qr-generator` then `npm test` (plus `npm run typecheck`, `npm run lint`) | Node/Expo, not Python; not measured in `verification.json` |
| `history-yt/` | `cd history-yt` then `python -m pytest tests -q`, and `python -m ruff check --config ../pyproject.toml histyt tests` | fake providers only; never real LLM/TTS/YouTube calls in tests |

The sections below apply to `agentops/`. Commands there run in `agentops/`:

```powershell
Set-Location agentops

# Run the complete test suite
python -m unittest discover -s tests

# Run one test module
python -m unittest tests.test_workflow

# Run one test class or method
python -m unittest tests.test_workflow.WorkflowTests
python -m unittest tests.test_workflow.WorkflowTests.test_standard_workflow_runs_to_ready
```

The configured verification command is the same unittest discovery command.

CI runs one lint, repo-wide `ruff check .` (root `pyproject.toml`, workflow
`.github/workflows/ruff.yml`, pinned ruff 0.17.2). A formatter **is** configured in
`[tool.ruff.format]` (line-length 100, double quotes) and applies to `agentops/`,
`ai-token-tracker/`, `small-projects/mini-llm/`, `tools/` and the root `.py` files; its
`exclude` list skips `universal-game-agent/`, `qr-generator/`, `tiktok-slop-factory/` and
`small-projects/privacy_audit_tool/`. It is not CI-enforced — run it only on files you
changed, in a formatting-only commit, and never on an excluded product. There is no
configured type checker or coverage command; do not invent one.

For the Windows desktop executable, install the optional packaging dependency
and run the existing build script from `agentops/`:

```powershell
python -m pip install ".[windows]"
python scripts/build_windows_exe.py
```

This produces `agentops/dist/AgentOps.exe` from `AgentOps.spec`. Packaging
changes require checking that the frozen application contains the `agentops`
modules, PySide6/SQLite support, and `agents/agents.yaml`, followed by a startup
smoke test.

## Architecture

- `agentops/cli.py` and `agentops/gui.py` are entry points. The CLI invokes
  services directly; the **PySide6** desktop client uses
  the `gui_controller` package as its threaded facade and keeps long-running work off
  the Qt event loop. AgentOps is Qt, not Tkinter — do not add Tk APIs.
- `workflow.py` is the orchestration layer. The standard workflow is
  plan → implementation → verification → review, while custom workflows are
  dependency-checked DAGs. Tasks are persisted in SQLite through `state.py`.
- Agent execution is separated into `registry.py` (PATH discovery and role
  selection), `agent_adapter.py` (agent-specific command/capability behavior),
  and `runner.py` (async subprocess lifecycle, cancellation, timeouts,
  environment filtering, logs, and `AgentRun` persistence).
- Verification is evidence-driven. `verification_model.py` contains the
  no-I/O domain types; `verification_kernel.py` executes configured profiles
  with sequential or safe parallel checks, fail-fast or continue-on-failure
  behavior, timeouts, and cancellation. `verification.py` preserves the
  legacy allowlisted command path.
- `failure.py` classifies failures deterministically and supplies bounded
  retry/repair/recovery decisions. `execution_model.py` is the authoritative
  success/transition model: process success, agent success, verification,
  review, merge, and workflow readiness are separate gates.
- Agent changes run in isolated `agentops/<slug>-<random>` Git worktrees.
  `finalize.py` centralizes commit/merge behavior. Dirty bases, changed base
  commits, and merge conflicts are refused or preserved rather than silently
  merged; conflicts create a persistent debugging task.
- `state.py` owns SQLite persistence and additive schema migrations for
  workflows, tasks, agent runs, verification runs/checks/reports, failures,
  events, artifacts, and worktree provenance. Logs and runtime state live
  under the target repository's `.agentops/` directory.

## Repository-specific conventions

- Keep domain/model and kernel modules as leaves: pure data validation and
  deterministic rules belong in modules such as `tasks.py`,
  `verification_model.py`, `execution_model.py`, `failure.py`, and
  `agent_result.py`; they should not perform SQLite, subprocess, or GUI I/O.
- Use constructor injection for state, registry, runner, verifier, and workflow
  dependencies. Existing tests rely heavily on fake runners, mocked registries,
  in-memory SQLite, and `unittest`; preserve those seams instead of introducing
  global services.
- Spawn configured commands with explicit argument arrays, never a shell.
  Agent configuration is allowlisted in `agents/agents.yaml`; prompts are
  substituted into `{prompt}` arguments, process environments are reduced by
  the runner, and sensitive prompt/environment data must not be persisted.
- Treat verification output as the source of truth. An agent reporting success
  does not verify a task; a verification task needs a passed report and
  evidence. Do not turn interrupted, unknown, empty, or all-skipped work into
  success.
- Preserve compatibility when changing persistence or public constructors:
  SQLite migrations are additive, legacy records remain readable, and existing
  positional constructor behavior is intentionally maintained in several
  dataclasses.
- Keep presentation boundaries explicit. `StateStore` returns DTOs/plain data
  to the controller and CLI; GUI-facing serialization belongs in
  `gui_controller/serializers.py`, not in Qt widgets or raw SQLite row handling.
- On Windows, subprocesses launched by the GUI or frozen executable must use
  the existing no-console-window behavior. Follow the shared spawn helper in
  `runtime.py:102-112` (`spawn_options()`, `CREATE_NO_WINDOW` at `:106-110`),
  which `runner.py` and `verification_kernel.py` consume, rather than adding
  ad-hoc process flags. `agentops/runner.py` has no such helper of its own; it
  delegates to `ProcessRuntime` (`runner.py:24,88,199`).
- The bundled `agents/agents.yaml` is JSON-valid YAML so it works without
  PyYAML. Conventional YAML support is optional via `.[yaml]`; keep the
  strict validation and role/capability selection behavior in `config.py`.
- When changing packaging entry points, preserve `agentops_gui.py` as the
  package-aware PyInstaller launcher. Freezing `agentops/gui.py` directly
  breaks relative imports.
