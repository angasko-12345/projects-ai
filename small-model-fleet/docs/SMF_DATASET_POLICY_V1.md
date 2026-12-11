# SMF Dataset Policy V1

**Frozen 2026-11-30. Amended 2026-12-10:** SWE-Hero synthetic share 10% → **14%** (decision
D2); **15% remains the hard schema maximum**. The `build_sft_mix_v1.py` SWE-Hero sampling
target (10%) is unchanged - it is a sampling target, not the cap. The synthetic cap is
`tools/build_corpus_phase12.py --synthetic-cap` (default 0.14, allowed range 0-0.15).

Governs which datasets may enter SMF SFT. Permission lives in
`data/dataset_decisions.json`; that file is authoritative. `docs/DATASET_INVENTORY.md` and
`docs/PROJECT_STATUS.md` describe; `dataset_decisions.json` decides.

## 1. Source policy — the primary SFT mixture uses exactly these sources

| Source | Dataset id | Target share | Revision | Licence | Rules |
|---|---|---:|---|---|---|
| **OpenHands** | `nebius/SWE-rebench-openhands-trajectories` | **35%** | `35455389ab51bf5e2306bfd436ef72d0f98bf882` | CC-BY-4.0 | Phase 12 approved records only |
| **WhiteCircle** | `whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces` | **20%** | `0212a89e22d2ab767d1ee81e179491db511342bc` | CC-BY-4.0 | Phase 12 approved successful records only |
| **Open-SWE-Traces** | `nvidia/Open-SWE-Traces` | **35%** | `4fa4c2ae9afc6b397bc50391d43450c79993c138` | see `dataset_decisions.json` (`APPROVED_WITH_CONDITIONS`) | `resolved == 1` only; reject finish targets from unsuccessful runs; preserve actual tool observations |
| **SWE-Hero** | `nvidia/SWE-Hero-openhands-trajectories` | **≤14%** | `150bc119e52c647216fce285fd801f16b6fd745b` | see `dataset_decisions.json` (`APPROVED_WITH_CONDITIONS`) | non-empty `model_patch`; reject final error observations; cap at 14% (15% is the hard schema maximum); **teacher-instructed finish is not independently verified success** |

Do not add sources. Do not expand dataset search unless a specific gap cannot be addressed with
these. Pinned revisions, licences, evidence and raw-file SHA-256 are preserved; attribution and
provenance (`source`, `revision`, `license`, `license_decision`, `meta.source_type`,
`meta.raw_id`, `meta.record_uid`, `meta.group_id`, `meta.verified_success`, `meta.synthetic`,
`meta.label_source`, `meta.upstream_*`) are carried through.

**Pi-thomas and Codex remain archived** (approved, present in Phase 12) but receive **no dedicated
sampling quota** in the primary mixture.

## 2. Excluded from the first primary SFT mixture

- **Terminal-Bench** — incomplete/pointer observations + benchmark overlap risk; retain for separate recovery analysis.
- **Reduced-A11y-CUA** — `NOT_INGESTED`; defer until observation/action mapping is validated.
- **Holo4, AgentNet, ProCUA** — screenshot-based; unsuitable for the current text-only worker.
- **CyTng CUA Debugger** — evaluation and error analysis only.
- **TerminalTraj, Tracebench** — no declared licence.
- **atmike, markov-ai** — see duplicate/licence audit.
- **MaxDevv, fable5, and other quarantined sources.**
- **Lego-X/Terminal-Lego-15k** — `NOT_INGESTED`.
- Any catalogued-but-not-approved source. Catalogue "approved" is not permission.

Do not reconsider without concrete new evidence.

## 3. Hard rules (fail-closed; cannot be weakened)

The **Phase 10A licence gate** (`smf_license.assert_trainable`) runs before any file opens.
No explicit `APPROVED`/`APPROVED_WITH_CONDITIONS` decision → no ingestion. `QUARANTINE` /
`NOT_INGESTED` → no ingestion. Unknown/`other` licence → no ingestion. No pinned revision → no
ingestion. No evidence → no ingestion. Fixture decisions refused in production. No hardcoded
licence bypass (tested).

## 4. Canonical interface — never invented

Every record declares exactly the **canonical 14 tools**: `fs_list`, `fs_read`, `fs_write`,
`fs_move`, `fs_delete`, `proc_list`, `proc_kill`, `shell_run`, `open_app`, `screenshot`,
`ui_click`, `ui_type`, `finish`, `ask_user`. Strict JSON-schema validation; required keys;
correct types; **no extra keys**; no malformed arguments; no `__malformed__` carrier. `think`,
`TodoWrite`, `task_tracker`, `update_plan`, `request_user_input`, `insert`, `undo_edit`, `grep`
→ **not** canonical; calls with unmappable tools are rejected, not invented. `str_replace`-style
edits require a prior full read to reconstruct full file content (`edit_without_base_content`
otherwise).

