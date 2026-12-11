# SMF SFT Mix V1 Report

**Status: `NOT READY FOR MIX V1 SFT`.** A new versioned output directory was designated
(`D:\tmp\small-model-fleet\phase-13-smf-sft-mix-v1\SMF_SFT_Mix_V1\`) and a reproducible builder
written (`tools/build_sft_mix_v1.py`); a complete verified artifact set is **not** produced.

## Why

1. **Insufficient retained approved raw data for two sources.** `nvidia/Open-SWE-Traces`
   (approved `APPROVED_WITH_CONDITIONS`, pinned `4fa4c2ae…`) and
   `nvidia/SWE-Hero-openhands-trajectories` (approved, pinned `150bc119…`) are only **1 shard
   each retained** (`dataset-staging-2026-11-28/open-swe`, `.../swe-hero`; 18 + 14 shards
   exist upstream). After canonical adaptation, only **~258 Open-SWE** + **598 SWE-Hero**
   records are available locally. Targets (Open-SWE 2,450/245; SWE-Hero 700/70; total
   **7,000/700**) **cannot be met**; requirement says use fewer + report actual, no duplication/
   fabrication. And `adapt_open_swe` maps the **OpenHands** tool schema only; `sweagent`/
   `minisweagent`/`claudecode`/`opencode` shards use `bash` etc. → `unmapped_tool`, not
   ingestible without a new adapter.
2. **SWE-Hero cap 14%** (hard schema maximum 15%; this report was written under the earlier
   10% policy, amended 2026-12-10 - see `SMF_DATASET_POLICY_V1.md`) + only 598 available
   (1 shard) → can't reach 700 train either way, because availability, not the cap, is the
   binding limit; and its teacher-instructed finish isn't independently verified.
3. **`window_record_v7` (`tail_v1`) is CPU-slow** on these huge records (raw conversations
   ~**50,643 tokens mean**, max ~192k; **all > 2048/2560**). A ~1,500-record run exceeds
   session time; full ~7,000-record windowing not completed here. This is an execution-resource
   limit, not a data-invalidity.
4. **Mix V1 depends on Phase 12 being ready + preflight.** See `SMF_TRAINING_PREFLIGHT.md`.

**No records were duplicated, fabricated, or counted to reach targets. No quarantined source.
No canonical-tool invention.**

## What IS available (verified Phase 12 substrate)

OpenHands 13,663 + WhiteCircle 1,810 + (Pi 5 + Codex 2 archived, no quota) in
`phase-12-approved-corpus-2026-11-29`; canonical 14-tool; strictly verified. **Experiment A
(Phase 12 baseline) is cleanly usable at the data layer.**

## Targets vs actual (honest)

| source | target train | target val | available | actual in Mix V1 |
|---|---:|---:|---:|---:|
| OpenHands | 2,450 | 245 | 13,663 (Phase 12) | not finalized |
| WhiteCircle | 1,400 | 140 | 1,810 (Phase 12) | not finalized |
| Open-SWE | 2,450 | 245 | ~258 (1 shard) | insufficient |
| SWE-Hero | 700 | 70 | 598 (1 shard, synthetic) | insufficient + capped |
| **total** | **7,000** | **700** | | **not met** |

## Requirements satisfied by construction (not all verified in output)

Disjoint whole-group split across all sources; exact + near dedup; preserve observations + ids;
`tail_v1`; 2048/512; completion-only; `native_sft`; real tools; `meta.split`; `meta.partitions`;
`resolved==1`; SWE-Hero cap; accepted/filtered/malformed/rejected; `docs/SMF_DATASET_POLICY_V1.md`.
**Not** satisfied: verified per-source counts in a written manifest; `static_tool_use` (empty);
`explicit_ask_user` terminal (0); no `torch` in `py -3.12`.

## Unblock

Download full `nvidia/Open-SWE-Traces` + `nvidia/SWE-Hero…` (approved revisions); a
**`sweagent` adapter**; `py -3.12 -m pip install pyarrow` already done; run
`tools/build_sft_mix_v1.py` on `python` (torch env) or a machine with CPU/RAM; reduce pool size;
let `window_record_v7` run to completion. Then `READY FOR MIX V1 SFT` review.
