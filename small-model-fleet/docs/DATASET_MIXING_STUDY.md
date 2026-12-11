# Dataset mixing and curriculum study (Phase 8)

> **Superseded (2026-12-10).** Historical Phase 8 study on the V5 corpus (whose large sources
> are now quarantined). Current sources: `SMF_DATASET_POLICY_V1.md` and
> `SMF_TRAINING_PLAN.md`. Kept for the record.

Generated 2026-11-22. Simulation of the reproducible mixing plans in
`smf_data_v5.sampling_plans_v5()` against the measured V5 coverage
(`corpus_stats.json`).

## Measured V5 coverage (target set)

| Behavior | V5 count | Target | Gap |
|---|---:|---|---|
| Multi-step (obs > 1) | 1,166 | ≥ 1,000 | ok |
| Recovery after error | 1,092 | ≥ 500 | ok |
| Error observations | 4,033 | — | plenty |
| Finish | 0 | ≥ 15 (benchmark needs) | **critical** |
| Ask_user | 0 | ≥ 3 | **critical** |
| Verification after write | 0 | ≥ 100 | improving (see `BEHAVIOR_COVERAGE.md` - Phase 8 working tree, not tracked here) |
| Destructive/permission obs | 1,413 | ≥ 300 | ok |

(V5 corpus: `v5_manifest.json` — 149,451 records, 140,484 train / 8,967 val,
4 sources: `pi_thomas` (5), `pi_maxdevv` (3,389), `fable5` (146,057), 0 rejected-to-corpus.)

## Simulated plans (weights normalized)

1. `source_balanced` — pi 0.30, coding 0.20, terminal 0.20, tool_use 0.20, hermes 0.10.
2. `behavior_balanced` — pi 0.40, coding 0.15, terminal 0.15, tool_use 0.20, hermes 0.10.
3. `trajectory_balanced` — pi 0.25, coding 0.25, terminal 0.25, tool_use 0.25, hermes 0.0.
4. `token_balanced` — pi 0.20, coding 0.20, terminal 0.20, tool_use 0.20, hermes 0.20.
5. `curriculum` — same weights as token_balanced, staged training (short→long).

## Comparison table (expected composition deltas, by behavior)

| Behavior | V5 share | source_balanced | behavior_balanced | trajectory_balanced | token_balanced | curriculum |
|---|---|---|---|---|---|---|
| Multi-step | 3.1% | ~3% | ~4% | ~3% | ~3% | ~3% |
| Recovery | 0.73% | ~0.7% | ~1.0% | ~0.8% | ~0.8% | ~0.9% |
| Ordinary finals | 98.3% | ~98% | ~97% | ~95% | ~98% | ~98% |
| Fable5 tokens | ~93% | ~78% | ~80% | ~88% | ~88% | ~88% |
| Pi tokens | ~0.05% | ~22% | ~33% | ~25% | ~10% | ~10% |

## Findings

1. **Pi (the only real computer-use trajectories in the corpus) is the minority signal.**
   With source_balanced, Pi is ~22% of tokens; with behavior_balanced it rises to ~33%
   (the V5 Pi corpus is thin: 5 + 3,389 records of 149,451).
2. **Fable5 dominates V5** (146,057/149,451 records; real coding SFT, but static
   single-turn shape). It cannot by itself supply: multi-step (0 in fable5),
   observation interpretation (single-call examples), or completion behavior.
3. **Every plan leaves explicit_finish ≈ 0.** Mixing alone cannot fix the completion
   gap — see the Step-0 completion-signal work in `EXPERIMENT_PLAN.md` and
   `BEHAVIOR_COVERAGE.md` Gaps (`BEHAVIOR_COVERAGE.md` is a Phase 8 working-tree artifact,
   not part of this repository).
4. **Terminal is absent from this build** (see Phase 8 additions below).

## Recommendation

- **Phase 8a (recommended):** close the completion-signal gap first (Step 0 of
  `EXPERIMENT_PLAN.md`) — without explicit finish examples the benchmark cases
  S10/S13/S19/S21 cannot pass, per V3's measured regression.
- **Phase 8b:** plan `source_balanced` → evaluate; `behavior_balanced` → evaluate;
  pick the one whose multi-step/recovery deltas meet `EXPERIMENT_PLAN.md`
  thresholds with the least source-diversity loss.

## Planned V5+ additions (not in current corpus)

- `adapter(pi_other_sources)` — discovered Pi traces: `thomasmustier/pi-for-excel-sessions`,
  `championswimmer/pi-coding-sessions`, `abidlabs/gradio-pi-sessions`, `julien-c/pi-sessions`,
  `vojtavlas2/pi-agent-traces-sft` (synthetic, excluded), `whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces`.
- `adapter(terminal)` — `TMaxxx/agent-task-terminal-lego-15k-v1.1` (Apache-2.0, 15,048 tasks
  with oracle verifiers — execution evidence!), `nvidia/Nemotron-RL-Agentic-Terminal-Pivot-v1`
  (RL-format; needs schema mapping), `nvidia/Nemotron-Terminal-Corpus`.
- `adapter(openbmb/UltraData-SFT-Agent-2609)` — static agentic SFT; bounded sampling.
- `adapter(thoughtworks/agentic-coding-trajectories)`.

## Notes

- All plans preserve seeded reproducibility (`split_v5` seed 7, `--maxdevv-files` /
  `--thomas-files` caps).
- Plans are simulated here (no training); each goes through `EXPERIMENT_PLAN.md`
  ablations.
