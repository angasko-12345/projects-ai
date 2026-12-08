# AgentOps free-tier overhaul — next steps after PR #139

Status: PROPOSED (written 2026-12-08, at PR #139 `feat/agentops-free-tier`)
Scope guardrail for all phases: work inside `agentops/` only (plus `.agents/`
records); keep SQLite migrations additive; verify every slice with
`python tasks.py test agentops` and `python tasks.py lint` from the repo root
using the product venv interpreter. Effort key: S ≤ half day, M 1–2 days,
L 3+ days.

## What #139 shipped (baseline for this plan)

- `WorkerAdapter` (`ready`/`cooldown`/`error`, `send_turn`/`get_status`/`cancel`)
  for local CLIs + mock-echo; `ContextPacker` handoff packs.
- `runtime.execution_mode: single_turn` (bundled default): one human-reviewed
  turn at a time via `WorkflowEngine.run_next_turn`, advanced by
  `agentops continue` / GUI Continue; autonomous mode preserved.
- GUI: sidebar Live Slot Strip, free-tier thread badges, Handoff, Diff-pane
  Apply & Merge/Discard.
- `agentops/adapters/web_bridge.py`: agent-bridge channels as workers
  (loopback HTTP, approval gate never auto-approved,
  `rate_limited`/`auth_expired`/`selector_broken` mapping). Bridge product
  itself untouched.
- Measured at the branch tip before the Phase 0 fixes below: 1446 tests OK
  (21 skipped under PySide6), acceptance 7/7, repo lint clean.

## Phase 0 — Land #139 green (days 0–1, S)

CI found one failure the local run did not: `gui-tests` red on
`test_diff_actions_merge_and_discard_through_confirms`. Root cause was a race
in the test itself: after the Merge click, the view refresh re-applies the
canned "running" payload and re-arms the live-run guard before the Discard
click (CI timing lands the refresh in between; local timing usually didn't).

- [x] Test fix: re-settle `set_running(False)`/`_live_running` immediately
      before the Discard click and raise the cleanup wait to 5s. Verified
      locally 3×.
- [ ] Push the fix (+ this plan + regenerated evidence) to
      `feat/agentops-free-tier`; watch `gui-tests`, `tests`, `evidence`,
      `windows-prompt-transport` go green. Evidence must be regenerated after
      the test change (it lives under the measured product `agentops/`).
- [ ] Merge #139 (merge commit, matching repo history), delete the branch,
      pull `main`, re-run the evidence check from a clean tree.
- Acceptance: all PR checks green; `verification.json` describes the merged
  agentops tree.

## Phase 1 — Prove the headline flow live (M)

Everything so far is proven with fake runners. The single-turn promise has
never run against a real subprocess CLI in a real worktree.

- [ ] Scripted deterministic agent (a `sys.executable` script that writes a
      file and emits the `AgentResult`/verdict JSON contracts used by
      `acceptance_test.py`): drive `agentops task` (single_turn) →
      `agentops continue` ×N → READY → merged, in a throwaway git repo,
      across separate processes with persisted `.agentops` state. Assert:
      exactly one task advances per call, state survives restarts, worktree
      removed on READY, clean `git status` afterwards.
- [ ] Codify as an acceptance-style scenario beside `acceptance_test.py`
      (plus an autonomous-mode twin proving the legacy path still merges).
- [ ] Direct test for `AgentOpsController.continue_workflow` (currently only
      FakeController-level coverage): real scratch repo + scripted agent,
      assert callback sequence `workflow-started → workflow-result →
      thread-finished`, finalize-on-READY merge, worktree removal,
      cancel → `{"kind": "cancelled"}` with worktree preserved, and generic
      error → error callback with no merge.
- Acceptance: one scripted command from a clean checkout demonstrates
  task → continue×N → READY → merged end-to-end on Linux.

## Phase 2 — Decide and pin handoff semantics (M)

Reading the code raised a product question tests must answer: a handoff sends
one `WorkerTurn` with the pack attached but does not mark any workflow task,
persist the pack, or record an agent run. The next `run_next_turn` re-runs
the same ready task with the normal dependency prompt only.

- [ ] Live test: handoff to scripted CLI worker B (recording its prompt to a
      side file), then Continue. Assert what actually happens today:
      does B's file satisfy implementation evidence, does work duplicate,
      is the pack ever re-presented?
- [ ] Decide intended semantics (options: handoff advances/marks the task;
      pack persisted and re-attached next turn; or handoff is purely an
      out-of-band turn and Continue is documented to re-run). Implement the
      decision + regression tests.
- [ ] Mock-echo pollution: `mock-echo.txt` in the worktree can be picked up
      as `files_changed` evidence by the next real turn. Exclude it in the
      metadata collector or rename/document the behavior — pin with a test.
- [ ] Slow-worker behavior: a hanging CLI handoff blocks synchronously
      (no timeout passed to `CliWorkerAdapter`), and bridge `cancel()`
      always returns False, so GUI Cancel during a handoff is a dead end.
      Decide: pass the agent timeout through, disable Cancel affordance
      during bridge turns with an explanatory tooltip, or both.
- Acceptance: semantics written in `agentops/README.md`, covered by tests.

## Phase 3 — Web bridge live validation and fixes (S–M)

All bridge tests use a fake transport; the default urllib transport has
never talked to a real socket. Two likely defects were found by reading:

- [ ] **Approval retry loop (likely bug):** the bridge requires
      `approval_id` on resend after approval, but `WebBridgeAdapter._send_api`
      never sends one — retrying after approving in the bridge GUI creates a
      fresh pending approval forever. Fix: remember the approval id per
      provider in the adapter, resend with it, surface it in `TurnResult`.
      Validate live: 202 → approve via bridge API → retry → 201 (or 503
      not-configured, which still proves the gate was passed; no paid
      provider key needed for the 503 outcome).
- [ ] **Token rotation (likely bug):** the controller caches one adapter
      (keyed by name/channel/URL, not token) and the token is frozen in the
      transport closure at construction. After bridge token rotation the
      slot will stick at `auth_expired` until AgentOps restarts. Fix options:
      re-read the token file per request, or include token-file mtime in the
      cache key. Validate live against a throwaway bridge DB.
- [ ] Live happy path: start `agent_bridge serve` on a temp DB, adapter
      default transport → Ready; consumer turn persists a conversation/
      message (check via bridge CLI/poll); second turn reuses the conversation.
- [ ] Companion-offline behavior: with the Chrome extension absent the slot
      still says Ready and turns queue — confirm that's the intended manual
      story end-to-end (poll as `browser-companion` receives the message).
- [ ] Codify as an env-gated live integration test
      (`AGENTOPS_BRIDGE_LIVE=1`, skipped otherwise) so CI stays hermetic.
- Acceptance: live driver script passes consumer + approval-retry flows;
  bridge's own suite (`cd small-projects/agent-bridge && python -m unittest
  discover -s tests`) still green (no bridge changes expected).

## Phase 4 — Config, doctor, and CLI parity (S–M)

- [ ] `agentops init`: `execution_mode` currently arrives only because
      `init_config` deep-copies the bundled runtime verbatim. Set
      `runtime["execution_mode"] = "single_turn"` explicitly in
      `build_config` and pin the generated value in `test_init_doctor.py`.
      (If the key is ever absent, `load_config` defaults autonomous — a
      hand-edited config silently flips behavior.)
- [ ] `agentops doctor`: add an `execution-mode` finding (OK/WARN, never
      BLOCK — both modes are valid) explaining the one-turn stop, plus
      mock/bridge slot rows mirroring the GUI strip's env rules
      (`AGENTOPS_MOCK_ECHO`, `AGENTOPS_WEB_BRIDGE`). Decide doctor semantics
      for mock-only setups: today doctor BLOCKs "no usable agent" while the
      GUI strip shows a ready mock — those should agree. Tests via the
      injected `environ` seam.
- [ ] CLI parity with the GUI strip: `agentops workers [--cwd] [--json]`
      (wraps `controller.worker_statuses`) and
      `agentops handoff <workflow_id> [--to WORKER]` (wraps
      `handoff_workflow`; unknown/not-ready target → exit 2). Follow the
      existing early-return/lazy-import pattern in `cli.py`, not CliServices.
- Acceptance: a fresh clone can diagnose "why did my task stop after one
  turn?" from `agentops doctor` alone; terminal users can list workers and
  hand off without opening the GUI.

## Phase 5 — GUI state-machine and size coverage (S–M)

- [ ] Button state tests (no force-enabling): Handoff/Continue disabled with
      no workflow, while running, while a handoff is in flight, re-enabled
      on success/failure with correct toasts; stale strip selection after
      repo switch/status change; controller raising → error toast.
- [ ] Sizes: SlotStrip and RightPane actions at 960×620 (minimum) and
      1100×700 (420px pane), >6 workers, long names, cooldown reset label at
      narrow sidebar width; assert no horizontal scrollbar and pill/button
      text fully visible.
- [ ] Snapshot matrix: extend `tests/gui_snapshots` beyond 1100×700 for the
      Workflows view with slot strip populated, and extend clipped-label
      checks to `QPushButton` (`sizeHint() <= geometry()`), since pills and
      header buttons are invisible to the current label-only check.
- Acceptance: CI gui-tests covers the new widgets' states and sizes;
  Phase 0's flake class (payload-restore races) has a regression test.

## Phase 6 — Windows validation (M, needs a Windows desktop/runner)

CI today: `windows-prompt-transport` proves `.cmd` shim byte-exactness for
`AgentRunner` only; full suite never runs on Windows in CI; the exe smoke
(dispatch-only) proves launch/close, never clicks.

- [ ] One-off `windows-latest` full-suite run
      (`python -m unittest discover -s tests` with PySide6): triage
      platform failures (fonts, `.cmd` resolution, path casing).
- [ ] Manual exe smoke: build (`python scripts/build_windows_exe.py --smoke`
      from `agentops/` after installing `.[windows,desktop]`), archive-inspect
      that `worker_adapter`, `context_pack`, `adapters.web_bridge`,
      `gui/slots` are in the frozen app (packaging relies on import
      analysis following the `gui_controller` re-exports — pin those four
      modules in `test_windows_packaging.py` so pruning them fails loudly).
      In the exe: fake `.cmd` agent + mock slot → Handoff turn, Continue
      advances one turn per click, Apply/Discard enablement around a live
      run, no console window during turns, clean exit with no orphan process.
- Acceptance: exe smoke checklist recorded in `.agents/outputs/`; archive
  inspection output attached to the follow-up PR.

## Phase 7 — Later polish (explicitly later, L bucket)

- Persist bridge cooldowns in `agent_cooldowns` so a rate-limit cooldown
  survives GUI restarts (today the cached adapter is in-memory only).
- Record handoffs as typed timeline events (today: legacy `handoff` event
  with only the diff summary; the pack itself is not persisted by design —
  revisit if audit needs grow).
- README screenshots from the snapshot harness; first-run empty-repo UX
  (slot strip currently lives in the sidebar, which only shows on the
  Workflows view — decide if pills belong on Dashboard too).
- Accessibility pass per antislop-human: keyboard-only path through
  pills → Handoff → Continue → diff actions, focus visibility at 960px.

## Sequencing

Phase 0 → Phase 1 and Phase 3 in parallel → Phase 2 (needs Phase 1's live
harness) → Phase 4 → Phase 5 → Phase 6 → Phase 7. Each phase lands as its
own PR with the full agentops suite + lint + evidence regeneration, per
`tasks/after-task.md`.
