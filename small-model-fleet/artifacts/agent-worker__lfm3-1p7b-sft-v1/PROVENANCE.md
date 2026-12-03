# LFM3-1.7B LoRA adapter (SFT v1 experiment, kernel v2)

This directory is the adapter produced by the completed `wataeshi/smf-lfm3-1-7b-sft-v1`
version 2 run on 2026-11-20. It is not a merged model.

| Field | Value |
|---|---|
| Base model | `LiquidAI/LFM3-1.7B` |
| Base revision | `1da06bec6a819da10b54c67e5c90972b46d81871` |
| Adapter | LoRA r=16, alpha=32, dropout 0.05 |
| Targets | `q,k,v,o,in,out,w1,w2,w3` |
| Trainable params | 16,105,472 of 1,744,907,008 (0.923%) |
| Training precision | fp16 on a T4 |
| Evaluation precision | bf16, matching the baseline |
| Adapter digest | `d4779ece74b589bc07f393b3f389aa18c7df25866f96a5d3b2071314e1463499` |
| Adapter bytes | 82394500 |
| Source directory | `final_adapter/` in the Kaggle output (identical to `full_ckpt/checkpoint-382`) |

Per-file SHA256 values are in `stage_e_adapter_check.json` in the experiment results and
match the files in this directory. The adapter is the artifact evaluated on `specialist-v1`;
it is **not** recommended for deployment because the fine-tuned model terminates prematurely
in failure and observation cases. See `docs/BENCHMARK_RESULTS.md`.