## 5. Mandatory trajectory filters

- **OpenHands** (`adapt_openhands_completion`): `resolved == 1` **and** `exit_status == "submit"`;
  exactly one native `finish`, final; no `finish` after a failed `shell_run`/`fs_write`; no
  trailing failure admission; no malformed args. Preserve Phase 12 filters; reject failed
  executions represented as successful completion. `think`/`task_tracker` dropped.
- **WhiteCircle** (`adapt_whitecircle_openai`): successful-trace selection; messages parse;
  mapping valid; edit has base; record ends with assistant text; **no trailing tool call**; no
  trailing failure admission. **No recovery inference from success-only data.**
- **Open-SWE-Traces** (`adapt_open_swe`): **`resolved == 1` only**; no `finish` from unsuccessful
  runs; canonical mapping; `think` dropped; real observations preserved; `edit_without_base_content`
  rejected. Sample across available `nvidia/Open-SWE-Traces` subsets. (`adapt_open_swe` maps the
  OpenHands tool schema; `sweagent`/`minisweagent`/`claudecode`/`opencode` shards using `bash`
  etc. are not ingestible without a separate adapter — not silently mapped.)
- **SWE-Hero** (`adapt_swe_hero`): non-empty `model_patch`; no final error observation; cap 14%
  (hard schema maximum 15%);
  `meta.synthetic` preserved; `verified_success` reported; teacher-instructed finish not counted
  as independently verified; `source_type=swe_hero_openhands_synthetic_v1`.
- **Every source**: accepted / filtered / malformed / rejected reported separately; nothing
  duplicated or fabricated to reach a target; use fewer + report actual counts.

## 6. Filtering rules in use (examples; full list in `v6_manifest.json.source_stats[*].filtering_rules`)

`resolved_not_1`, `exit_status_not_submit`, `no_request_user_input`,
`malformed_session_line`, `bad_messages`, `malformed_row`, `malformed_arguments`, `invalid_args`,
`invalid_args:*`, `unknown`/`unmapped_tool`, `unmapped_tool:*`, `edit_without_base_content`,
`missing_observation`, `missing_native_finish`, `finish_not_final`, `finish_without_summary`,
`finish_after_failed_shell_run`, `finish_after_failed_fs_write`, `final_failure_admission`,
`ends_with_tool`, `last_not_assistant`, `orphan_*`, `empty_target`, `duplicate_trajectory`,
`duplicate_record_uid`, `near_duplicate`, `lifecycle_validation_failed`, `non-empty model_patch`
required, `final observation not error`, `resolved == 1`, `non-message event lines filtered`,
`manifest.jsonl` excluded, `partition static_tool_use` empty, `teacher_generated`/`preference_data`
empty.

## 7. Split / windowing / loss

- Canonical `V6`/`V8` records. **Whole-group** train/val split; groups completely disjoint across
  **all sources**; deterministic seed; `meta.split`; `meta.partitions`. Preserve source ids and
  task/session ids. **Remove exact + near duplicates** across sources. Keep related tasks together.
- Existing **`tail_v1` windowing** (`smf_data_v7.window_record_v7`). **2048 prompt / 512 completion
  tokens**, `max_total=2560`, `native_sft` finish policy, real observations preserved, example
  caps. Oversized first user rejected, never truncated. Per-target loss recorded.
- **Completion-only loss** (prompt masked `-100`; supervised completion; EOS appended; input/label
  lengths agree). Canonical tools. Nothing invented.

## 8. Frozen / never modified

Frozen benchmark cases + scorer; `docs` baseline; V7 floors + acceptance rules; V4/V5/V6/V7
artifacts; `data/controlled_v7/`; original model + any checkpoint; adapters; optimizer states;
existing datasets; Phase 12 (`D:\tmp\small-model-fleet\phase-12-approved-corpus-2026-11-29`).
No training launched without explicit approval. No GPU quota used without approval. No human
demonstrations/reviewer identities/labels fabricated.

## 9. V7 controlled data (separate; `smf_data_v7` + V7 Studio)

V7 Studio working. Not counted as SFT Mix V1 sources. `docs/SMF_V7_DATA_GAPS.md`. **V7 floors
unchanged.**
