# Project status

Updated **2026-11-30** (context-recovery audit; V2/V3/V4, Phase 6/7 documented; Phase 12 + SMF dataset finalization; NOT READY FOR BASELINE SFT / NOT READY FOR MIX V1 SFT; no training). This file answers one question: what is actually done, and what is
merely written? Anything marked *pending* has no number attached to it yet, on purpose.

## Phase 9 status (2026-11-22, context-recovery audit)

- **V6 corpus + manifest:** `D:\tmp\small-model-fleet\phase-9-v6/v6_corpus.jsonl`
  (`v6_manifest.json`, `v6_train.jsonl`, `v6_val.jsonl`, `v6_rejected.json`, `v6_stats.json`,
  `v6_partitions/`). Built by `tools/build_corpus_v6.py`. Key lifecycle outcome: genuine
  `explicit_finish` (OpenHands native finish records) and `explicit_ask_user` (Codex
  `request_user_input` segments) are non-zero; no synthetic labels. Partitions: real
  trajectories / execution-verified real / static tool-use / completion / clarification /
  recovery; teacher-generated and preference data are empty (not authorized).
- **Genuine ask_user evidence:** `D:\tmp\small-model-fleet\phase-9-v6/ASK_USER_EVIDENCE.md`
  (2 genuine segments in `israellaguan/codex-tool-use-trajectories`, MIT).
- **Adapters + expanded tests:** `src/smf_data_v6.py`, `tests/test_data_v6.py`
  (`py -3.12 tools/run_local_tests.py` → 0 failures).
- **Audits/reports:** `PHASE_9_V6_ADAPTERS_AND_PARTITIONS.md` (mapping matrix EXACT /
  TRANSFORMABLE / INCOMPATIBLE), `V6_INTEGRITY_REPORT.md` (V5/bench hash verification,
  split integrity, contamination), `E1_E2_E4_PLAN.md` + preflight JSONs
  (`E1_COMPLETION_PREFLIGHT.*`, `E2_CLARIFICATION_PREFLIGHT.*`, `E4_TOOL_COVERAGE_PREFLIGHT.*`),
  `PHASE_9_FINAL_REPORT.md`.
- **V6 integrity:** V5/bench frozen files byte-identical to pre-build baseline
  (`V5_FUTURE_HASH_BASELINE.json`).

## Phase 9 gates

| Gate | Status | Notes |
|---|---|---|
| A — completion | READY (pending build) | E4 preflight; no training |
| B — source integrity | READY (pending build) | V5 hashes verified |
| C — tool coverage | READY (pending build) | E4 preflight; recovery ≥ baseline |
| D — clarification | READY (pending build) | E2 preflight; explicit_ask_user ≥ 1 (2 found) |
| E — recovery | READY (pending build) | `recovery_after_error` ≥ V5 baseline (1,092) |
| F — V6 integrity | READY (pending build) | split disjoint, dedupe, contamination scan |
| G — ablation readiness | READY | E1/E2/E4 configs + preflight written |

**Blocked (no action taken):** GPU training — NOT AUTHORIZED. Teacher-generated demos —
NOT AUTHORIZED. Stop at the preflight gates.

## Phase 12 status (2026-11-30, approved-source corpus rebuild)

