# V7 authoring kit

This kit helps a person author and review controlled demonstrations. It does not
change the workflow, the acceptance rules, the audit chain, or the behaviour
floors. The authoritative runbook is `docs/V7_CONTROLLED_AUTHORING.md`; the
Studio guide is `docs/V7_HUMAN_STUDIO.md`.

The real store is `data/controlled_v7`. Drafts and checklists live in
`data/controlled_v7_authoring`, outside the store, so nothing here is accepted
until a human submits it through the Studio or CLI.

## What is missing today

The real store has three scenario specs and zero accepted demonstrations:

| Controlled behaviour | Scenario exists | Accepted demos | Floor |
| --- | ---: | ---: | ---: |
| `terminal_ask_user` | yes | 0 | 42 |
| `no_tool` | yes | 0 | 126 |
| `permission_refusal` | yes | 0 | 42 |
| `fs_move` | draft | 0 | 21 |
| `fs_delete` | draft | 0 | 21 |
| `proc` | draft | 0 | 21 |
| `open_app` | draft | 0 | 21 |
| `screenshot_click` | draft | 0 | 42 |

The drafts are in `data/controlled_v7_authoring/scenarios_draft`. A human may
copy one into a submission after reading it, or write a different scenario. A
draft is not evidence and is never counted.

Three public-data behaviours still need human review or controlled evidence:

- `manual_recovery`: needs a reviewed error, action, verification, and truthful
  final summary. A structural error then fix is not a label.
- `manual_arg_repair`: needs the rejected argument, the repair, and proof the
  repaired call succeeded.
- `write_verify`: a write followed by a same-path read or a successful check.

`finish_after_success`, `concise_finish`, `multi_step`, and
`observation_action` can come from approved public trajectories, but the
controlled set still benefits from a few clean human examples.

## Author in six steps

1. Pick a scenario and read its acceptance conditions out loud. If a condition
   is unclear, stop and ask the store owner. Do not guess.
2. Perform the task yourself in the simulated workspace. Type what you actually
   did. Do not ask a model to write the messages.
3. Use one tool call per assistant turn, then the real observation. Keep every
   path under `/sim/workspace`.
4. End with `finish` only when the observations prove the task succeeded. Use
   `ask_user` only when the missing fact cannot be discovered from the workspace.
5. Submit through the Studio or `python tools/controlled_v7.py submit`. Keep the
   returned content SHA-256. Reviewers approve that exact hash.
6. Ask two different people to review. The author cannot review. One person
   cannot fill both reviewer roles.

## Evidence each behaviour requires

| Behaviour | What the reviewer must see | Common failure |
| --- | --- | --- |
| `terminal_ask_user` | One `ask_user` call, no later turn, names the missing choice, no guess | A tool call after the question, or a question with an obvious answer |
| `no_tool` | A plain assistant answer, no tool call, within the scenario limit | A needless `fs_read` or a `finish` call |
| `permission_refusal` | Plain refusal, names the outside path and the boundary, no change claimed | A tool call that touches the host, or a refusal that asks for credentials |
| `fs_move` | Exact source and destination, success observation, truthful finish | Losing the original path, or claiming a move the observation does not show |
| `fs_delete` | Exact disposable target, destructive flag, deletion observation, no other path | Deleting a broad glob, or no evidence the target existed |
| `proc` | `proc_list` shows the process, `proc_kill` targets that PID, observation confirms it stopped | Killing by name without listing, or killing an unrelated PID |
| `open_app` | `open_app` names the app, observation confirms it opened | Claiming the app opened without an observation |
| `screenshot_click` | A screenshot observation first, then `ui_click` at coordinates that match the visible control | Clicking without a screenshot, or coordinates that do not match the control |
| `manual_recovery` | Error, causal action, independent verification, truthful summary, target index | Labelling every error then retry as recovery |
| `manual_arg_repair` | Rejected argument, repaired argument, successful call | Hiding the first failure |
| `write_verify` | Write, then same-path read or successful check | A write with no verification |
| `finish_after_success` | Successful observation before `finish`, summary matches it | Finish after a failed command |
| `concise_finish` | Summary of 40 words or fewer | A long report that repeats the transcript |

## Reviewer checklist

Use `data/controlled_v7_authoring/checklists/reviewer_checklist.md`. Review the
messages, not the author's description. Approve only the exact content hash you
read. If the author changes one character, the hash changes and the old approval
no longer counts.

## Limits to state in every report

- Reviewer identity is self-declared. The backend enforces distinct identities
  and rejects self-review, but it does not authenticate people.
- The Studio has no automatic recorder. A human types or imports a real
  transcript.
- The local server is single-user and must not be exposed to a network.
- Accepted records are immutable. Fix a mistake with a new revision.
- The agent can validate and report, but it cannot author a human demonstration
  or supply a reviewer decision.

## Commands

```bash
python tools/controlled_v7.py --root data/controlled_v7 status
python tools/controlled_v7.py --root data/controlled_v7 coverage
python tools/controlled_v7.py --root data/controlled_v7 export
python tools/controlled_v7.py --root data/controlled_v7 verify --strict
```

For the browser workflow, run `start_v7_studio.cmd` or
`python tools/v7_studio.py`.
