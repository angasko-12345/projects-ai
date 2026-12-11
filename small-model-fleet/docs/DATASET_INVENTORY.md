# Dataset inventory

Updated **2026-11-28**. This file lists what SMF actually holds, where it is, and whether it may
be trained on. It complements `DATASET_REGISTRY.md` (the 2026-11-17 audit of two sources) and
`data/dataset_decisions.json` (the licence authority). Where this file and
`dataset_decisions.json` disagree about permission, `dataset_decisions.json` wins.

Nothing here was trained on. Nothing was moved or deleted.

## 1. Training corpora on disk

| Corpus | Path | Records | Size | Built by | Source mix | Licence status |
|---|---|---:|---:|---|---|---|
| V4 canonical | `D:\tmp\small-model-fleet\` (dry-run only; no retained corpus file) | 58,172 accepted (54,682 / 3,490) | — | `tools/dryrun_v4.py`, `src/smf_data_v4.py` | xLAM 60k sample + Hermes `func_calling` | CC-BY-4.0 + Apache-2.0, both approved |
| V5 | `D:\tmp\small-model-fleet\phase-8-v4-distillation\v5_corpus.jsonl` | 149,451 | 1,092 MiB | `tools/build_corpus_v5.py` | fable5 146,057; pi_maxdevv 3,389; pi_thomas 5 | **99.997% quarantined** |
| V6 | `D:\tmp\small-model-fleet\phase-9-v6\v6_corpus.jsonl` | 149,739 | 1,290,669,760 B | `tools/build_corpus_v6.py` (artifact on disk) | fable5 145,885; pi_maxdevv 3,849; pi_thomas 5 | **99.997% quarantined** |
| **V6 Phase 12 (approved-source rebuild)** | `D:\tmp\small-model-fleet\phase-12-approved-corpus-2026-11-29\v6_corpus.jsonl` | **15,480** (14,531 train / 949 val) | 3,851,450,135 B | `tools/build_corpus_v6.py` + `tools/verify_phase12_corpus.py` | openhands 13,663; whitecircle 1,810; pi_thomas 5; codex 2 | **100% approved sources; strictly verified** |
| V7 controlled | `small-model-fleet/data/controlled_v7/` | **0 accepted demos** | 0 B export | `tools/controlled_v7.py` | human-authored only | project-owned |

The V6 figure is not a typo. Reading every line of `v6_corpus.jsonl` gives exactly three
`source` values: `fable5` (145,885), `pi_maxdevv` (3,849) and `pi_thomas` (5). Both large
sources are `QUARANTINE` in `data/dataset_decisions.json`: fable5 for an unresolved upstream
attribution chain and a 0.05% tool-call rate, MaxDevv because its licence is `other` and it
re-packages 21 third-party datasets. **The V6 artifact on disk is therefore not trainable as it stands**, even though the V6 builder itself is written to consume OpenHands, WhiteCircle,
Pi and Codex. Either the artifact predates the builder or it was produced by the V5 path; the
manifest at that path has 11 keys and no `artifact_inventory`, so it cannot settle the question.

That caveat applies to the **old artifact at `phase-9-v6/`**, which is left untouched. The
approved-source rebuild at **`phase-12-approved-corpus-2026-11-29/`** (see section 1b) was
produced by this builder on 2026-11-30, from approved sources only, with a strictly verifiable
manifest, and is the corpus to use going forward. **The old `phase-9-v6/v6_corpus.jsonl` remains
not trainable.**

V4 is the only corpus whose sources are all approved, and it has no `finish`, no `ask_user`
and no multi-step trajectory: 57,184 of 58,172 targets are tool calls, 988 are ordinary final
answers. It is a schema prior, not an agentic corpus. The Phase 12 rebuild in section 1b is
approved **and** lifecycle-complete; it does not change what V4 is.

### 1b. Phase 12 approved-source rebuild (2026-11-30)

**Path:** `D:\tmp\small-model-fleet\phase-12-approved-corpus-2026-11-29\`
**Built by:** `py -3.12 tools/build_corpus_v6.py --sources openhands,whitecircle,codex,pi_thomas --offline --raw-dir D:\tmp\small-model-fleet\phase-12-raw --out D:\tmp\small-model-fleet\phase-12-approved-corpus-2026-11-29`
**Sources:** `src/smf_data_v6.py`, `src/smf_license.py` (Phase 10A gate, runs before any file is opened), `data/dataset_decisions.json` (licence authority).

Nothing was trained on this build. Nothing else was moved or deleted: V4/V5/V6 artifacts,
V7 floors, benchmarks, checkpoints, adapters and datasets are byte-identical to pre-build
SHA-256 baselines. The old `phase-9-v6` artifacts are untouched.

| Source | Dataset revision | Licence | Raw units | Malformed | Filtered | Rejected | Accepted |
|---|---|---|---:|---:|---:|---:|---:|
| `nebius/SWE-rebench-openhands-trajectories` | `35455389ab51bf5e2306bfd436ef72d0f98bf882` | CC-BY-4.0 `APPROVED_WITH_CONDITIONS` | 32,161 | 0 | 1,141 `exit_status_not_submit` | 17,357 | **13,663** |
| `whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces` | `0212a89e22d2ab767d1ee81e179491db511342bc` | CC-BY-4.0 `APPROVED_WITH_CONDITIONS` | 7,777 | 0 | 0 | 5,967 | **1,810** |
| `israellaguan/codex-tool-use-trajectories` | `69019b2c717fe7be8f4fab16b317e4b8bbcf831b` | MIT `APPROVED` | 437 | 0 | 435 `no_request_user_input` | 0 | **2** |
| `thomasmustier/pi-computer-use-sessions` | `8353644936ee6cf1a718aec251c250a5773fd257` | MIT `APPROVED` | 6 terminal segments | 0 | 0 | 1 | **5** |
| **total** | | | | **0** | **1,576** | **23,325** | **15,480** |

Per-source unit identity holds exactly: `raw_units = malformed + filtered + rejected_total + accepted_in_corpus`
(`rejected_total = rejected_adapter + rejected_build`; no build-stage rejections occurred here).
Rejection reasons, event-level rejections, filter reasons, input hashes, sizes and schemas are in
`v6_manifest.json` → `source_stats`, rendered in `SOURCE_FILTERING_REPORT.md`, and the raw
`v6_rejected.json`. Accounting unit differs per source and is recorded in `accounting_basis`
(`jsonl_rows` vs `terminal_segments` for Pi).

**Corpus:** 15,480 records = 14,531 train + 949 val; 24,472 rejected entries; whole-group disjoint
split (`meta.split`, seed 7, `val_ratio` 0.06); every record declares the canonical **14-tool**
interface; no terminal `finish` follows a failed shell/write; no trailing failure admission; no
malformed arguments; no extra argument keys; **0 invalid records**; 0 bench-contamination hits
(22 frozen cases); 706,557 tool calls re-validated.
Lifecycle: `explicit_finish` 13,663, `explicit_ask_user` **0** terminal (Codex `ask_user` is
mid-trajectory: `ask_user_midtrajectory` 2), `invalid_records` 0, `recovery_records` 13,787.
Partitions: `static_tool_use` is **empty** (no static source is approved); `teacher_generated`
and `preference_data` remain empty (not authorized).

**Integrity (SHA-256):** `v6_corpus.jsonl` `3f7da561b35504eeeb55b7848ce90d6a7d47dcc37240e8838fcfc8ba5a18cd80`;
`v6_train.jsonl` `fb48de8cccf0f1ac7eb455104581e17750fa4205255a58a9116cae3d353cb8ff`;
`v6_val.jsonl` `2c0b1f5a262363620891dd503e8f6ff0c2a64f3467ab0e72e22dd00068eba08a`.
Manifest carries a complete `artifacts` inventory (14 entries, size + sha256 + rows) and
`output_schema`. Reproducible bit-for-bit: a second identical build produced the same corpus hash.

**Verify:**
`py -3.12 tools/verify_phase12_corpus.py --out D:\tmp\small-model-fleet\phase-12-approved-corpus-2026-11-29`
→ `OK`, `artifacts_checked=14`. Underlying `smf_data_v6.verify_manifest_v6` re-reads and re-hashes
every artifact and cross-checks `by_source`, per-source accounting, input hashes, artifact inventory,
train/val split tags and group disjointness. Source-level rejection report:
`py -3.12 tools/report_phase12_sources.py --out <dir>`.

**Tests:** not restated here. `.agents/evidence/verification.json` (repository root) is the only
current record, and it holds no `small-model-fleet` entry yet; run
`py -3.12 tools/run_local_tests.py` for the current result. (The suite needs `pyarrow`,
`transformers`, `tokenizers` and `jinja2` in `py -3.12`; `torch` is not installed there.)
V7 floors untouched.

## 2. Raw source caches (approved, retained for offline rebuilds)

| Source | Path | Records | Size on disk | Licence | SHA-256 |
|---|---|---:|---:|---|---|
| `nebius/SWE-rebench-openhands-trajectories` | `D:\tmp\small-model-fleet\phase-9-v6\raw\openhands_resolved.jsonl` | 32,161 | ≈8.25 GB | CC-BY-4.0 (declared) | `af265d76a997e57c0c2019f71bc1a1722fc9038f4fcaf42746b1563447facaec` |
| `whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces` | `D:\tmp\small-model-fleet\phase-9-v6\raw\whitecircle_rows.jsonl` | 7,777 | ≈966 MB | CC-BY-4.0 (declared) | `cc73fc363919ae194c0afa238dc5319c1231bc385695a5adc3b40af355dd4024` |
| `thomasmustier/pi-computer-use-sessions` | `D:\tmp\small-model-fleet\phase-9-stabilization\real-cache-smoke-20261124T124324Z-9752\raw\pi_thomas\` (6 session `.jsonl` + `manifest.jsonl`; `manifest.jsonl` is not a session and is excluded); hardlinked to `D:\tmp\small-model-fleet\phase-12-raw\pi_thomas\` for the Phase 12 build | 5 usable of 6 segments | — | MIT | revision `8353644936ee6cf1a718aec251c250a5773fd257` |
| `israellaguan/codex-tool-use-trajectories` | same | 2 usable | — | MIT | revision `69019b2c…` |

`D:\tmp\small-model-fleet\phase-9-v6\whitecircle_rows.jsonl` is a 0-byte stray file next to the
real cache. It was not created by this audit and was left in place.

## 3. Frozen evaluation data (never trained on)

| Suite | Path | Size | Version |
|---|---|---:|---|
| Planner held-out | `small-model-fleet/bench/planner/` | 26 cases, 11 categories | 1.0.5 |
| Specialist held-out | `small-model-fleet/bench/specialist/` | 22 cases / 32 scored steps, 15 categories | 1.0.5 |
| Private Kaggle copy | `wataeshi/smf-bench` | manifest sha256 `aca865f3…` | 1.0.5 |

## 4. Candidate catalogue

`D:\tmp\small-model-fleet\phase-8-v4-distillation\DATASET_DISCOVERY_STATS.json` records 226
catalogued datasets from the Phase 8 discovery pass:

| Status in catalogue | Count | Meaning |
|---|---:|---|
| approved or approved-with-conditions | 106 | catalogue status only; not permission |
| research only | 3 | not for ingestion |
| rejected for licence | 0 | none was rejected at discovery time |
| unknown licence | 117 | **not usable** |

The catalogue's "approved" column is not an approval. Permission lives only in
`data/dataset_decisions.json`, which held 15 explicit dataset decisions on 2026-12-10
(the count changes as decisions are added - read the file, not this line).

## 5. Newly staged pilot data (2026-11-28)

Staging root: `D:\tmp\small-model-fleet\dataset-staging-2026-11-28\`. All files verified by
SHA-256 after download. Nothing was written to `C:` and nothing was merged into a corpus.

| Dataset | Files staged | Bytes | SHA-256 (primary file) |
|---|---|---:|---|
| `yoonholee/terminalbench-trajectories` | 2 parquet + README | 220,993,900 | `e95bc8dc9f3e1b2f…` (shard 0), `00d61614054bedcb…` (shard 1) |
| `nvidia/SWE-Hero-openhands-trajectories` | 1 of 14 parquet + `tools.json` | 151,791,408 | `5149ba06dc7bcfe2…` |
| `nvidia/Open-SWE-Traces` (v1.0, openhands/minimax, swe-rebench-v2) | 1 of 18 parquet | 206,085,165 | `4d917ba86b030b1f…` (equals the Hub LFS oid) |
| `Hcompany/trajectories` | `index.json` + 1 trajectory JSON | 5,180,561 | `c212d8dc12102570…` (trajectory) |
| `berkeley-hci/Reduced-A11y-CUA` | 1 session: metadata, 2 interaction logs, 2 desktop a11y trees, 1 web log | 67,836 | `d09005eea9f3e7dc…` (metadata) |
| `CyT1ng/cua_debugger_traj` | `train.parquet` + README | 143,127 | `343f8d6762cfcf2b…` |
| `nvidia/ProCUA-SFT` | `manifest.jsonl`, `manifest_summary.json`, README | 22,128 | `9d2af5334e23eb92…` (manifest) |

Per-dataset findings are in `DATASET_PILOT_VALIDATION.md`; raw measurements are in
`data/pilot_analysis_2026-11-28.json`.

## 6. Duplicates and near-duplicates

| Pair | Evidence | Action |
|---|---|---|
| `atmike/Computer-Use` vs `markov-ai/computer-use` | both report exactly `1,003,981,307` parquet bytes and `313` rows | treated as the same payload; the Apache-2.0 claim on the re-upload is **not** accepted while the original is CC-BY-NC-4.0 |
| `thoughtworks/agentic-coding-trajectories` vs Nebius / SWE-smith / Klear | the card states it is a re-packaging of those three | not ingested; upstream is already catalogued |
| `phase-11-v7/raw_sample/*_500.jsonl` vs `phase-9-v6/raw/*` | 500-row subsets of the retained caches | not a separate source |
| pilots vs V6 user prompts | 0 exact normalized matches in 37,686 pilot prompts vs 149,940 V6 prompts | no cross-corpus duplication |
| pilots vs xLAM queries | 0 exact normalized matches vs 57,882 queries | no cross-corpus duplication |
| Terminal-Bench shell commands vs V6 `shell_run` commands | 9 exact matches among 724,808 commands of ≥6 words (`git log --oneline …` variants) | generic idioms, not copied trajectories |

## 7. What this inventory does not cover

- `xlangai/AgentNet`: the available sample files in the prior audit are Git-LFS pointers
  (18 MB metadata, 282 MB ubuntu), so no row was read. The card and licence are real; the
  content is screenshot-based.
- `nvidia/ProCUA-SFT`: 853 GB across 50 `tar.zst` shards. Only the manifest was read.
- `m-a-p/TerminalTraj` and `Contextbench/Tracebench`: not downloaded. Both declare no licence.
- `nvidia/Open-SWE-Traces` v2.0: 97.9 GB total, 489,109 rows; one v1.0 shard was read.
- `MaxDevv/real-pi-coding-agent-traces-sessions`: retained on disk from an earlier phase but
  still `QUARANTINE`; not counted as usable.

## 8. `dataset_decisions.json`: contradictory `ingested` / `ingested_by` fields (unresolved)

Two entries have `"ingested": false` together with a non-empty `ingested_by` list:
`MaxDevv/real-pi-coding-agent-traces-sessions` and `Nexlab/fable5-agentic-coding-sft` (both
`QUARANTINE`, both listing `tools/build_corpus_v5.py` and `tools/build_corpus_v6.py`). These two
sources are 99.997% of the V5/V6 artifacts on disk (section 1), so the history in `ingested_by`
is real even though `ingested` is false.

Neither the JSON schema nor the policy defines the two fields, so there are two possible
meanings and this inventory cannot decide between them:

1. `ingested` = "admitted to the **current approved** corpus" (false because both sources are
   now quarantined), and `ingested_by` = "builders that have **historically read** it".
2. `ingested` = "ever read by a builder" (in which case the `false` values are stale or wrong),
   with `ingested_by` as the supporting evidence.

A related sign that `ingested_by` is not a strict "current corpus" field: `thomasmustier/pi-for-excel-sessions`
is `"ingested": true` with `ingested_by: ["catalog-only"]`, which is not a builder at all.

**Needs a decision:** define both fields in the schema/policy (or rename them), then correct the
entries. Until then, a machine consumer should treat `ingested_by` as history and `ingested` as
the current-corpus flag - that is reading 1 - and must not conclude the sources were never used.
