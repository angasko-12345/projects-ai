# Dataset conversion report

Date **2026-11-29**. Phase 12 covers the approved public agentic sources that
can be converted faithfully into the SMF 14-tool schema. The machine-readable
evidence is in `D:/tmp/small-model-fleet/phase-12-approved-corpus-2026-11-29/corpus-phase12-c/`:
`v8_conversion_stats.json`, `v8_rejected.json`, `v8_manifest.json`, and
`v8_input_inventory.json`.

This report separates verified facts, measured counts, and limitations. The
build is offline and does not train or download.

## Sources and decisions

Every source below has a pinned revision, an explicit decision in
`data/dataset_decisions.json`, and a matching catalogue row in
`data/catalog_supplement.json`. The approval is conditional and is not a legal
opinion.

| Source | Revision | Licence | Decision | Intended use |
| --- | --- | --- | --- | --- |
| `nebius/SWE-rebench-openhands-trajectories` | `35455389ab51bf5e2306bfd436ef72d0f98bf882` | CC-BY-4.0 | APPROVED_WITH_CONDITIONS | real OpenHands finish and shell/editor work |
| `whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces` | `0212a89e22d2ab767d1ee81e179491db511342bc` | CC-BY-4.0 | APPROVED_WITH_CONDITIONS | real Pi-style tool loops |
| `israellaguan/codex-tool-use-trajectories` | `69019b2c717fe7be8f4fab16b317e4b8bbcf831b` | MIT | APPROVED | native `ask_user` |
| `thomasmustier/pi-computer-use-sessions` | `8353644936ee6cf1a718aec251c250a5773fd257` | MIT | APPROVED | native screenshot and UI actions |
| `nvidia/Open-SWE-Traces` | `4fa4c2ae9afc6b397bc50391d43450c79993c138` | CC-BY-4.0 | APPROVED_WITH_CONDITIONS | multi-scaffold trajectories, `resolved == 1` only |
| `nvidia/SWE-Hero-openhands-trajectories` | `150bc119e52c647216fce285fd801f16b6fd745b` | CC-BY-4.0 | APPROVED_WITH_CONDITIONS | capped synthetic teacher trajectories |
| `yoonholee/terminalbench-trajectories` | `04e8940f5b6736a7ce8d22224fe2f2af74163ed2` | Apache-2.0 | APPROVED_WITH_CONDITIONS | action and recovery only |
| `berkeley-hci/Reduced-A11y-CUA` | `26ee1103f74436cb7051543ba65d0c57902c0eb6` | CC-BY-4.0 | NOT_INGESTED | audit only; emits zero records |

## Measured adapter results

These counts come from the full adapter pass, before the session caps. A record
can still yield zero windows, which is why the corpus counts are lower.

| Source | Raw rows | Accepted records | Rejected | Main filter or rejection |
| --- | ---: | ---: | ---: | --- |
| OpenHands | 32,161 | 13,663 | 18,498 | `exit_status != submit`, `resolved != 1`, or missing observation |
| WhiteCircle | 7,777 | 1,810 | 5,967 | final target or edit without base content |
| Open-SWE | 2,500 | 120 | 733 | `resolved != 1` (733) and `edit_without_base_content` |
| SWE-Hero | 2,500 | 598 | 1,861 | `edit_without_base_content`, final error observation, empty patch |
| Terminal-Bench | 52,104 | 178 | 0 | no parsable steps, no task instruction, fewer than two actions, task trial cap |
| Pi-thomas | 62 rows / 17 units | 5 | 12 | `ends_with_tool`, `last_not_assistant`, `unmapped_tool` |
| Codex | 437 | 2 | 0 | only two rows contain `request_user_input` |

Accepted records are not the same as usable examples. The V7 `tail_v1` window
then drops targets whose prompt cannot fit 2,048 tokens or whose completion
cannot fit 512. The exact per-source window counts are in
`v8_manifest.json::sources[*].examples` and `v8_conversion_stats.json`.

## Adapter rules

### Open-SWE

- Only `resolved == 1` rows reach the OpenHands-shaped projection.
- `finish` calls in unresolved rows are counted but never emitted as training
  targets. The pilot had 1,647 such calls.
- `think` is not a canonical tool. It is dropped and counted.
- A `str_replace_editor` edit is emitted only when the prior `view` supplied
  full base content. A diff without base content is rejected as
  `edit_without_base_content`; the adapter never invents the missing file.
- Tool observations lose `tool_call_id` in the source. The adapter repairs the
  pairing by order, which is the only relationship the source provides. This is
  a structural repair, not an invented observation.

### SWE-Hero

- A row needs a non-empty `model_patch`.
- A final error observation rejects the row.
- `verified_success` is true only when the observation before `finish` carries
  an explicit success signal. The dataset's 100% finish rate is not a success
  distribution.
- Every record is marked `synthetic: true` and is capped at 14% of examples.
- The measured window yield is very low because the system prompt, tool schema,
  and issue statement already exceed 2,048 tokens for most rows.

### Terminal-Bench

- Only steps with a real user instruction are considered. `$xx` and warmup
  messages are not instructions.
- `$xx` observations are never emitted as tool output.
- Calls whose own observation is a pointer are dropped. The final kept call may
  have its observation omitted and is tagged `action_only`.
- Completion calls and completion shell commands are dropped.
- At most two trials per `task_name` are accepted; `task_name` is the split
  group, not `trial_id`.
- Terminal-Bench is itself an evaluation benchmark. This source must not be
  used if any local evaluation includes Terminal-Bench.

### A11y-CUA

The staged Windows session contains `key_press` events and accessibility trees,
but no screenshot and no tool-call protocol. The adapter records every event
type and refuses to emit a record. A key event is not `ui_type`; an
accessibility tree is not a screenshot. The audit is in
`v8_conversion_stats.json::a11y_cua_audit`.

## Dropped actions and rejections

`v8_rejected.json` contains every rejected record and window with a reason. The
manifest also carries per-source reason counters. The main measured reasons are:

- `edit_without_base_content`: the source supplies old and new snippets but not
  the file content needed to reconstruct a full `fs_write`.
- `missing_observation`: a non-terminal call has no result.
- `finish_not_verified_success`: a native finish could not be tied to a verified
  successful run.
- `context_too_long` / `newest_context_too_long`: the prompt cannot fit 2,048
  tokens after `tail_v1` keeps the newest whole units.
- `first_user_too_long`: the issue statement alone exceeds the prompt budget.
- `unmapped_tool`: planning, grep, browser, or other tools with no canonical
  equivalent.

Dropping these is intentional. Forcing a mapping would teach invented file
content, false observations, or a planning tool that the worker does not have.

## Limitations

- Open-SWE and SWE-Hero are projected through the OpenHands adapter. That keeps
  one editor reconstruction path, but it also inherits its strict base-content
  requirement.
- Terminal-Bench observations are display summaries, not full tool output. The
  action-only examples teach command selection and recovery, not observation
  reading.
- A11y-CUA contributes zero records in this phase.
- The staged Open-SWE and SWE-Hero caches are one shard each, not the full
  datasets. The accepted counts are therefore a measured pilot, not the maximum
  available from the upstream repositories.
- The decisions are conditional engineering approvals. Upstream rights for
  SWE-rebench tasks, scaffold terms, and synthetic teacher output are not
  independently verified.
