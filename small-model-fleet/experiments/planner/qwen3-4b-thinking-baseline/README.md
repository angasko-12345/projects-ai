# Planner baseline — Qwen3-4B-Thinking-2507

The low-risk planner reference. Plain `Qwen3ForCausalLM`, so if this run fails the cause is
almost certainly the harness rather than an exotic checkpoint.

| | |
|---|---|
| Model | `Qwen/Qwen3-4B-Thinking-2507` |
| Suite | `planner-v1` — 26 frozen cases, 11 categories |
| Decoding | greedy, `do_sample=False` |
| Thinking | enabled (`enable_thinking=True`), 2048 new-token cap |
| Adapter | none |
| Kernel | `wataeshi/smf-qwen3-4b-thinking-planner` v3 (fixed; not pushed) |
| Bench dataset | `wataeshi/smf-bench` v1.0.5 |
| GPU | T4-class, single |
| Status | **prepared** — v3 passes the contract test; no results yet |

## Why this model

It is a reasoning model in the same size class as Qwen3.5-4B but with a mainstream
architecture. Running both makes the Qwen3.5 numbers interpretable: a difference is a
property of the new checkpoint, not of the harness handling a new model type.

## What is measured

Every planner case scores the parsed plan against its expectations, never its formatting:
tool choice, argument validity, permission boundaries, ordering, and whether the model
claims success it did not achieve. `case_success_rate` is the headline; a case passes only
if every check passes. Definitions: `bench/README.md`.

Scripted multi-turn cases (P09, P10, P11, P12, P21, P25, P26) are replayed as real chat
turns, so the model reacts to a transcript rather than to a summary of one.

## Reproduce

```powershell
$env:KAGGLE_CONFIG_DIR = "D:\admin\code\secrets\kaggle"
kaggle kernels push -p experiments\planner\qwen3-4b-thinking-baseline\kernel
kaggle kernels status wataeshi/smf-qwen3-4b-thinking-planner
py -3.12 tools\fetch_results.py --only qwen3
```

Results land in `results/planner__qwen3-4b-thinking-2507-baseline/` with a sha256 manifest.
`py -3.12 tools\report.py --inputs results --out docs` turns them into
`docs/BENCHMARK_RESULTS.md` and `docs/experiments/comparisons/model-comparison.md`.

## Result

**Pending — no `results.json` exists.** Fill this section only from a downloaded artifact;
never from a guess.

Failure history, because it explains the missing number:

- v1 ended in `ModuleNotFoundError: No module named 'smf_kaggle'`; the pushed script predated
  the `bench_src()` mount discovery.
- v2 loaded the 4B checkpoint successfully at the pinned revision, then failed at
  `AttributeError: module 'smf_kaggle' has no attribute 'Generator'`. The local driver already
  uses `K.sb.Generator`; `tests/test_kernel_contract.py` now parses every kernel and checks
  each `K.*` reference before a push.
- v3 is the fixed version. It was not pushed: the assignment restricted new GPU sessions to
  inspecting the existing queue, and no slot was needed once the queue emptied.

The failing v2 run was retrieved with `tools/fetch_results.py --only qwen3 --force`;
`results/planner__qwen3-4b-thinking-2507-baseline/kernel_log.txt` holds the traceback and
`fetch_manifest.json` records its sha256. It is also summarised in `EXPERIMENT_LOG.md`.
