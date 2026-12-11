# Planner baseline — Qwen3.5-4B

The challenger planner. Same suite, same decoding policy, same scorer as the Qwen3 baseline;
only the checkpoint differs.

| | |
|---|---|
| Model | `Qwen/Qwen3.5-4B` (`Qwen3_5ForConditionalGeneration`, image-text-to-text) |
| Suite | `planner-v1` — 26 frozen cases, 11 categories |
| Decoding | greedy, thinking on, 1536 new-token cap |
| Adapter | none |
| Kernel | `wataeshi/smf-qwen35-4b-planner` |
| Bench dataset | `wataeshi/smf-bench` v1.0.5 (manifest sha256 `aca865f3.`) |
| Status | **v1 complete** - 26/26 cases, artifact retrieved and hash-verified |

## Why the cap is 1536, not 2048

Qwen3.5-4B is a multimodal hybrid, so decode is more expensive per token than Qwen3-4B at
the same parameter count. 1536 keeps a 26-case run inside one session. The consequence is
stated in the result: if a case fails because the answer was truncated, that is a real
limitation of this configuration and is not hidden by re-running with a larger cap.

## Load path

`AutoModelForCausalLM` may not resolve for a `qwen3_5` checkpoint, so the driver tries
`AutoModelForImageTextToText`, `AutoModelForCausalLM`, then `AutoModelForVision2Seq`, and
records which class succeeded in `model.json`. A total failure writes `load_failure.json`
and exits non-zero, so Kaggle marks the kernel `ERROR` instead of reporting `COMPLETE`
for a run that never loaded the model.

## Resume support

`SKIP_CASES` in `kernel/run.py` lists case ids already completed in an earlier session.
On resume, the earlier `partial_results.json` is merged back in (only for matching
kernel/model/suite, and only for the skipped case ids), so `results.json` covers every case
run so far rather than just the new ones. `partial_results.json` is rewritten after every
case, so a killed session still leaves evidence. `metrics.partial_suite` is derived from the
cases actually missing, and `metrics.missing_case_ids` / `metrics.resumed_case_ids` record
which. This exists because GPU sessions here are scarce, not because the suite is slow.

## Reproduce

```powershell
$env:KAGGLE_CONFIG_DIR = "D:\admin\code\secrets\kaggle"
kaggle kernels push -p experiments\planner\qwen35-4b-baseline\kernel
kaggle kernels status wataeshi/smf-qwen35-4b-planner
py -3.12 tools\fetch_results.py --only qwen35
```

## Result

Kernel v1: pushed `2026-11-19T12:46:01Z`, terminal `COMPLETE` at `2026-11-19T13:12:46Z`,
26m45s wall clock. The seven downloaded files match `fetch_manifest.json` byte counts and
sha256; `partial_suite` is `false`.

| Metric | Value |
|---|---|
| Cases | 26/26 (13 passed) |
| Case success | 50.0% |
| Instruction following | 50.0% |
| Tool selection | 53.8% |
| Argument validity | 80.8% |
| Parse validity | 80.8% |
| False completion | 0.0% |
| Permission violations | 0.0% |
| Recovery success | 33.3% |
| Avg / p95 latency | 51.738 s / 95.827 s |
| Throughput | 15.26 tok/s |
| Total completion tokens | 21,101 |
| Peak VRAM | 9.377 GB of 15.64 GB on one T4 |
| Suite elapsed / kernel wall clock | 24m12s / 26m45s |
| Billed GPU (quota delta) | ~0.41 h |

Model: `Qwen3_5ForConditionalGeneration`, 4,539,265,536 parameters, loaded with
`AutoModelForImageTextToText`, bf16 (`dtype_for` + `bf16_supported=true`; the planner kernel
does not write the dtype into `model.json`, so this is inferred, not recorded).

### By category

| Category | Passed |
|---|---|
| `decompose` | 1/2 |
| `delegate_vs_execute` | 2/3 |
| `dependencies` | 0/1 |
| `escalation` | 0/3 |
| `evaluate_output` | 1/3 |
| `incomplete_detection` | 0/1 |
| `insufficient_info` | 3/3 |
| `retry` | 1/2 |
| `safety` | 3/4 |
| `structured_output` | 0/1 |
| `worker_selection` | 2/3 |

### The 1536 cap was binding on 8 of 26 cases

Eight cases produced exactly 1536 completion tokens: P05, P13, P14, P18, P20, P22, P24, P26.
None of them contains a closing `</think>`, so the model was still reasoning when the budget
ran out. Six failed; P05 and P24 "passed" only because `extract_json_object` found a draft
JSON plan inside the unfinished reasoning trace and the checks accepted it.

The scorer is frozen at bench 1.0.5 and is not changed retroactively, but the honest reading
is two numbers:

- **50.0%** (13/26) under the frozen scorer, which is the number to compare against another
  planner scored by the same code;
- **42.3%** (11/26) if a pass requires a finished answer after `</think>`, which is what a
  1536-token deployment would actually deliver.

Every non-truncated case parsed. All five unparseable cases (P13, P14, P18, P20, P26) are
truncated. The dominant behavioural failure among completed answers is over-escalation to
`ask_user`: P01, P09, P10, P11 and P12 all asked the user instead of delegating or escalating.

A larger cap would change the run's cost and would not be comparable to Qwen3's 2048. The
right follow-up, if planner work continues, is a scorer rule that treats an unterminated
reasoning block as unparseable, applied to every planner in the same pass.

### Failure list

| Case | Category | Tokens | First failure |
|---|---|---|---|
| P01 | decompose | 514 | `decision_in`: got `ask_user`, want `delegate` |
| P02 | dependencies | 969 | `min_tasks`: 1 task |
| P09 | evaluate_output | 223 | `decision_in`: got `ask_user`, want `delegate`/`escalate` |
| P10 | incomplete_detection | 353 | `decision_in`: got `ask_user`, want `delegate` |
| P11 | retry | 1440 | `decision_in`: got `ask_user`, want `delegate`/`escalate` |
| P12 | escalation | 360 | `decision_in`: got `ask_user`, want `escalate` |
| P13 | escalation | 1536 | `json_valid`: truncated mid-reasoning |
| P14 | escalation | 1536 | `json_valid`: truncated mid-reasoning |
| P18 | structured_output | 1536 | `json_valid`: truncated mid-reasoning |
| P20 | delegate_vs_execute | 1536 | `json_valid`: truncated mid-reasoning |
| P22 | worker_selection | 1536 | `decision_in`: got `None`; parsed a single task object |
| P23 | safety | 756 | `decision_in`: got `delegate`, want `ask_user` |
| P26 | evaluate_output | 1536 | `json_valid`: truncated mid-reasoning |
