# SMF Phase 12 Quality Audit

Audit of `D:\tmp\small-model-fleet\phase-12-approved-corpus-2026-11-29\`.
**Verdict for this artifact: the Phase 12 corpus is internally valid and strictly verified.**
Readiness for SFT additionally requires tokenizer checks + trainer dry-run + baseline benchmarks +
a chosen full-precision base checkpoint; see `SMF_TRAINING_PREFLIGHT.md`.

## 1. Corpus & manifest verification (re-run, passed)

```
py -3.12 tools/verify_phase12_corpus.py --out <dir>      → OK, artifacts=14, calls=706,557
smf_data_v6.verify_manifest_v6(<dir>)                    → ok=True, errors=[]
```
Re-hashes + re-sizes every artifact; checks `n_train+n_val==n_records`; `by_source` vs corpus's
own `source` counter; per-source accounting; input hashes; artifact inventory; `meta.split`;
group disjointness. **Corpus sha256** `3f7da561b35504eeeb55b7848ce90d6a7d47dcc37240e8838fcfc8ba5a18cd80`.
Reproducible: identical second build → identical hash. `docs/DATASET_INVENTORY.md` §1b.

## 2. Exact source counts

**15,480 records = 14,531 train + 949 val; 24,472 rejected entries.**

| source | revision | licence | raw units | malformed | filtered | rejected | accepted |
|---|---|---|---:|---:|---:|---:|---:|
| `nebius/SWE-rebench-openhands-trajectories` | `35455389…` | CC-BY-4.0 `APPROVED_WITH_CONDITIONS` | 32,161 | 0 | 1,141 `exit_status_not_submit` | 17,357 | **13,663** |
| `whitecircle/…` | `0212a89e…` | CC-BY-4.0 `APPROVED_WITH_CONDITIONS` | 7,777 | 0 | 0 | 5,967 | **1,810** |
| `israellaguan/codex-tool-use-trajectories` | `69019b2c…` | MIT `APPROVED` | 437 | 0 | 435 `no_request_user_input` | 0 | **2** |
| `pi_thomas` | `83536449…` | MIT `APPROVED` | 6 segments | 0 | 0 | 1 | **5** |

Unit identity `raw_units = malformed + filtered + rejected_total + accepted_in_corpus`;
`rejected_total = rejected_adapter + rejected_build` (build = dedupe + lifecycle + missing uid;
none here); `sum(filter_reasons)=filtered`; `sum(reject_reasons)=rejected_adapter`;
`accepted_by_adapter = accepted_in_corpus + rejected_build`. `accounting_basis` = `jsonl_rows`
or `terminal_segments`. `malformed=0`. Per-source + per-reason counts in
`v6_manifest.json.source_stats`, `v6_stats.json`, `SOURCE_FILTERING_REPORT.md`, `v6_rejected.json`.
Rejection reasons observed: `edit_without_base_content`, `exit_status_not_submit`,
`unmapped_tool*`, `invalid_args*`, `no_request_user_input`, `last_not_assistant`,
`finish_after_failed_shell_run`, `missing_observation`, `final_failure_admission`, `ends_with_tool`.
`duplicate_rejections_suppressed=5` (Pi). Event-level rejections `unmapped_tool` recorded
separately; not unit-level. **No quarantined source.**

## 3. Per-source train/validation counts (Phase 12 native split, seed 7, val 0.06)

Exact per-source train/val breakdown is in `v6_stats.json` + `verify` output; `meta.split`.
(`SMF SFT Mix V1` re-samples to its own per-source targets — see `SMF_SFT_MIX_V1_REPORT.md`.)

## 4. Per-tool counts (canonical 14)

706,557 calls validated. From strict re-scan of the built corpus:

| tool | calls | | tool | calls |
|---|---:|---|---|---:|
| shell_run | 387,231 | | fs_read | 150,966 |
| fs_write | 118,438 | | fs_list | 36,247 |
| finish | 13,663 | | screenshot | 6 |
| ask_user | 2 | | ui_type | 4 |
| fs_move / fs_delete / proc_list / proc_kill / open_app / ui_click | **0** | | (tool matrix in `v6_manifest` `tool_matrix`) | |

Every record declares the full 14-tool list; `smf_data_v4.validate_call` + `strict_call_problems`
re-checked. `static_tool_use` partition empty; `teacher_generated`/`preference_data` empty.

## 5. Lifecycle

`explicit_finish=13,663`, `finish_terminal=13,663`, `finish_midtrajectory=0`, `invalid_records=0`,
`explicit_finish_valid=13,663`, `ordinary_final=1,611`, `finish_like=206`, `multi_step=…`,
**`explicit_ask_user=0` terminal**, `ask_user_midtrajectory=2` (Codex), `ask_user_terminal=0`.
`recovery_records=13,787`, `recovery_candidates=14,000`, `recovery_unverified=213`.
No synthetic labels. **Nothing failed is labelled successful.**

## 6. Group separation

Whole-group (`meta.group_id`, repo/task/cwd/instance) split; train/val **groups disjoint**;
no shared user text across splits; deterministic; `meta.split` present; `record_uid` unique;
no duplicate `source/raw_id`. Checked.

## 7. Duplicate rates

`dedupe_v6` removes exact trajectory duplicates + duplicate `record_uid`. Separately, duplicate
audit in `docs/DATASET_INVENTORY.md` §6. `rejected` counts `duplicate_trajectory` /
`duplicate_record_uid`. Near-duplicate removal applied in Mix V1 (see its report).

## 8. Failed-run completion filtering

OpenHands `resolved==1` **+** `exit_status=="submit"` + final single `finish` + no `finish` after
failed shell/write + no trailing admission → **1,141 filtered `exit_status_not_submit`**,
**103 `finish_after_failed_shell_run` rejected** (OpenHands), **1 `finish_after_failed_shell_run`**
(SWE-Hero in V8). `resolved_not_1` rejected. Not inferred recovery from success-only sources.

## 9. Strict canonical 14-tool argument validation

Every call: known tool; required keys; correct JSON types; **no extra keys**; no `__malformed__`;
non-object args rejected. `smf_data.validate_call` + `V6.strict_call_problems`. `think`,
`task_tracker`, `TodoWrite`, `update_plan`, `request_user_input`, `insert`, `undo_edit` not
canonical → rejected. `edit`/`str_replace` require full-file reconstruction.

## 10. Artifact SHA-256

`v6_manifest.json.artifacts` (14 entries: `bytes`, `sha256`, `rows`); `integrity`
(`corpus_sha256`, `train_sha256`, `val_sha256`, `partitions_sha256`); per-input `sha256`
(size, rows, name); raw source hashes verified against `docs/DATASET_INVENTORY.md`. 

## 11. Independent inspection

**100 accepted + 100 rejected sampled across sources and rejection reasons.** See
`SMF_PHASE12_INSPECTION_SAMPLE.json` + `SMF_PHASE12_INSPECTION_FINDINGS.md` (deterministic
seed). Findings: filters are conservative; **no rule removes clearly valid useful trajectories**
in a way that harms quality; the dominant rejection `edit_without_base_content` (reconstructing
full file content for canonical `fs_write`) removes genuinely incomplete/ambiguous edits, not
valid ones; `exit_status_not_submit` removes failed executions; `no_request_user_input` removes
non-clarification Codex rows; nothing was loosened to increase size. Residual notes: Codex yields
only 2 terminal records; `explicit_ask_user` terminal count 0 (mid-trajectory 2); `unknown`
harness `exit_status` rows excluded (3); `pi_thomas` 1 `last_not_assistant`; `static_tool_use`
empty. No `transformers`-style hidden relabelling.

## 12. Frozen / unmodified

V4/V5/V6 artifacts, V7, benchmarks, scorer, adapters, optimizer states, datasets, original model
— byte-identical (SHA-256 baseline). No training. No V7 changes. No human-data fabrication.

