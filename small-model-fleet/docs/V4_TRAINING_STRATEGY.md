# SFT v4 training strategy comparison

> **Superseded (2026-12-10).** Historical V4-era comparison (2026-11-21), predating the
> V6/Phase 12 pipeline. Current training plan: `SMF_TRAINING_PLAN.md`. Kept for the record.

Date: 2026-11-21. No GPU job or training was launched.

## Recommended primary strategy

**V4 supervised fine-tuning on a behaviorally balanced, real-trajectory corpus.**

Why:
- It directly addresses the measured data/transformation gaps.
- It preserves the existing training stack and LFM3 architecture.
- It can add real multi-step, recovery, and observation behavior without inventing synthetic examples.
- It fits Kaggle T4 quota and LFM3-1.7B size.

## Secondary strategy

**Curriculum-ordered SFT.** If time permits, order examples by difficulty:
1. Correct tool selection.
2. Valid argument construction.
3. Sequential tool use.
4. Observation interpretation.
5. Failure recovery.
6. Long-horizon execution.

## Other approaches compared

| Strategy | What it addresses | Data reqs | Compute on T4 | Compatibility | Expected benefit | Risks |
|---|---|---|---|---|---|---|
| V4 SFT | Tool selection, multi-step, recovery, safety | Real trajectories from phase 6 | ~2–2.5 h | Strong | Likely improves tool use and safety | Requires licensing review |
| Curriculum SFT | Behavioral difficulty ordering | Same V4 corpus | Similar | Strong | May improve reliability | Complex to curate |
| Knowledge distillation | Quality of training signal | Teacher trajectories | Moderate-high | Medium | May improve capability | License and drift risk |
| DPO/preference optimization | Choice quality and safety | Preference pairs | High | Medium | Can improve outcomes | Complex reward design |
| GRPO/agentic RL | End-to-end agent behavior | Rollout logs | High | Strong | Potential large gains | Noisy, expensive, not root cause |
| Specialized adapters | Split domains | Domain datasets | Moderate | Strong | Easier rollouts | Complex orchestration |

## Why not DPO/GRPO now

Evidence shows the main problem is training-data behavior. V4 should be run first and evaluated against baseline/V2/V3. If safety/task success improves, DPO/GRPO can be reconsidered.

## Practical compute plan

- V2 used 97.8 min for 382 steps.
- V4 adds ~3,600–4,400 records.
- Plan: 2–2.5 h on T4, with pilot gate.

## Evidence

- `D:\tmp\small-model-fleet\phase-6-research\TRAINING_STRATEGY_COMPARISON.md`
- `docs/V4_TRAINING_CORPUS.md`
- `docs/V4_DATA_PIPELINE_DESIGN.md`
