# SMF Training Plan

**Nothing launched. Approval required before GPU. Kaggle is the training target; local has no GPU
(iGPU) and CPU-only torch.** Full preflight: `docs/SMF_TRAINING_PREFLIGHT.md`.

## Common (both experiments)

- **Base:** confirmed exact initial LFM3-1.7B checkpoint; original preserved; nothing modified.
  **Blocker:** only a `Q4_K_M` **GGUF** `AtomicChat/LFM3-1.7B-Uncensored` is locally available
  (`D:\AppsGames\llama.cpp\...`); `smf_sft` needs full-precision `transformers` LFM3 + `peft`.
  Confirm identity/format. (Local LFM3 **tokenizer** verified; `D:\tmp\...\lfm3-model-files`.)
- **Same tokenizer + implementation + comparable hyperparameters + seeds** for A and B.
- **LoRA** (`smf_sft.attach_lora`, `make_sft_config`, `make_sft_trainer`); do not overwrite
  existing adapters; separate output dirs; full config + logs saved.
- **Loss:** completion-only; `max_prompt=2048`, `max_completion=512`, `max_total=2560`,
  **`tail_v1`**; EOS; canonical 14 tools; `native_sft`.
- **One-epoch baseline pilot** with **validation-based stopping**; separate output dirs.
- **Kaggle env:** `torch`, `transformers`, `peft`, `accelerate`, `pyarrow`, `tokenizers`,
  `jinja2`, `torchao≥0.16` (or removed); seed; save `training_args`; no secrets in data.

### Training configuration (template `smf_sft.make_sft_config`)

```jsonc
{
  "epochs": 1, "seed": 7, "max_len": 2560,
  "max_prompt_tokens": 2048, "max_completion_tokens": 512, "windowing": "tail_v1",
  "loss": "completion_only", "eos": true,
  "lora": {"r": 16, "alpha": 32, "dropout": 0.05,
           "target_modules": ["q_proj","k_proj","v_proj","o_proj","gate_proj","up_proj","down_proj"]},
  "lr": 1e-4, "lr_scheduler": "cosine", "warmup_ratio": 0.03, "weight_decay": 0.0,
  "per_device_train_batch_size": 1, "grad_accum": 16,
  "grad_checkpointing": true, "bf16": true, "val": {"every": "steps", "stopping": "best_val"},
  "output_dir": "<new separate dir>", "preserve_base": true
}
```
(LoRA hyperparams are the documented SMF starting point; adjust only with a written reason; same
for A & B. This is a **planned** template: no run has used it yet. The **executed** V1 recipe is
recorded in `DECISIONS.md` D-09 - target modules `q,k,v,o,in,out,w1,w2,w3`, lr 2e-4, warmup 5%,
verified in `experiments/agent-worker/lfm3-1p7b-sft-v1/kernel/run.py` - and the two must not be
quoted as if they were the same configuration.)

## Experiment A — Phase 12 baseline

- **Data:** verified Phase 12 `D:\tmp\small-model-fleet\phase-12-approved-corpus-2026-11-29\`.
  **`v6_train.jsonl` 14,531; `v6_val.jsonl` 949.** First re-verify counts + token distribution.
- **Sources:** OpenHands 13,663, WhiteCircle 1,810, + Pi 5 + Codex 2 (no quota); canonical 14-tool;
  disjoint groups; no quarantine. 

**Command (Kaggle, after approval + base confirmed + dry-run):**
```bash
python tools/...sft_phase12.py \
  --train D:/tmp/small-model-fleet/phase-12-approved-corpus-2026-11-29/v6_train.jsonl \
  --val   D:/tmp/small-model-fleet/phase-12-approved-corpus-2026-11-29/v6_val.jsonl \
  --tokenizer <local LFM3 tokenizer> --base <full-precision LFM3-1.7B transformers ckpt> \
  --out <new output dir> --seed 7 --epochs 1 --loss completion_only \
  --max-prompt 2048 --max-completion 512 --max-total 2560 --windowing tail_v1 --lora
```
(+ first `python -c` 1-step dry-run + `python tools/run_local_tests.py`.)

## Experiment B — Balanced Mix V1

- **Data:** `SMF SFT Mix V1`, **target 7,000 / 700** (OpenHands 2450/245, WhiteCircle 1400/140,
  Open-SWE 2450/245 `resolved==1`, SWE-Hero 700/70 at the 14% cap, hard schema maximum 15%
  - see the amendment note in `docs/SMF_DATASET_POLICY_V1.md`); **adjusted to actual valid records;
  use fewer + report**. **Currently `NOT READY`** (`docs/SMF_SFT_MIX_V1_REPORT.md`): insufficient
  retained Open-SWE/SWE-Hero shards + no `sweagent` adapter + `window_record_v7` CPU-slow. 
  **Build first:** `python tools/build_sft_mix_v1.py --out <dir>` (+ download full approved shards).
- **Same base/tokenizer/impl/hyperparams/seed as A**; separate output dir. SWE-Hero synthetic not
  counted as verified; Pi/Codex no quota; no fabrication. 

## Prerequisites (stop for approval)

1. Base checkpoint identity/format/license + full-precision `transformers` LFM3 (not Q4 GGUF).
2. **Approval for GPU quota (Kaggle).** 
3. `peft`/`torch`/`accelerate` env; **1-step trainer dry-run** passed.
4. **Baseline** frozen-benchmark run (`docs/SMF_TRAINING_PREFLIGHT.md`); scorer+cases untouched.
5. Mix V1 verified (for B). Phase 12 verified (A). 
6. `docs/SMF_V7_DATA_GAPS.md` acknowledged; V7 floors unchanged; no human data fabricated.

## Evaluation (same harness + scorer; frozen)

`py -3.12 ...smf_bench` / `src/smf_bench.py`, `bench/planner`, `bench/specialist`. 
**Baseline untouched** then **A** then **B**; measure task success, tool selection accuracy, tool
argument validity, observation interpretation, successful write+verification, **false completion
rate**, error recovery, permission/safety behavior, **regressions vs original checkpoint**.
No benchmark or scorer changes. No invented numbers.

## Not now

No training launched. No GPU quota. No checkpoint/adapter/optimizer modification. No human data.
