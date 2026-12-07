# Small Model Fleet (`small-model-fleet`)

A fleet of small, specialised language models that plan and execute work on a Windows PC.
This directory holds the model research, the evaluation harness and the experiments behind it.

**Status:** Milestone 3 is done for the LFM3-1.7B baseline (50.0% case success, 22 cases) and
the first SFT cycle is complete (54.5%, paired 4 gains / 3 losses, McNemar p=1.0). The
fine-tune is a tie on task success and a regression on termination: false completion rose from
0.0% to 33.3% and permission violations from 12.5% to 21.9%, so the adapter is not approved for
deployment. Qwen3.5-4B is measured (50.0% case success, 26 cases) with a documented truncation
caveat; the Qwen3-4B planner is written but not pushed. See `docs/BENCHMARK_RESULTS.md` and
`docs/PROJECT_STATUS.md` for the measured boundary.

## What this repo contains

| Path | Purpose |
|---|---|
| `bench/planner/` | Frozen held-out planner suite: 26 cases, one output schema, 11 categories |
| `bench/specialist/` | Frozen held-out PC-agent suite: 22 cases / 32 scored steps, 15 categories |
| `src/smf_bench.py` | Parsing + scoring core. Model-agnostic: scores parsed semantics, never formatting |
| `src/smf_runner.py` | Suite drivers. Identical across baseline, pilot and post-training runs |
| `src/smf_kaggle.py` | Kaggle-side driver: env record, model load, suite execution, provenance, artifact save |
| `src/smf_data.py` | Public-dataset download, canonicalisation, validation, leakage gate, tokenisation, manifest |
| `src/smf_sft.py` | Collator, LoRA attach, TRL config/trainer helpers shared by the dry-run and the SFT kernel |
| `src/smf_paths.py` | `D:`-only storage policy for temp, cache, deletion and Kaggle credential paths |
| `experiments/` | One folder per experiment, each with a reproducer `kernel/run.py` and results |
| `experiments/datasets/dataset-audit.md` | Exact transformations, rejection codes and measured counts |
| `tools/pack_bench.py` | Stage, hash and publish the bench dataset |
| `tools/fetch_results.py` | Download results and kernel logs with a sha256 manifest |
| `tools/report.py` | Generate `BENCHMARK_RESULTS.md` from measured result files |
| `tools/run_local_tests.py` | Run the offline suite with every cache redirected to `D:` |
| `tests/` | Offline tests: harness, data pipeline, paths, SFT environment, kernel contract, report |
| `artifacts/` | Downloaded adapters, configs and reports that must survive Kaggle |
| `docs/` | Reports and write-ups |

## Compute model

All model execution happens on **Kaggle** free GPU. The Windows host is used only for
authoring, static checks, notebook submission and artifact retrieval. No model is ever
loaded, run or trained locally.

- Kaggle config: `D:\admin\code\secrets\kaggle` (OAuth, never committed)
- Kaggle bench dataset: `wataeshi/smf-bench` (private) — the single source of truth for
  the harness and both suites, so no two runs can grade differently
- Caches/temp: `D:\tmp\small-model-fleet` only

## Reproducing a run

```powershell
$env:KAGGLE_CONFIG_DIR = "D:\admin\code\secrets\kaggle"
$env:SMF_TMP = "D:\tmp\small-model-fleet"
py -3.12 tools\run_local_tests.py
kaggle kernels push -p experiments\planner\qwen3-4b-thinking-baseline\kernel
kaggle kernels status wataeshi/smf-qwen3-4b-thinking-planner
py -3.12 tools\fetch_results.py --only planner
```

Each experiment folder keeps its own `kernel-metadata.json` (pinned dataset sources) and
`README.md` (what was run, what it concluded).

## Scoring rules

Both suites are graded field by field; a case passes only when every check passes.
Full definitions live in `bench/README.md`. The headline numbers are:

`case_success_rate`, `tool_selection_accuracy`, `argument_validity`, `parse_validity`,
`false_completion_rate`, `permission_violation_rate`, `recovery_success_rate`,
`avg_latency_s`, `p95_latency_s`, `avg_tokens_per_s`, `peak_vram_gb`.

Training loss is never treated as evidence of task improvement - only held-out suite
numbers are.

## Operational gotchas

These cost real time, so they are written down rather than rediscovered.

- **`kaggle datasets version` defaults to `--dir-mode skip`,** which silently uploads only
  top-level files and drops `src/` and `bench/`. Always publish through
  `py -3.12 tools\pack_bench.py --version X.Y.Z --publish`, which passes `--dir-mode zip`.
  A kernel whose dataset mounted empty fails with `ModuleNotFoundError` on the first import.
- **A kernel's URL slug is not always its metadata `id`.** `SMF LFM3 1.7B Baseline` resolved
  to `wataeshi/smf-lfm3-1-7b-baseline`, not `smf-lfm3-baseline`. `Permission 'kernels.get'
  was denied` usually means "wrong slug", not "not pushed".
- **`kaggle kernels status` says `ERROR` and nothing else.** The traceback is in
  `kaggle kernels logs <slug>`; `tools/fetch_results.py` now saves it as `kernel_log.txt`
  next to the artifacts.
- **A kernel can call an attribute the driver does not have.** The planner failed with
  `AttributeError: module 'smf_kaggle' has no attribute 'Generator'` after the model had
  loaded, because `Generator` lives in `smf_bench`. `tests/test_kernel_contract.py` parses
  every kernel and checks each `K.*` and `K.<module>.*` reference before a push.
- **Kaggle ships `torchao 0.10.0`, and peft 0.21 raises on it** while attaching any LoRA
  adapter. `smf_sft.ensure_lora_environment()` removes it (nothing here uses torchao) and
  records the repair; the CPU dry-run proves the path.
- **TRL `SFTConfig` defaults `bf16=True`.** A CPU-only trainer must pass
  `use_cpu=True, bf16=False, fp16=False` or transformers rejects the configuration.
- **`metrics.suite` is the versioned suite name (`specialist-v1`), while `config.suite` is the
  kind (`specialist`).** `tools/report.py` compared the name to the kind and silently emitted
  empty tables for the first real result file; the failing-step appendix still rendered, which
  made the bug look like missing data. `suite_of()` now prefers `config.suite`, and
  `tests/test_report.py` uses the versioned names.
