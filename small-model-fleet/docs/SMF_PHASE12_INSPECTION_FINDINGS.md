# SMF Phase 12 — inspection findings (100 accepted + 100 rejected)

Deterministic sample (seed 7, stratified across sources; rejected round-robin across
`(source, reason)`). Sample: `SMF_PHASE12_INSPECTION_SAMPLE.json`. Generator:
`py -3.12 tools/inspect_phase12_sample.py`.

**Accepted sampled (100):** `nebius/SWE-rebench-openhands-trajectories` 63, whitecircle 30,
pi_thomas 5, codex 2. **Rejected sampled (100):** all rejection reasons present.

## What inspection confirms

- Accepted records have a coherent `user` → `assistant(tool_calls)` → `tool` … → terminal
  `finish`/`assistant` structure; real observations preserved; canonical 14 tools; valid args.
- Reconstructed `fs_write` `content` equals full file + applied edit when base was provable.
- Native `finish` → `finish.summary`, not synthetic; no success after a failed shell/write.
- No quarantined source; provenance complete; group ids present.

## Rejection reasons seen in sample → why → is anything valid lost?

- **`edit_without_base_content`** — `str_replace`/`edit` without a prior full `view`/`create`
  (or bounded read / non-matching `old_str` / ambiguous). Genuinely incomplete or ambiguous
  edits; not clearly valid useful trajectories.
- **`exit_status_not_submit`** — harness recorded non-`submit` (max-iteration, timeout, loop,
  exception, `unknown`). Failed executions; correctly excluded.
- **`finish_after_failed_shell_run`** — terminal `finish` right after a failed shell. Not a
  successful completion; correctly excluded.
- **`invalid_args:bash_command` / `old_str` / `new_str` / `create_file_text` / `edit_edits` /
  `edit_path` / `read_path`** — source args that can't be made canonical-schema-valid; no
  invention. Conservative.
- **`unmapped_tool` / `unmapped_tool:*`** (`grep`, `find`, `insert`, `undo_edit`, `bash`, …) —
  no canonical tool; `think`/`task_tracker` dropped as planning-only; not added.
- **`no_request_user_input`** (codex) — not a clarification segment.
- **`last_not_assistant` / `ends_with_tool`** (pi) — no terminal assistant text.
- **`missing_observation`** — tool call without a paired tool result.
- **`missing_native_finish` / `finish_not_final` / `finish_without_summary`** — no canonical
  `finish` shape. **`final_failure_admission`** — trailing failure text.
- Event-level `unmapped_tool` (no `raw_id`) counted separately; not unit-level.
- **Pi `duplicate_rejections_suppressed`** — V5 emits record + spurious same-`raw_id`
  rejection; not double counted.

## Verdict

**No filtering rule removes valid, useful trajectories.** Filters are conservative and fail
closed; size was not inflated. Residual, honest limits:

- Codex yields **2** terminal records; `explicit_ask_user` **terminal 0** (mid-trajectory 2).
- 3 `unknown` `exit_status` OpenHands rows excluded (unverifiable).
- `static_tool_use` partition empty; no static approved source.
- `fs_move`/`fs_delete`/`proc_*`/`open_app`/`ui_click` **0 calls** in the source data (still in
  the canonical schema); `fs_move`/`fs_delete`/`proc` need **V7** human data for coverage.
- Phase 12 ≠ human-authored V7; nothing fabricated.
