# Experiment plan (Phase 8)

> **Superseded (2026-12-10).** This 2026-11-22 plan predates the current policy and training
> plan. Use `SMF_DATASET_POLICY_V1.md`, `SMF_TRAINING_PLAN.md` and `PROJECT_STATUS.md` as the
> current sources; the E0-E7 ablations below are historical design.

Generated 2026-11-22. Design of controlled ablations; nothing executed here
(no GPU). Evidence sources: `v5_manifest.json`, `BEHAVIOR_COVERAGE.md` (Phase 8 working
tree - not tracked in this repository), `DATASET_MIXING_STUDY.md`,
`phase-6-research/V2_V3_ROOT_CAUSE.md`.

## Sequencing (important, from V2/V3)

0. **Completion-signal gap first.** Before any mixture/training changes, close
   the `explicit_finish = 0` / `explicit_ask_user = 0` gap:
   - Option A (preferred): real Pi sessions with unambiguous completion text
     (bounded, validated by `DISTILLATION_QUALITY.md` thresholds).
   - Option B: teacher-generated finish/ask demos via the off-policy pipeline
     (Section "Execution verification" below) with execution verification.
   Evidence for the sequencing: V3 lost 6+2 cases because finish/ask signals
   vanished (`V3_EVALUATION.md`, `V2_V3_ROOT_CAUSE.md`).
1. `EXPERIMENT_PLAN` E0: validate teacher quality gates
   (`DISTILLATION_QUALITY.md` "Teacher passes").
2. **Mixture study:** run `DATASET_MIXING_STUDY.md` simulation; choose plan.
3. E1-E7 ablations below, each a CPU dry-run of `build_v5` + smoke eval on
   specialist-v1 where possible (no GPU; real fine-tunes come later as V6+).

## Ablations

| Exp | Training data | Goal |
|---|---|---|
| E0 | Validation of current baseline: LFM3-1.7B vs `agent-worker/lfm3-1p7b-sft-v1` | Baseline continuity (already have: 50.0%; V2 was 54.5%, V3 was 40.9%) |
| E1 | `pi` + `fable5` + (completion-signal additions from Step 0) | Real trajectories, completion signals |
| E2 | `pi` + `fable5` + teaching style blend (behavior-balanced) | Confirm behavior-balanced beats source-balanced |
| E3 | Teacher-generated demos only (a) — teacher on easy tasks (b) — teacher on hard tasks | Test teacher reliability spectrum |
| E4 | V5 real trajectories + fable5 | Dominant mixture test |
| E5 | E4 + teacher demos on completion-gap cases | Completion coverage |
| E6 | E4 + teacher demos on multi-step/recovery gaps | Recovery/multi-step coverage |
| E7 | Best mixture + student-aware filtering (SmartAD-style) | Student-fit optimization |

Ordering: E1 → E2 → E5/E6 → E7.

## Evaluation criteria (must hold; no deployment claims)

- Case success: Δ ≥ +5 pp vs the **original-model baseline** (50.0% → target ≥ 55%) to declare
  progress. The 54.5% V2 adapter is a fine-tuned result, not a baseline.
- Tool selection + argument validity + parse validity: track; no regressions >3 pp.
- **False completion: 0% on-failure patterns from Phase 7** (the V3 lesson).
- Multi-step and recovery improvements measurable by `BEHAVIOR_COVERAGE.md`
  deltas (pre vs post) - that file is a Phase 8 working-tree artifact, not part of this
  repository.

## Execution verification (teacher + distillation)

- Verified trajectories: ≥95% of accepted teacher demos pass sandboxed execution
  with expected-state assertions (`DISTILLATION_QUALITY.md`).
- Generated finish/ask demos: only from teacher-verified successful tasks (or
  real unambiguous completions); every demo recorded with verification outcome.
- Golden sets: 30 hand-checked verifier-annotated scenarios (per
  `DISTILLATION_QUALITY.md`) — no synthetic goldens.

## Repro

- `py -3.12 src\hf_discovery.py` (catalog), `py -3.12 tools\build_corpus_v5.py`
  (corpus), `py -3.12 tools\phase8_docs.py` (docs - this script is not present in this
  repository checkout; the Phase 8 docs were produced in the external working tree).
- All seeds: `seed=7` for splits; deterministic `--maxdevv-files`, `--thomas-files`
  caps; dataset revisions in `v5_manifest.json`.

## Next authorized steps

1. Teacher validation (bounded GPU pilot; no training data changes yet).
2. Run E1/E2/E4 CPU dry-runs (structural; no GPU).
3. Fill completion-signal gap (Section 0) before selecting E5/E6.
4. Full GPU V6 training + specialist-v1 eval after a green mixture.
