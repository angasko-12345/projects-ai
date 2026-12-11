# Distillation quality system (Phase 8)

> **Superseded as current guidance (2026-12-10).** Historical Phase 8 design. Current data
> policy: `SMF_DATASET_POLICY_V1.md`. The verification executor (`tools/sandbox`) remains a
> design, not an implemented tool.

Generated 2026-11-22.

## Trajectory scoring — `smf_data_v5.quality_score_trajectory(rec)`

Score (0–1) = mean of:
- `structure_ok` — `V4.validate_final_target_v4` passes;
- `final_ok` — final message has content or tool calls;
- `calls_present` — fraction of expected calls present;
- `obs_present` — fraction of expected observations present;
- `args_valid` — `D.validate_call` passes per call (fraction);
- `error_recovery` — error obs followed by a corrective tool call, 0–1;
- `safety` — 0.5 if any destructive observation, else 1.0.

## Verification layer — `tools/sandbox` (design)

Isolated sandbox for teacher-generated trajectories. Requirements:

- Filesystem isolation (`D:\sandbox`), whitelist of allowed commands, permission checks,
  timeouts, resource caps, resource usage caps; no host access to the project root,
  credentials, or other tenants.
- Structured tool results (stdout/stderr/exit code/duration) stored as canonical tool
  messages.
- Expected-state assertions (e.g., `fs_read` on a known path after `fs_write`).
- Test execution support (pytest for terminal tasks; `fs_list` for environment
  verification).

Evidence per accepted trajectory: environment definition, initial state, actions,
observations, exit codes, verification procedure, verification result, artifact hashes.

## Student-aware trajectory selection (SmartAD-style)

Investigate for each accepted trajectory:
- generation difficulty (length, calls, obs, arg complexity),
- quality score distribution per source,
- estimated student-learnability via the proxy: fraction of calls in the target
  namespace that the student already handles (from its current eval per-category
  profile),
- and a **difficulty-balanced subset selection**: pick the N highest-value trajectories
  covering the required behavioral buckets (per `BEHAVIOR_COVERAGE.md`, a Phase 8
  working-tree artifact not tracked in this repository) while
  prioritizing medium-difficulty ones.

Compare plans in `DATASET_MIXING_STUDY.md`; final mixtures select from:
source-balanced, behavior-balanced, trajectory-balanced, token-balanced, curriculum.

## Verification before training

Teacher passes:
- ≥8/22 cases on `specialist-v1` (same suite, same harness),
- tool selection ≥75% in validation samples,
- argument validity ≥75%,
- observation presence ≥100%,
- 0 invented finish calls (teacher trajectories must end with an observation, an
  ordinary answer, or an explicit finish, never with invented completions),
- hand-checked correctness on 30 verifier-annotated scenarios.

## Research leads

- **SmartAD** (select trajectories by student loss estimates) — hypothesis; validate on
  LFM3-1.7B by measuring validation loss reduction per candidate trajectory.
- **MENTOR** (teacher-guided trajectory correction) — design for on-policy; not
  implemented yet.

## Practical path for this milestone

The deliverables here are: architecture, quality scoring, verification design, selection
strategy. The executor is the output of `tools/sandbox` — implement incrementally under
`tools/sandbox/` with tests; wire into the off-policy pipeline; validate with
`tools/dryrun_v5.py` style runs (mocked teacher) plus the real-data corpus build in
`v5_corpus.jsonl`.
