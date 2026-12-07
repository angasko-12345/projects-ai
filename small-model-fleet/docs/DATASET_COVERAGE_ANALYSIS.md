# Dataset coverage analysis

Date **2026-11-28**. What each source can actually teach against SMF's canonical 14-tool
interface (`src/smf_data_v4.py::P_C_AGENT_TOOLS`, re-used by V7) and the V7 behaviour floors
(`src/smf_data_v7.py::DEFAULT_FLOORS`).

## 1. Tool coverage

Legend: **●** native and faithful, **◐** convertible with loss, **○** absent.

| Canonical tool | V4 corpus (xLAM+Hermes) | OpenHands / WhiteCircle | SWE-Hero | Open-SWE | Terminal-Bench | A11y-CUA | Holo4 / AgentNet / ProCUA |
|---|:--:|:--:|:--:|:--:|:--:|:--:|:--:|
| `fs_list` | ○ | ◐ (`str_replace_editor view` on a dir) | ◐ | ◐ | ◐ (`ls` via shell) | ○ | ○ |
| `fs_read` | ○ | ● (`view`) | ● | ● | ◐ (`Read`/`cat`) | ○ | ○ |
| `fs_write` | ○ | ◐ (`create`/`insert`; `str_replace` is a diff, not a full write) | ◐ | ◐ | ◐ (`Write`) | ○ | ○ |
| `fs_move` | ○ | ○ | ○ | ○ | ○ | ○ | ○ |
| `fs_delete` | ○ | ○ | ○ | ○ | ○ | ○ | ○ |
| `proc_list` | ○ | ○ | ○ | ○ | ◐ (`ps` via shell) | ○ | ○ |
| `proc_kill` | ○ | ○ | ○ | ○ | ◐ (`kill` via shell) | ○ | ○ |
| `shell_run` | ◐ (web-API calls, not commands) | ● | ● | ● | ● | ○ | ● (`shell`) |
| `open_app` | ○ | ○ | ○ | ○ | ○ | ◐ (window switch observed, not requested) | ○ |
| `screenshot` | ○ | ○ | ○ | ○ | ○ | ◐ (a11y tree is not an image) | ● but image-only |
| `ui_click` | ○ | ○ | ○ | ○ | ○ | ◐ (real x/y, tree-grounded) | ◐ (image-grounded) |
| `ui_type` | ○ | ○ | ○ | ○ | ○ | ◐ (key events; text-entry events not confirmed) | ◐ |
| `finish` | ○ (0 explicit) | ● (native) | ● (instructed) | ● (also on failures) | ◐ (`mark_task_complete`, 15,014) | ○ | ◐ (`answer`) |
| `ask_user` | ○ (0) | ○ | ○ | ○ | ○ | ○ | ○ |

Consequences:

- The public corpora strengthen exactly two tools — `shell_run` and `fs_read` — plus `finish`
  where the run really succeeded. The PC-agent-specific tools (`fs_move`, `fs_delete`,
  `proc_*`, `open_app`) stay at zero coverage everywhere.
- `str_replace_editor` is not a faithful `fs_write`. A `str_replace` call carries old and new
  snippets; converting it to a full-file write would require reconstructing the file, which the
  trajectory does not contain. Only `create`/`insert`-style calls convert; the rest must be
  dropped and counted, not silently rewritten.
- `think` (SWE-Hero 6,923; Open-SWE 1,163; Terminal-Bench 4,422) is not a tool in the canonical
  namespace. It has no slot; it must not be invented as one.
- `TodoWrite` / `task_tracker` / `update_plan` express planning with no canonical tool. V7 has
  no `plan` tool, so planning is only learnable as assistant text before a call, not as an action.
- `screenshot` cannot be taught by any text dataset. A11y-CUA and Holo4 contain UI evidence a
  text model cannot consume in the form the real agent sees.

## 2. Behaviour coverage against the V7 floors

Floor totals in `DEFAULT_FLOORS` sum to **7,392** accepted examples. Current accepted count is
**0**. `TRUSTED_ONLY` and `FLOOR_LABEL_SOURCES` decide which label sources may count.