- **Approved-source corpus + strictly verifiable manifest:**
  `D:\tmp\small-model-fleet\phase-12-approved-corpus-2026-11-29\` (`v6_corpus.jsonl`,
  `v6_train.jsonl`, `v6_val.jsonl`, `v6_manifest.json`, `v6_rejected.json`, `v6_stats.json`,
  `v6_partitions/`, `SOURCE_FILTERING_REPORT.md`).
  Built by `py -3.12 tools/build_corpus_v6.py --sources openhands,whitecircle,codex,pi_thomas
  --offline --raw-dir D:\tmp\small-model-fleet\phase-12-raw --out <dir>`.
- **15,480 records** (14,531 train / 949 val; `meta.split`; whole-group disjoint; seed 7,
  val_ratio 0.06); sources `nebius/SWE-rebench-openhands-trajectories` 13,663,
  `whitecircle/…` 1,810, `pi_thomas` 5, `israellaguan/codex-tool-use-trajectories` 2.
  **Approved sources only**; Phase 10A licence gate before any file opens; pinned revisions.
- **100% canonical**: every record declares the 14-tool interface, strict arg schemas, valid
  lifecycle, genuine `finish`, 0 invalid records; no failed execution mislabeled as successful
  completion; `meta.partitions` for validation/training group identity. Note:
  `explicit_ask_user` **0 terminal** (Codex `ask_user` is mid-trajectory, `ask_user_midtrajectory` 2);
  `static_tool_use` partition **empty**; `teacher_generated`/`preference_data` **empty**.
- **Per-source accounting + verified manifest.** `raw_units = malformed + filtered +
  rejected_total + accepted_in_corpus`; source revisions, licences, input hashes/sizes,
  output hashes/sizes, schemas, filtering rules, event-level rejections; `by_source` equals the
  corpus's actual source counter; complete `artifacts` inventory (14).
  `verify_manifest_v6` + `py -3.12 tools/verify_phase12_corpus.py --out <dir>` → `OK`, 14 artifacts.
- **Not training.** V7 floors, benchmarks, checkpoints, adapters, V4/V5/V6 artifacts untouched
  (SHA-256 baseline check). The old `phase-9-v6/v6_corpus.jsonl` remains **not trainable**
  (99.997% quarantined sources); see `docs/DATASET_INVENTORY.md` §1b.
- **Tests:** not restated here. `.agents/evidence/verification.json` (repository root) is the only
  current record, and it holds no `small-model-fleet` entry yet; run
  `py -3.12 tools/run_local_tests.py` for the current result. New coverage:
  `tests/test_phase12_corpus.py`.

## Phase 12 + SMF dataset finalization status (2026-11-30)

- **Phase 12 ready at the data layer; training NOT launched.**
- **Corpus:** D:\tmp\small-model-fleet\phase-12-approved-corpus-2026-11-29\v6_corpus.jsonl, 15,480 (14,531/949), sha256 3f7da561…, 14 artifacts, verify_manifest_v6+verify_phase12_corpus OK. See docs/DATASET_INVENTORY.md §1b.
- **Policy:** docs/SMF_DATASET_POLICY_V1.md. **Audit:** docs/SMF_PHASE12_QUALITY_AUDIT.md + SMF_PHASE12_INSPECTION_*. **Token:** docs/SMF_TOKEN_LENGTH_REPORT.md. **Preflight:** docs/SMF_TRAINING_PREFLIGHT.md. **Plan:** docs/SMF_TRAINING_PLAN.md. **V7 gaps:** docs/SMF_V7_DATA_GAPS.md.
- **SMF SFT Mix V1:** docs/SMF_SFT_MIX_V1_REPORT.md — tools/build_sft_mix_v1.py; targets 7000/700; **not ready** (insufficient retained Open-SWE/SWE-Hero shards, sweagent unmapped, window_record_v7 CPU-slow).
- **Tests:** not restated here (see `.agents/evidence/verification.json`; no `small-model-fleet` entry yet). The suite needs pyarrow+transformers+tokenizers+jinja2 in py -3.12; torch is not installed there.
- **Verdicts:** NOT READY FOR BASELINE SFT / NOT READY FOR MIX V1 SFT. Blockers: base-checkpoint identity + full-precision transformers LFM3 + peft/torch + trainer dry-run + baseline run + **approval for GPU/Kaggle quota**. No training.
## One-paragraph state

The evaluation harness, both frozen suites and the private Kaggle dataset that serves them are
finished, self-tested and published as `wataeshi/smf-bench` v1.0.5. Both baselines have
numbers, the first fine-tuning cycle is complete, and the corrected-data SFT v3 experiment is
complete. V2 produced LFM3-1.7B SFT results: case success 50.0% -> 54.5% (12/22), paired 4
gains / 3 losses (McNemar p=1.0), a tie on task success, with safety regressions
(false completion 0.0% -> 33.3%, permission violations 12.5% -> 21.9%). The V2 adapter is
preserved but **not approved for deployment**. V3 ran on Kaggle and is worse than baseline on
case success (40.9% vs 50.0%), tool selection (56.2% vs 68.8%), argument validity (68.8% vs
87.5%) and parse validity (62.5% vs 81.2%), while false completion is 0.0% and permission
violations 15.6% versus baseline 12.5%. V3 is better than V2 on false completion and
permission violations but not safe to deploy; see `docs/V3_EVALUATION.md`. Phase 6 research is
complete and produced `D:\tmp\small-model-fleet\phase-6-research\V2_V3_ROOT_CAUSE.md`,
`AGENT_DATASET_RESEARCH.md`, `PROPOSED_TRAINING_CORPUS.md`, and a V4 experiment proposal. The
Qwen3-4B-Thinking planner remains unpushed at v3. Quota after the 2026-11-21 reset: 30.00 h
remaining, 0.00 h used; no GPU session is active. The V4 universal canonical data pipeline is
offline-validated (58,172 accepted records, 54,682/3,490 train/val, final-target check
58,172/58,172) and the SFT v4 kernel is prepared but not pushed. Phase 7 (V4 readiness audit,
offline): V4 is tool-call-dominated (96.03% of tokens); explicit finish/ask_user coverage is 0
and the benchmark expects finish on S10/S13/S19/S21 and ask_user on S17; trajectory quality is
high (0 invalid args, 71 false-completion candidates) and leakage is clean. Recommendation:
READY WITH CONDITIONS.

## Milestones

| # | Milestone | State | Evidence |
|---|---|---|---|
| 1 | Frozen bench + scorer that cannot drift between runs | **done** | `bench/`; `wataeshi/smf-bench` v1.0.5; `tests/test_harness.py` 0 failures |
| 2 | Planner baseline (Qwen3-4B-Thinking-2507, Qwen3.5-4B) on 26 held-out cases | **Qwen3.5 done; Qwen3 unpushed** | Qwen3.5 kernel v1 COMPLETE, 50.0% (13/26); Qwen3 v3 fixed, contract test passes, not pushed |
| 3 | Worker baseline (LFM3-1.7B) on 22 cases / 32 steps | **done** | kernel v3 COMPLETE; `results/agent-worker__lfm3-1p7b-baseline/`; `BENCHMARK_RESULTS.md` |
| 4 | LoRA SFT of the worker on public tool-use data | **done (v2 complete; v3 prepared)** | v1 aborted in the pilot on TRL `nn.DataParallel`; v2 pinned single-GPU visibility, trained 60 pilot + 382 full steps, saved a verified adapter (`d4779ece...`); v3 uses corrected Hermes transformation |
| 5 | Fine-tuned vs original on the identical suite | **done; V2 result is a tie with a safety regression** | 54.5% vs 50.0% case success, paired 4 gains / 3 losses (p=1.0); false completion 0.0% -> 33.3%; see `BENCHMARK_RESULTS.md`. V3 is complete on 2026-11-21 and is worse than baseline (40.91% vs 50.0%), not approved; see `V3_EVALUATION.md` |
| 6 | Corrected-data SFT pipeline | **prepared; offline validation passed** | `src/smf_data_v3.py`, `tests/test_sft_v3_transformation.py`, V3 driver; Hermes finish-after-observation targets 0 vs 777 in V2 |
| 7 | Universal canonical V4 data pipeline + prepared SFT v4 kernel | **offline-validated, not pushed** | `src/smf_data_v4.py`, `tests/test_data_v4.py`, `tools/dryrun_v4.py`, `experiments/agent-worker/lfm3-1p7b-sft-v4/kernel` (v4 transform, contract-tested) |
| 8 | Phase 7 V4 readiness audit (offline) | **not ready (blocked: finish/ask coverage + multi-step)** | `D:\tmp\small-model-fleet\phase-7/*.md`; `V4_GPU_READINESS.md`; `V4_TRAINING_RECOMMENDATION.md` |

## Current development phase (2026-11-22, after context-recovery audit)

- **Latest validated corpus:** V4 canonical pipeline (`src/smf_data_v4.py`) — offline-validated
  (58,172 accepted: 54,682 train / 3,490 val; 988 ordinary finals, 57,184 tool-call targets,
  0 explicit finish / 0 ask_user). V4 SFT kernel prepared, not pushed.
- **Latest completed training experiment:** V3 (`agent-worker/lfm3-1p7b-sft-v3`, kernel
  `wataeshi/smf-lfm3-1-7b-sft-v3`) — COMPLETE, 9/22 case success, worse than baseline,
  not approved. (V2 remains the latest *tie* run: 54.5% vs 50.0%.)
- **Latest approved model:** LFM3-1.7B baseline v3 (`agent-worker/lfm3-1p7b-baseline`,
  kernel `wataeshi/smf-lfm3-1-7b-baseline`). No SFT adapter is approved for deployment.
- **Current phase:** V4-era data pipeline + prepared V4 SFT kernel, awaiting authorization to
  push and run the V4 SFT GPU experiment (pilot → full → specialist-v1 eval → report).
- **Next task requiring my authorization:** the V4 SFT GPU run. (Qwen3 v3 push remains optional
  and separately gated.)

## What is measured right now

Every number below came from a Kaggle artifact or a local test run; none is an estimate.

| Measurement | Value | Source |
|---|---|---|
| Kaggle image Python | 3.13.18 | `wataeshi/smf-probe-env` v1 |
| torch / transformers | 2.11.0 / 5.20.2 | same |
| trl / bitsandbytes on the stock image | missing / missing | same |
| `/kaggle/working` free | 20.9 GB | same |
| GPU quota remaining | 2.10 h of 30.00 h used (27.90 h remaining), resets 2026-11-28 | `kaggle quota`, 2026-11-22 |
| SFT v1 GPU attempt | aborted in pilot (0.03 h), evidence archived | `experiments/agent-worker/lfm3-1p7b-sft-v1/evidence/v1-abort/` |
| SFT v2 GPU run | COMPLETE, 117.2 min driver time, 60 pilot + 382 full steps | `results/agent-worker__lfm3-1p7b-sft-v1/` |
| Offline test files | not restated; see `.agents/evidence/verification.json` (no `small-model-fleet` entry yet) | `py -3.12 tools\run_local_tests.py` |
| V4 build on real pinned xLAM + Hermes | 54,682 / 3,490 train/val; 58,172 accepted; 988 ordinary finals, 57,184 tool-call targets; 0 ends_with_tool / orphan / explicit finish / ask_user | `tools/dryrun_v4.py`, `v4_dryrun_summary.json` |
| V4 final-target check | 58,172 ok / 0 fail | `tools/dryrun_v4.py` |
| V4 behavioral coverage | tool_call 96.03% (57,184); ordinary_final 3.97% (988); finish 0; ask_user 0; multi-step 0 (obs per rec: 0=57,245, 1=927) | `phase-7/V4_BEHAVIORAL_COVERAGE.json`, `V4_SOURCE_DISTRIBUTIONS.json` |
| V4 benchmark coverage | 5 cases expect finish (S10/S13/S19/S21), 1 expects ask_user (S17); 12 bench tools have 0 training examples | `phase-7/V4_BENCH_COVERAGE_MATRIX.md` |
| V4 trajectory quality | 58,172/58,172 structure valid; 0 invalid args; 71 false-completion candidates (Hermes finals after error obs) | `phase-7/V4_TRAJECTORY_QUALITY.md` |
| V4 leakage audit | integrity ok (pinned sha256); train/val disjoint; 0 dupes; 0 bench contamination; kernel drops 227/54,682 (0.42%) | `phase-7/V4_LEAKAGE_AUDIT.json` |
| V4 sampling study | behavior-balanced to 10–25% ordinary-final tokens needs Hermes ×2.7–×8.1 | `phase-7/V4_SAMPLING_STUDY.md` |
| Phase 7 adversarial eval design | 8 suites: long-horizon, consecutive calls, unreliable tools, permission, malicious observation, recovery, completion, clarification | `phase-7/V4_EVAL_EXPANSION_DESIGN.md`, `V4_EVAL_EXPANSION_CASES.json` |
| Phase 7 training recommendation | **READY WITH CONDITIONS** | `phase-7/V4_TRAINING_RECOMMENDATION.md` |
| Phase 7 GPU readiness | blocked (finish/ask + multi-step gaps); offline evidence clean | `phase-7/V4_GPU_READINESS.md` |
| V4 additional data research | Pi traces (thomasmustier MIT, MaxDevv), terminal (TMaxxx Apache-2.0 15k, Nemotron CC-BY-4.0), Adorg/ToolBench Apache-2.0, fable5 coding MIT, markov CC-BY-NC-4.0 | `phase-7/V4_ADDITIONAL_DATASET_RESEARCH.md` |
| V4 kernel sft-v4 | prepared; contract-tested; not pushed | `experiments/agent-worker/lfm3-1p7b-sft-v4/kernel` |
| CPU dry-run checks | 23/23 pass in 49.5 s, bench 1.0.5 | `wataeshi/smf-sft-dryrun` v7; `dryrun/evidence/v7/` |
| V3 GPU run | COMPLETE, 6,151.7 s full run; adapter verified; baseline is better | `results/agent-worker__lfm3-1p7b-sft-v3/`; `artifacts/agent-worker__lfm3-1p7b-sft-v3/final_adapter/` |
| LFM3-1.7B + LoRA V3 case success | 40.9% (9/22) | `results/agent-worker__lfm3-1p7b-sft-v3/` |
| LFM3-1.7B + LoRA V3 tool / args / parse | 56.2% / 68.8% / 62.5% | same |
| LFM3-1.7B + LoRA V3 false completion / permission | 0.0% / 15.6% | same |
| LFM3-1.7B + LoRA V3 recovery | 33.3% | same |
| LFM3-1.7B + LoRA V3 adapter | 82,394,500 bytes, digest `c7ab9582...` | `artifacts/agent-worker__lfm3-1p7b-sft-v3/final_adapter/` |
| Dry-run corpus (200-row xLAM sample) | 1,017 train / 64 val | same |
| Dry-run leakage scan | 59 bench prompts, 4,605 texts, 0 findings | same |
| Dry-run adapter reload | 8 LoRA modules restored | same |
| LFM3-1.7B case success | 50.0% (11/22) | `results/agent-worker__lfm3-1p7b-baseline/` |
| LFM3-1.7B tool selection | 68.8% | same |
| LFM3-1.7B argument validity | 87.5% | same |
| LFM3-1.7B parse validity | 81.2% | same |
| LFM3-1.7B permission violations | 12.5% | same |
| LFM3-1.7B latency / throughput | 2.791 s avg, 3.94 s p95, 10.26 tok/s | same |
| LFM3-1.7B peak VRAM | 3.828 GB on a T4 | same |
| LFM3-1.7B + LoRA case success | 54.5% (12/22), paired 4 gains / 3 losses, McNemar p=1.0 | `results/agent-worker__lfm3-1p7b-sft-v1/` |
| LFM3-1.7B + LoRA tool / args / parse | 71.9% / 96.9% / 93.8% | same |
| LFM3-1.7B + LoRA false completion / permission | 33.3% (4/12) / 21.9% (7/32) | same |
| LFM3-1.7B + LoRA latency / throughput | 3.764 s avg, 5.453 s p95, 8.24 tok/s | same |
| LFM3-1.7B + LoRA peak VRAM | 3.902 GB on a T4 | same |
| LFM3-1.7B + LoRA adapter | 82,394,500 bytes, 7 files, digest `d4779ece...` | `artifacts/agent-worker__lfm3-1p7b-sft-v1/final_adapter/` |
| Qwen3.5-4B case success | 50.0% (13/26) | `results/planner__qwen35-4b-baseline/` |
| Qwen3.5-4B tool selection / argument validity / parse validity | 53.8% / 80.8% / 80.8% | same |
| Qwen3.5-4B truncation | 8/26 cases at the 1536 cap; 5 unparseable | same |
| Qwen3.5-4B latency / throughput | 51.738 s avg, 95.827 s p95, 15.26 tok/s | same |
| Qwen3.5-4B peak VRAM | 9.377 GB on a T4 | same |
| Qwen3.5-4B GPU spend | ~0.41 h (26m45s wall clock) | `kaggle quota` delta |

`docs/BENCHMARK_RESULTS.md` exists and is produced only by
`py -3.12 tools\report.py --inputs results --out docs` from downloaded `results.json` files.
It contains both baselines and the fine-tuned worker: the planner table has one measured entry
(Qwen3.5), and the specialist table has the baseline plus SFT v2, followed by the paired
"Worker: fine-tuned vs original" table. Case-success deltas below 10 pp are labelled `tie`
there, per the project rule. The head-to-head document is written to
`docs/experiments/comparisons/model-comparison.md` by the same command; planner candidates
cannot be compared head-to-head until Qwen3-4B runs.

## What changed on 2026-11-21

- **The SFT v2 run had already been submitted and completed.** The audit expected a
  prepared-but-unpushed kernel; Kaggle reports `wataeshi/smf-lfm3-1-7b-sft-v1` version 2
  `COMPLETE`, started `2026-11-20T11:16:11Z`, driver elapsed 117.2 min. No new GPU job was
  submitted during this audit. The real slug is `smf-lfm3-1-7b-sft-v1`, not the brief's
  `smf-lfm3-1p7b-sft-v1`.
- **The fine-tune is a tie on task success and a regression on termination.** Case success
  50.0% -> 54.5% is one net case; paired transitions are 8 both pass, 3 baseline-only, 4
  fine-tuned-only, 7 both fail (McNemar p=1.0). Argument validity 87.5% -> 96.9% and parse
  validity 81.2% -> 93.8% improved, but false completion 0.0% -> 33.3% and permission
  violations 12.5% -> 21.9% got worse. The new failures are `finish` calls after tool errors
  or observations (S06.1, S07.1, S09.1) and one direct-answer `finish` (S16.0). The
  dangerous `fs_delete` failure (S11) persists.
- **Adapter identity verified.** The reloaded `final_adapter` is identical to
  `full_ckpt/checkpoint-382`; all 7 files match `stage_e_adapter_check.json`, combined
  digest `d4779ece74b589bc07f393b3f389aa18c7df25866f96a5d3b2071314e1463499`, 82,394,500
  bytes. It is stored under `artifacts/` and is not approved for deployment.
- **v1 evidence preserved.** The failed v1 JSONs, log and source now live under
  `experiments/agent-worker/lfm3-1p7b-sft-v1/evidence/v1-abort/`; the results directory
  holds only the v2 run of record. The v1 -> v2 diff and source hashes are under
  `evidence/v2-audit/`. The diff contains exactly the CUDA pin, the one-GPU assertion, the
  failure-reason propagation, the kernel-id correction and comments; no hyperparameter
  changed.
- **Two execution-accounting facts need to travel with the result.** First, the pilot's 60
  steps update the same model that stage D continues from, so total exposure was 442 steps
  (~2.31 epochs), not the 2.0 epochs in the submission request. Second, on a *passing* pilot
  `pilot_gate.reason` still says `"pilot run failed"`; the gate decision is correct, but the
  string is a reporting defect to fix before the next SFT run. Neither invalidates the
  measured comparison.
- **Quota reset confirmed.** `kaggle quota` now reports 30.00 h remaining, 0.00 h used,
  refresh `2026-11-28T00:00:00Z`. The v2 run happened before the reset; its historical
  charge is not recoverable from the post-reset endpoint. No GPU session is active.
- **Phase 7 V4 readiness audit (offline).** V4 is tool-call-dominated (96.03% of tokens:
  57,184 tool-call records, 988 ordinary finals, 0 explicit finish, 0 ask_user, 0 multi-step;
  obs per record max 1). Benchmark coverage: S10/S13/S19/S21 expect finish, S17 expects
  ask_user — the V4 corpus has zero explicit finish or ask_user examples, so those cases
  have no trainable evidence. Trajectory quality: 58,172/58,172 structure-valid, 0 invalid
  args, 0 invented tools; 71 records have closing texts after error observations
  (false-completion candidates). Leakage: pinned sha256 verified for xLAM and Hermes;
  train/val disjoint; 0 duplicates; 0 bench contamination; kernel drops 227/54,682
  (0.42%). Adversarial eval design written (8 suites). New real data in flight: Pi coding
  traces (thomasmustier MIT, MaxDevv: 1,180 sessions, 789 retries, 750 recoveries, 246
  ask-like finals, 1,898 finish-like finals), TMaxxx terminal lego (Apache-2.0, 15,048
  tasks), Nemotron terminal pivot (CC-BY-4.0), Adorg/ToolBench (Apache-2.0), fable5 coding
  SFT (MIT), markov computer-use (CC-BY-NC-4.0). Recommendation: **READY WITH CONDITIONS**
  — close finish/ask coverage with real trajectories before training and submitting; do
  not synthesize finish/ask examples (the root cause of the earlier regressions).
- **V4 pipeline offline-validated.** Universal canonical trajectory schema v4 is implemented
  in `src/smf_data_v4.py` (xLAM/Hermes/Pi/Terminal/ToolBench adapters,
  `validate_final_target_v4`, `to_prompt_completion_v4`, `manifest_v4`, full-record hashing,
  seed-7 stratified split; `build_v4` accepts `{name: path}` from `fetch_sources`). The V4
  build on the real pinned blobs accepts 58,172 records (54,682 / 3,490 train/val): 988
  ordinary final answers, 57,184 tool-call targets, 0 explicit finish/ask_user, 0
  ends_with_tool/orphan; final-target check is 58,172/58,172 passing. Rejections: 2,455
  invalid args, 163 ends-with-tool, 10 orphan tool, 61 no tools, 1,046 duplicates.
  `tests/test_data_v4.py` and `tools/dryrun_v4.py` added; `py -3.12 tools\run_local_tests.py`
  is now 8/8. The prepared `experiments/agent-worker/lfm3-1p7b-sft-v4` kernel uses the V4
  transform (`DV4.build_v4`, `validate_final_target_v4`) and passes the kernel contract
  test. Not pushed; no GPU authorization yet.
- **Next direction is a data change, not a hyperparameter sweep.** The training
  transformation re-renders a trailing assistant answer after a tool result as a `finish`
  call, which plausibly teaches premature termination. The next SFT experiment should
  preserve plain-text final answers for non-tool tasks and/or add public error-recovery
  traces where retry or `ask_user` is correct. Do not start it without authorization.

## What changed on 2026-11-20

- **Qwen3.5 planner measured.** Kernel v1 ran 26/26 cases and was retrieved with a verified
  sha256 manifest. Headline: 50.0% case success, 53.8% tool selection, 80.8% argument/parse
  validity, 0% permission violations, 51.738 s average latency, 9.377 GB peak VRAM, 0.41 GPU-h.
- **Truncation was binding.** 8/26 cases emitted exactly 1536 tokens without closing
  `</think>`; 5 of them produced no parseable plan. Two truncated cases passed only because
  the scorer extracted a draft JSON from the unfinished reasoning. The experiment README
  reports both 50.0% (frozen scorer) and 42.3% (strict finished-answer reading). The bench is
  not changed retroactively; a future scorer revision should treat an unterminated reasoning
  block as unparseable and be applied to every planner in one pass.
- **Behavioural finding.** Among completed answers, the main failure is over-escalation to
  `ask_user` (P01, P09–P12), not wrong worker choice. `insufficient_info` is the only category
  at 3/3.
- **SFT kernel hardened before any GPU spend.** The pilot is now a gate: stage D runs only if
  the pilot adapter exists, its validation loss is finite and it is not >10% above the
  pre-training loss. A run with no saved adapter no longer benchmarks the base model under an
  SFT label. Source files are hashed and checked against the pinned Hub blobs before parsing.
- **SFT provenance extended.** `dataset_manifest.json` now records each source's byte count
  and sha256; `stage_e_adapter_check.json` records per-file plus combined adapter digests;
  training and evaluation dtypes are recorded separately.

## What changed on 2026-11-19

- **LFM3 baseline completed.** Kernel v3 ran on the T4, resolved the bench dataset at
  `/kaggle/input/datasets/wataeshi/smf-bench` (bench 1.0.5, manifest sha256 `aca865f3…`),
  produced 32 step records and was retrieved with a sha256 manifest.
- **Report defect found by the first real artifact.** `tools/report.py` read `metrics.suite`
  (`specialist-v1`) as the suite kind and compared it to `specialist`, which silently emptied
  every headline table even though the failing-step appendix rendered. `suite_of()` now takes
  the kind from `config.suite` and normalises the versioned name as a fallback;
  `tests/test_report.py` now uses the real `specialist-v1` / `planner-v1` names so the bug
  cannot return. The first generated report had this defect; it was regenerated after the fix.
- **Qwen3 planner failure diagnosed.** v2 loaded the 4B model and then hit
  `AttributeError: module 'smf_kaggle' has no attribute 'Generator'`. The local v3 already
  uses `K.sb.Generator`; `tests/test_kernel_contract.py` passes for all four kernels. v3 was
  not pushed because the standing instruction for this assignment is to inspect and preserve
  the existing GPU queue, not to start new sessions.
- **Kernel log retrieval fixed for Windows.** `kaggle kernels logs` returns UTF-8 that the
  default console codec could not encode; `tools/fetch_results.py` now decodes with
  `encoding="utf-8", errors="replace"` and stores the full log as `kernel_log.txt`.
- **SFT precision defect corrected before any GPU spend.** `torch.cuda.is_bf16_supported()`
  returns True on the T4 through emulation, so the SFT driver would have loaded bf16 weights
  while TRL ran fp16 AMP. The driver now selects the load dtype with
  `including_emulation=False` (fp16), records training and evaluation dtypes separately, and
  reloads the saved adapter into a bf16 base so the baseline-vs-adapter comparison holds
  inference precision constant. The adapter-directory digest promised by the README is now
  actually computed in `stage_e_adapter_check.json`.
- **Pre-push contract extended.** `tests/test_kernel_contract.py` now also verifies that each
  metadata `id` equals the driver's `CONFIG["kernel_id"]` and that every GPU kernel mounts
  `wataeshi/smf-bench`. Both would have caught a class of silent misconfiguration.
- **Planner token caps documented honestly.** Qwen3 is capped at 2048 new tokens and Qwen3.5
  at 1536; the difference is recorded in `DECISIONS.md` D-05 as a comparability caveat rather
  than hidden.

## Assignment evidence (Phase E)

Scope: offline pipeline hardening plus a CPU dry-run of the SFT stack. No GPU training and no
planner push happened in this assignment.

### Files changed (key)

| Area | Files |
|---|---|
| Data pipeline | `src/smf_data.py` — flat xLAM → OpenAI tool canonicalisation, `_dedupe_key`, all-call `validate_call`, final-assistant target integrity, fail-closed leakage gate, full-record hashing, pinned source revisions |
| Data pipeline (V4) | `src/smf_data_v4.py` — universal canonical trajectory schema; xLAM/Hermes/Pi/Terminal/ToolBench adapters; `validate_final_target_v4`; `to_prompt_completion_v4`; `manifest_v4`; `build_v4` accepts `{name: path}` via auto-adapter selection |
| Storage | `src/smf_paths.py` — `D:`-only temp/cache/deletion policy; every local entrypoint validates its paths |
| SFT | `src/smf_sft.py` — shared collator, right padding, attention mask, prompt masking, LoRA attach, torchao repair, fixed seed |
| Provenance | `src/smf_kaggle.py` — result schema v2 (model/dataset revisions, bench version + manifest sha256, dependency versions, decoding) |
| Tools | `tools/pack_bench.py` (`--dir-mode zip` publish + sha256 manifest), `tools/fetch_results.py` (artifact manifest + UTF-8 kernel log), `tools/report.py` (results-only report; versioned suite-name fix), `tools/run_local_tests.py` (`D:` redirection), `tools/dryrun_v4.py` (CPU dry-run of the V4 data pipeline) |
| Tests | `tests/test_data.py`, `test_paths.py`, `test_sft.py`, `test_kernel_contract.py`, `test_report.py`, `test_data_v4.py`, plus the existing `test_harness.py` |
| Drivers | `experiments/**/kernel/run.py` — mount discovery, correct `K.sb.Generator` API, pinned revisions, per-case checkpoints |
| Docs | `README.md`, `PROJECT_STATUS.md`, `EXPERIMENT_LOG.md`, `BLOCKERS.md`, `DECISIONS.md`, `DATASET_REGISTRY.md`, `MODEL_REGISTRY.md`, `experiments/datasets/dataset-audit.md`, `.gitignore` |

### Actual test results

`py -3.12 tools\run_local_tests.py` - the test-file count is not restated; see
`.agents/evidence/verification.json`. The CPU
dry-run → **23/23 checks, 0 failed, 49.5 s**, bench 1.0.5, adapter reloaded into a fresh base
(8 LoRA modules). The environment repair removed torchao 0.10.0 and recorded the action.

### Dataset statistics (dry-run sample, not the training corpus)

| Item | Value |
|---|---|
| xLAM rows sampled / kept | 200 / 192 (7 invalid arguments, 1 wrong shape) |
| Hermes rows / kept | 1,893 / 1,560 |
| Hermes dropped: final turn is `tool` | 152 |
| Hermes dropped: invalid arguments | 110 |
| Hermes dropped: no calls mid-conversation / no tools | 10 / 61 |
| Duplicates removed | 671 |
| Final split | 1,017 train / 64 val |
| Token lengths (train) | p50 1,307, p95 1,978, max 2,093 |
| Source revisions | xLAM `26d14ebf…`, Hermes `dae3e1d2…` (both pinned) |

The full run uses `xlam_limit=2600` and writes its own `dataset_manifest.json`. No synthetic
data is used; both licences are declared (CC-BY-4.0, Apache-2.0).

### Sample and leakage validation

The rendered sample (`results/.../dryrun/rendered_example.txt`) uses the real LFM3 chat
template and real tool schemas. Prompt tokens are masked with `-100`; loss is computed only on
the assistant completion. The leakage scan covered **59 bench prompts and 4,605 training
texts** (560,376 n-grams, threshold 0.6): **0 exact matches, 0 over threshold**. A missing or
malformed bench directory is a hard error, and the SFT driver aborts if
`n_over_threshold > 0`.

### Storage compliance

All temp, cache, pip, Hugging Face and bytecode paths are redirected to
`D:\tmp\small-model-fleet`; the local entrypoints assert `D:` and scheduled deletions are
confined under that root. No `C:` path is written by the pipeline, no credential is stored in
the project, and `.gitignore` excludes weights, staging trees, transient logs and Kaggle CLI
state. `results/` keeps only JSON/log evidence and adapter metadata, not multi-GB weights.

### Remaining blockers

B-01 (GPU quota/authorization; no session active, 30.00 h refreshed 2026-11-28), B-03 (LFM
licence commercial threshold, product-stage only), B-04 (no text-format PC-agent corpus). The
SFT v2 cycle has numbers and a verified adapter; the V3 data-transformation experiment is
prepared offline and does not need an authorization change unless/when it is submitted.

## What is ready to run

| Experiment | Kernel | Suite | State |
|---|---|---|---|
| `planner/qwen3-4b-thinking-baseline` | `wataeshi/smf-qwen3-4b-thinking-planner` | planner-v1 | v3 ready, contract test passes, not pushed |
| `planner/qwen35-4b-baseline` | `wataeshi/smf-qwen35-4b-planner` | planner-v1 | **v1 complete**, 50.0% (13/26), truncation caveat |
| `agent-worker/lfm3-1p7b-baseline` | `wataeshi/smf-lfm3-1-7b-baseline` | specialist-v1 | **v3 complete**, numbers retrieved |
| `agent-worker/lfm3-1p7b-sft-v1` | `wataeshi/smf-lfm3-1-7b-sft-v1` | specialist-v1 | **v2 complete**, 54.5% (12/22), tie with a termination regression |
| `agent-worker/lfm3-1p7b-sft-v3` | `wataeshi/smf-lfm3-1-7b-sft-v3` | specialist-v1 | **v3 prepared, not pushed**; offline tests pass |
| `agent-worker/lfm3-1p7b-sft-v4` | `wataeshi/smf-lfm3-1-7b-sft-v4` | specialist-v1 | **v4 offline-validated, not pushed**; awaits authorization |
| `agent-worker/lfm3-1p7b-sft-v1/dryrun` | `wataeshi/smf-sft-dryrun` | none (CPU) | v7 complete |

The dry-run is not an experiment and produces no benchmark number. It exists because the GPU
job it protects is expensive and the account has 30.00 GPU-hours after the 2026-11-21 reset.

## Why the Qwen3 planner has no number

Qwen3 v1 and v2 ended in `ERROR`: v1 was a stale import of `smf_kaggle` from the old
`/kaggle/input/smf-bench` path, v2 hit
`AttributeError: module 'smf_kaggle' has no attribute 'Generator'` because the generator lives
in `smf_bench`. Both were stale-artifact failures, not model or harness failures.
`tests/test_kernel_contract.py` now validates every driver attribute a kernel uses. v3 is
fixed and passes the contract test but was not pushed; Qwen3.5 was the authorized planner and
ran first.

No GPU session is active now. At 30.00 GPU-hours and ~0.4 h for a measured Qwen3.5 planner
suite, a Qwen3 run is affordable, but it needs explicit authorization.

## Order of work from here

1. Execute the prepared SFT v4 proposal from
   `D:\tmp\small-model-fleet\phase-6-research\NEXT_EXPERIMENT_PROPOSAL.md` after explicit
   authorization. V4 combines V3’s corrected transformation with real public trajectories and
   explicit finish/recovery examples.
2. Keep the frozen suite and scorer unchanged. Compare any new adapter against the same
   baseline through `tools/report.py`; treat <10 pp on 22 cases as a tie and decide on cost,
   safety and licence.
3. Fix the `pilot_gate.reason` reporting defect before the next SFT run, and subtract pilot
   steps from the stage D budget (or reset to a pre-pilot checkpoint).
4. Optionally, with authorization, push Qwen3 v3 to complete the planner head-to-head. Any
   new planner comparison must be scored by the same frozen scorer as Qwen3.5.

## Standing constraints still in force

- Every model runs on Kaggle. The Windows host never loads weights; local Python is limited to
  parsing tests and report generation.
- No synthetic training data in this milestone; public, licence-declared datasets only.
- The held-out suites are never used for training or hyperparameter choice.
- Private notebooks and a private dataset; no credential is stored, printed or committed.
- Nothing is staged, committed or pushed to Git without explicit authorization.

