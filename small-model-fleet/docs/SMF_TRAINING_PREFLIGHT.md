# SMF Training Preflight

**No GPU training launched. Nothing trained. No checkpoint/adapter/optimizer modified. Approval
required before any GPU quota.**

## Data validation — done

- Phase 12 verified (`verify_manifest_v6` + `tools/verify_phase12_corpus.py`, 14 artifacts,
  706,557 calls, disjoint groups, `meta.split`). Policy `docs/SMF_DATASET_POLICY_V1.md`.
- Quality audit `docs/SMF_PHASE12_QUALITY_AUDIT.md`; inspection 100+100; V7 `docs/SMF_V7_DATA_GAPS.md`.
- Mix V1 `docs/SMF_SFT_MIX_V1_REPORT.md`: **not ready** (data + CPU-time; see `SMF_TOKEN_LENGTH_REPORT.md`).
- **Local test suite:** counts are not restated here. `.agents/evidence/verification.json`
  (repository root) is the only current record, and it holds no `small-model-fleet` entry yet;
  run `py -3.12 tools/run_local_tests.py` for the current result. The suite needs
  `pyarrow transformers tokenizers jinja2` in `py -3.12`; `torch` is NOT in `py -3.12`.

## Base checkpoint — blocker requiring human decision

- Requirement: same **exact initial LFM3 1.7B** checkpoint; original not modified.
- User indicated: `D:\AppsGames\llama.cpp\models\models--AtomicChat--LFM3-1.7B-Uncensored-GGUF`
  → `LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf`, **Q4_K_M GGUF**, ~1.13 GB, snapshot `3ad7125…`,
  blob `b22df656…`. **llama.cpp** binaries present. 
- **But:** third-party **"Uncensored"** variant, **not official `LiquidAI/LFM3-1.7B`**; **quantized
  GGUF**, not full-precision; **`smf_sft` needs `transformers`+`torch`+`peft` LoRA on a
  non-quantized HF checkpoint (safetensors + `config.json`), not GGUF**; `peft` not installed;
  `gguf`/`llama_cpp` python in `python` (3.14) has `llama-cpp-python 0.6.2` but not for `smf_sft`
  training; GGUF can't be LoRA-trained by this stack.
- **Needs confirmation:** use this as the exact base? Or a full-precision official LFM3-1.7B
  `transformers` checkpoint (for `smf_sft`) — note then Kaggle baseline vs `llama-cli` baseline
  scorer differ. No official LFM3 1.7B safetensors found on disk; only the LFM3 **tokenizer**.
- **Not** silently substituting. **CPU local (iGPU) not training; target = Kaggle GPU.**

## Environment

- **`python`** = Python 3.14.7 `C:\Python314`, **torch 2.14.0+cpu**, transformers 5.22.2,
  tokenizers, jinja2, accelerate, numpy, safetensors, **llama-cpp-python 0.6.2**, `ollama`.
  **No `peft`, no `pyarrow`, no `gguf`.** **No GPU** (iGPU). 
- **`py -3.12`** (project runner; `.venv` empty): data pipeline; `pyarrow`+`transformers`+
  `tokenizers`+`jinja2` pip-installed; **no torch**.
- **No GPU locally. Training target: Kaggle** (own env + quota). `smf_sft.ensure_lora_environment`
  + `needs_torchao_removal` + `peft`; `torchao` version floor 0.16.0. **Requires `pip install peft`
  (+`torch`/`accelerate` on Kaggle) + `pyarrow`.**

## Trainer dry-run — NOT completed

Requires `peft` + `torch` + a **full-precision `transformers` LFM3 checkpoint** + confirmed base.
No base-model weights in `transformers` format available locally; cannot run `smf_sft.make_sft_trainer`
1-step dry-run or `tools/dryrun_v4.py`-style full check on LFM3 here. `docs/...DRYRUN` not produced.
(Repo has `smf_sft.build_collator`/`batch_loss`/`make_sft_trainer`, completion-only, and an
existing `...__dryrun` pattern; ready once env + base are confirmed.)

## Baseline benchmarks — NOT run

Frozen planner (26 cases) + specialist (22/32) `bench/`, scorer `src/smf_bench.py`, untouched.
Baseline on untouched starting model **not** run (no usable full-precision base; scorer needs a
model + (likely) torch/llama). `docs/BENCHMARK_RESULTS.md` is infrastructure, not a new baseline.
No benchmark modified; no result invented. `docs/SMF_TRAINING_PLAN.md` gives the command.

## Resource estimate

- **GPU:** Kaggle; **not started**; **quota approval required**. LoRA 1.7B, 1-epoch pilot.
- **Data scale (Phase 12):** 15,480 records; **raw ~50k tokens/record → `tail_v1`-windowed**;
  ~2.9B chars corpus; then `tail_v1` ≤2048/512; target Mix V1 ~7,000/700 (not met; see report).
- **Expected runtime:** unknown until `tail_v1` completes + 1-step dry-run; **not claimed**.
  `max_len=2560` windowing + completion-only; `grad_accum`; report actual after a 1-step run.
- **Separate windowing performance:** `window_record_v7` CPU-slow on ~50k-token records; window
  on a GPU/faster host or precompute; reduce pool.

## Mandatory before launch

1. Base checkpoint identity + format + license confirmed; non-quantized `transformers` LFM3 if using `smf_sft`.
2. `peft`+`torch`+`accelerate`(+`pyarrow`) on Kaggle; `torchao≥0.16` or removed.
3. Completed `SMF SFT Mix V1` **or** use Phase 12 only (Experiment A); verified `tail_v1` token stats.
4. 1-step trainer dry-run passed (no NaN; `batch_loss`; completion-only; EOS; labels); empty `static_tool_use`/V7 floors noted.
5. Baseline frozen-benchmark run on untouched model; harness+scorer unchanged.
6. Separate output dirs; full config + seed saved; original + existing adapters preserved; **approval for GPU quota**.

## Verdict

**NOT READY FOR BASELINE SFT** (data + tests + Phase 12 verified; tokenizer verified; **blocked on
base-checkpoint identity/format + `peft`/`torch` base + trainer dry-run + baseline run + GPU
approval**). **NOT READY FOR MIX V1 SFT** (`docs/SMF_SFT_MIX_V1_REPORT.md`).
Experiment A data itself is clean. See `docs/SMF_TRAINING_PLAN.md`.
