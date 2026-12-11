# Proposed training mixture and integration plan

> **Superseded for the source mixture (2026-12-10).** `SMF_DATASET_POLICY_V1.md` (frozen
> 2026-11-30, amended 2026-12-10) is the current source/mixture policy; this 2026-11-28 plan is
> kept for its integration notes and history. Do not read its shares or gates as current.

Date **2026-11-28**. This is a plan, not an authorization. No GPU job is proposed here, and no
kernel changes are required: every source below enters through the existing V7 builder and the
existing `tail_v1` windowed converter.

## 1. What kind of data this is

| Use | Sources | Notes |
|---|---|---|
| SFT, primary | OpenHands SWE-rebench, WhiteCircle Pi, Open-SWE `resolved==1` | real trajectories, real observations |
| SFT, capped synthetic | SWE-Hero | 14% ceiling; teacher instructed every run to `finish` |
| SFT, action/recovery only | Terminal-Bench trajectories | never used to teach observation reading |
| SFT, UI actions (conditional) | A11y-CUA | only if a mapping table is written and reviewed first |
| Preference / ranking | **none** | no genuine preference labels found in any candidate |
| Evaluation only | CyTng CUA Debugger annotations, Holo4 rollouts, Tracebench (if licensed) | never trained |
| Excluded | AgentNet, ProCUA, markov-ai, atmike, MaxDevv, fable5, thoughtworks, TerminalTraj | modality or licence |

There is no honest preference dataset in this set. Do not synthesize one.

## 2. Proposed composition

Aligned to the existing `DEFAULT_CAPS` in `src/smf_data_v7.py` so no new caps are invented.

| Source | Train | Val | Share | Role |
|---|---:|---:|---:|---|
| OpenHands SWE-rebench (resolved, windowed) | 2,600 | 240 | 30% | real terminal/coding baseline |
| Open-SWE-Traces v1.0/v2.0 (`resolved==1`) | 2,000 | 180 | 23% | real, multi-scaffold, tool diversity |
| WhiteCircle Pi traces | 1,400 | 130 | 16% | real Pi loops, success-only |
| SWE-Hero (capped) | 1,200 | 110 | 14% | clean finish-after-work, synthetic |
| Terminal-Bench (action + recovery) | 800 | 70 | 9% | failure/recovery diversity |
| A11y-CUA (conditional) | 600 | 60 | 7% | Windows `ui_click`/`ui_type` |
| Pi-thomas + Codex | 50 | 5 | 0.6% | native finish/ask provenance |
| **Total** | **8,650** | **795** | | ≈9% validation |

Estimated volume: at 1,200 tokens per windowed example this is ≈10.4M training tokens, one
epoch. That fits the existing T4 envelope (V2 used 442 steps at ~2.3 epochs on 3.5k examples).

Expected structural coverage: ≈7,000 `multi_step`, ≈6,600 `observation_action`, ≈1,200
`finish_after_success`, ≈2,000 recovery-adjacent examples pending human labels, ≈800
`write_verify` candidates. Controlled-only floors stay at 0.

## 3. Mandatory filters before the builder sees the data

1. **Open-SWE:** keep only `resolved == 1`. In the pilot shard, 1,647 of 2,500 runs call
   `finish` without resolving; training on those is how false completion gets taught.
2. **SWE-Hero:** keep only rows whose `model_patch` is non-empty and whose final observation
   is not an error. Cap at 14% of examples.
3. **OpenHands / WhiteCircle:** keep the existing V6 success filters; drop runs whose last
   observation is a failure and whose last call is `finish`.
4. **Terminal-Bench:** emit only the call and the short outcome. Do not emit `$xx` pointer
   observations as if they were tool output; either substitute the real command result when the
   step carries one, or drop the observation and tag the example `action_only`.
5. **A11y-CUA:** emit only clicks with real coordinates and text entry with real text. Declare
   `hotkey`, `scroll`, `drag` and window switching as dropped, with counts.
6. **All sources:** one assistant tool call per target (already enforced), 2,048/512 windows,
   completion-only loss, exact and near-duplicate removal, group-disjoint splits.

## 4. Split policy

- Group by source session or by `instance_id` / `task_name`; never split a task's trials across
  train and validation.
- Terminal-Bench: split by `task_name` (≈5 trials per task-agent pair).
- Open-SWE / OpenHands / SWE-Hero: split by `instance_id`, then keep the same `instance_id`
  in one split even when it appears under multiple scaffolds.
- `bench/` is test-only, is never read by a training script, and the fail-closed lexical gate
  stays on.
- Re-run the dedupe measurement after ingestion. The pilot measured 0 prompt matches against
  V6 and xLAM; that result does not transfer automatically to the full sources.

## 5. Integration steps

1. Add explicit entries to `data/dataset_decisions.json` for each accepted source, with the
   revision and evidence URL read on 2026-11-28. Nothing may be ingested before this.
2. Rebuild the corpus with `tools/build_corpus_v6.py` on its real defaults, or extend
   `tools/build_corpus_v7.py` with `open_swe`, `swe_hero` and `terminalbench` adapters. The
   adapters live in `src/smf_data_v4.py`/`smf_data_v5.py` style; no new framework.
3. Add the source→tool mapping tables from `DATASET_COVERAGE_ANALYSIS.md` to the adapter, with
   per-source drop counters for every call that has no canonical equivalent.
4. Verify the build: `sources` in the manifest must equal the corpus `source` counter (the
   current V6 manifest fails this check), every target valid, 0 leakage, 0 cross-split groups.
5. Dry-run on CPU with the existing `tools/smoke_v7_real_cache.py` path before any GPU request.
6. Only then request authorization for a single pilot→full SFT run, scored on the frozen
   specialist-v1 suite by the unchanged scorer.

## 6. Gates that must pass before a training request

| Gate | Check | Current state |
|---|---|---|
| G1 licence | every source has a decision + revision in `dataset_decisions.json` | partly passes (2026-12-10): the 2026-11-28 candidates are now recorded (15 dataset entries), but `Reduced-A11y-CUA` is `NOT_INGESTED` |
| G2 provenance | manifest source counts equal corpus source counts | **fails** on the existing V6 artifact |
| G3 completion hygiene | 0 `finish` targets on failed runs | not yet enforced; 1,647 known candidates in one Open-SWE shard |
| G4 duplication | 0 exact / 0 near-duplicate across train and val | pilot clean; full run pending |
| G5 leakage | 0 bench hits, fail-closed | existing gate passes for V4/V6 |
| G6 length | p95 total ≤ 2,560 tokens | V4 p95 1,978; new sources unmeasured |
| G7 balance | no source >35%, synthetic ≤14% (hard schema maximum 15%) | composition above satisfies it |

## 7. Explicit non-goals

- No DPO/preference run: there are no real preference labels.
- No vision fine-tune: four candidates are image-first, and the worker is text-only.
- No attempt to satisfy V7 floors from public data.   The 7 controlled-required floors (294 units)
  and the trusted-only labels need human authoring and two independent reviews, as documented
  in `V7_CONTROLLED_AUTHORING.md`.
- No full download of Open-SWE v2.0 (97.9 GB) or ProCUA (853 GB) before G1–G7 pass.