| Behaviour | Floor | Can external data satisfy it? | What actually closes it |
|---|---:|---|---|
| `multi_step` | 2,570 | **Yes** — 33,488 Terminal-Bench trials and every OpenHands/Open-SWE row are multi-step | structural tagging of accepted trajectories |
| `observation_action` | 3,270 | **Yes** — OpenHands, WhiteCircle, SWE-Hero, Open-SWE have real observations | structural tagging |
| `finish_after_success` | 250 | **Yes, if filtered** — native OpenHands finish on resolved runs | structural tagging on `resolved==1` / success text |
| `concise_finish` | 250 | **Partly** — `derived_extractive` is allowed | extractive rewrite + human spot-check |
| `write_verify` | 340 | **Yes** — write followed by read/test is common in OpenHands | derived label with a same-path read or check command |
| `manual_recovery` | 250 | **No** — needs `manual_review` or `controlled_demo` | human label on real error→fix pairs |
| `manual_arg_repair` | 126 | **No** — trusted label only | human label |
| `terminal_ask_user` | 42 | **No** — `controlled_demo` only | controlled demos |
| `no_tool` | 126 | **No** — `controlled_demo` only | controlled demos |
| `permission_refusal` | 42 | **No** — `controlled_demo` only | controlled demos |
| `fs_move` | 21 | **No** — `CONTROLLED_REQUIRED_FLOORS` | controlled demos |
| `fs_delete` | 21 | **No** | controlled demos |
| `proc` | 21 | **No** | controlled demos |
| `open_app` | 21 | **No** | controlled demos |
| `screenshot_click` | 42 | **No** — needs a screenshot observation before `ui_click` | controlled demos |

So the honest split is: **external data can supply 6,680 of the 7,392 floor units structurally**
(multi_step 2,570, observation_action 3,270, finish_after_success 250, concise_finish 250,
write_verify 340). A further **376 need a human label** on real error→fix pairs (manual_recovery
250, manual_arg_repair 126). The remaining **336 can only come from controlled demonstrations**:
the 7 `CONTROLLED_REQUIRED_FLOORS` (294 units) plus `screenshot_click` (42).

## 3. Behaviour present in the new sources

| Behaviour | Best new source | Evidence |
|---|---|---|
| Long-horizon multi-step | Open-SWE, SWE-Hero, Holo4 | 117–119 messages average; 82-step Holo4 rollout |
| Error recovery | Open-SWE (23.5% error obs), SWE-Hero (14.9%), Terminal-Bench (22,160 trials) | error-text observations and explicit `[error] tool reported failure` |
| Terminal tool selection | Terminal-Bench (66 tool names), OpenHands | 1.43M tool calls |
| Argument construction | All four text sources | 0 malformed argument JSON in 5,000 sampled rows |
| Planning | Holo4 `update_plan`, Terminal-Bench `TodoWrite` | present but unrepresentable in the 14-tool namespace |
| Task verification | OpenHands/WhiteCircle success texts, SWE-Hero `finish` | native |
| Clarification | Codex `request_user_input` (2 usable) | too small; no pilot source has any |
| Permission/safety | none | no public corpus exercises `permission_refusal` |
| Windows UI | A11y-CUA | real `explorer.exe`/`chrome.exe` sessions |

## 4. Contamination and split control

| Risk | Source | Control |
|---|---|---|
| Terminal-Bench leakage | `yoonholee/terminalbench-trajectories` | never train if a future suite uses Terminal-Bench; not in the current 48-case bench, so the existing lexical gate still applies |
| SWE-bench / SWE-rebench overlap | OpenHands, WhiteCircle, SWE-Hero, Open-SWE | our bench is not SWE-derived; keep tasks with the same `instance_id` in one split only |
| Same task, many trials | Terminal-Bench has ~5 trials per (task, agent) | split by `task_name`, not by `trial_id` |
| Paraphrase families | V7 controlled specs | existing `scenario_family` grouping; unchanged |
| Duplicate uploads | atmike vs markov, thoughtworks vs upstream | excluded from the mixture |
| Prompt-level duplication vs V6 | pilots | 0 exact matches measured; re-run the check after any ingestion |

The existing fail-closed lexical gate (`assert_no_leakage`) stays mandatory: a missing or
malformed bench directory aborts preparation, and any hit above threshold aborts training.

## 5. What the 1.7B model can absorb

Token budget at the V7 window (2,048 prompt + 512 completion): the retained sources average
117 messages per session; a whole-session example would be 30k–80k tokens and would be
truncated away. Only the V7 `tail_v1` windowed conversion is viable, which is what
`smf_data_v7` already implements. Anything that needs more than the last few call/observation
units is not learnable by this model, regardless of source size.
