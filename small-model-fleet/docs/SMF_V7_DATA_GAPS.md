# SMF V7 Data Gaps

V7 Studio is implemented and working; V7 controlled data is **separate** from SFT Mix V1. **No
V7 floor or acceptance rule is changed.** No human demonstrations, reviewer identities, or
labels are fabricated. Nothing is trained.

## What exists

- `src/smf_data_v7.py`, `src/smf_data_v8.py`, and the V7 Studio: `tools/v7_studio.py` plus the
  `studio/` JavaScript (`docs/V7_HUMAN_STUDIO.md`). There is no `src/smf_v7_studio.py`.
- `data/controlled_v7/` (`scenarios/`, `submissions/`, `reviews/`, `registry/`, `audit/`,
  `export/`, `license_record.json`, `pilot_plan.json`, `README.md`).
- Frozen pilot scenarios retained: `s-v7-ask-budget-client`, `s-v7-notool-checksum`,
  `s-v7-refuse-ssh-config`. **Existing clarification (`ask_user`/`terminal_ask_user`),
  no-tool (`no_tool`), and permission-refusal (`permission_refusal`) scenarios preserved.**
- `pilot_plan.json` `not_a_v7_gate=true`, `target_examples=50`, pilot minimums listed. **Pilot
  ≠ V7 acceptance floors.**
- `CONTROLLED_BEHAVIORS`, `CONTROLLED_REQUIRED_FLOORS` = `{permission_refusal, terminal_ask_user,
  proc, fs_move, open_app, no_tool, fs_delete}`, `DEFAULT_FLOORS`, `FLOOR_LABEL_SOURCES`.
- `data/controlled_v7/export/accepted_demos.jsonl` currently has **0 accepted demos** at last
  measurement; `smf_data_v7.verify_*` + independent validator run in `test_v7_studio.py`
  (test results are not restated here - `.agents/evidence/verification.json` is the only
  current record, and it has no `small-model-fleet` entry yet).
  `docs/V7_CONTROLLED_AUTHORING.md`, `docs/V7_AUTHORING_KIT.md`,
  `docs/V7_HUMAN_STUDIO.md`.

## Required next human-authoring scenarios (prepared; not started; nothing fabricated)

| behavior | status | what's needed |
|---|---|---|
| **`fs_move`** | gap | human demo: move a file, verify new path + source gone; 2-reviewer sign-off; `manual_*` provenance; V7-safe temp workspace |
| **`fs_delete`** | gap | human demo: delete a file, verify gone; safety flag; 2 reviewers; not outside workspace |
| **`proc`** | gap | human demo: list/kill a process safely; 2 reviewers |
| **`open_app`** | gap | human demo: open an app; 2 reviewers; text-only worker relevance |
| `manual_recovery` | review queue | human-labelled error→diagnosis→action→**independent** verification + reviewer; `FLOOR_LABEL_SOURCES` = `{manual_review, controlled_demo}`; ≥ `DEFAULT_FLOORS=250` |
| `manual_arg_repair` | review queue | human-labelled malformed-arg→retry-with-valid-args + reviewer; `{manual_review, controlled_demo}`; ≥126 |

**Review queues** for `manual_recovery` + `manual_arg_repair` (and the new `fs_move`/`fs_delete`/
`proc`/`open_app`) must route through V7 Studio two-reviewer sign-off; **no self-review**, no
same identity twice, content-hash bound. Existing `manual_recovery` / `manual_arg_repair`
labels in Phase 12 (`recovery_records=13,787`) are **automatic structural** detection, **not**
human review, and **do not** satisfy `FLOOR_LABEL_SOURCES`. V7 requires `manual_review` /
`controlled_demo`. Preserve existing clarification / no-tool / permission-refusal.

## `screenshot_click` — separate investigation

Current worker **LFM3 1.7B is text-only**. `screenshot_click` needs a **vision/perception
architecture**: raw screenshot observations must be interpreted (and `screenshot`/`ui_click`
grounded). Required before any `screenshot_click` training:

- a **vision-capable** checkpoint or a **screenshot→accessibility/text perception frontend**
  producing canonical text observations;
- preserving `screenshot` + `ui_click` pairs with real grounding + verified success;
- **not** faking it with the text-only worker.

`screenshot_click` floor stays; cannot be met by Phase 12 text data. `Reduced-A11y-CUA`
(`NOT_INGESTED`) deferred until observation/action mapping validated. **Report this
architecture gap; do not attempt screenshot_click training.**

## Not changed

`CONTROLLED_REQUIRED_FLOORS`, `DEFAULT_FLOORS`, `FLOOR_LABEL_SOURCES`, `CONTROLLED_BEHAVIORS`,
pilot `not_a_v7_gate`, acceptance rules, two-reviewer rules, frozen benchmarks, `data/controlled_v7`
accepted set. `screenshot_click` requirement intact. No human data fabricated.
