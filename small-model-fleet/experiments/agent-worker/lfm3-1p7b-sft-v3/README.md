# Worker SFT v3 — LFM3-1.7B + LoRA, corrected data transformation

**Status:** completed. The kernel ran to `COMPLETE`; the adapter is preserved and verified
but the result is worse than baseline and is **not approved for deployment**.

SFT v3 retrained the same LFM3-1.7B base with the same V2 training hyperparameters, using the
corrected dataset transformation in `src/smf_data_v3.py`. The V2 artifacts remain immutable.

## What changed versus V2

- Hermes closing answers after tool observations are preserved as ordinary assistant
  messages. V2 re-rendered 777 of them as `finish`, teaching premature termination.
- Hermes JSON-in-`<tool_call>` tool calls are parsed; V2's parser missed them.
- Explicit finish and ask_user actions are preserved when the source represents them.
- Tool observations remain `role=tool` and are never used as completion targets.
- The v3 driver uses `V3.build_dataset_v3`, `V3.prepare_tokenised_v3`, and
  `V3.validate_conversation_v3`.

## Driver

`kernel/run.py`: same multi-stage GPU driver as V2 (data prep, pre-loss, pilot gate,
full run, adapter reload, frozen specialist-v1 eval), with the v3 dataset builder.

The two driver defects inherited from v1 were fixed on 2026-12-10: stage D subtracts the 60
pilot steps from the epoch budget and records `effective_steps` / `effective_epochs`, and a
passing pilot gate no longer keeps the stale `"pilot run failed"` reason. The recorded v3
result below predates the fix.

## Preserved V2 training configuration

| Item | Value |
|---|---|
| Base model | `LiquidAI/LFM3-1.7B` @ `1da06bec6a819da10b54c67e5c90972b46d81871` |
| LoRA | r=16, alpha=32, dropout 0.05 |
| LR | 2e-4 cosine, 5% warmup |
| Effective batch | 16 (2 x 8) |
| Epochs | 2 |
| Pilot | 60 steps, existing gate |
| Steps cap | 700 |
| Precision | fp16 train on T4, bf16 eval |
| GPU | single T4, `CUDA_VISIBLE_DEVICES=0` |

## Measured V3 target distribution

- 3,161 train records.
- 2,325 xLAM records; final calls 3,782.
- 836 Hermes records; final plain answers 836; Hermes finish calls 0.
- 777 plain finals after observations; 76 Hermes error observations; 209 clarification patterns.
- 0 Hermes finish-after-observation targets from the old transformation.

## Measured result

Case success 40.9% (9/22) versus baseline 50.0%; tool selection 56.2% versus 68.8%; argument
validity 68.8% versus 87.5%; parse validity 62.5% versus 81.2%. False completion is 0.0% and
permission violations 15.6% versus baseline 12.5%; recovery is 33.3% versus baseline 66.7%.
The adapter is preserved at `artifacts/agent-worker__lfm3-1p7b-sft-v3/final_adapter/`.

## Preflight evidence

- `src/smf_data_v3.py` and `tests/test_sft_v3_transformation.py` pass.
- CPU dry-run: `experiments\agent-worker\lfm3-1p7b-sft-v3\dryrun\run.py`.
- V2-vs-V3 report: `D:\tmp\small-model-fleet\sft-v3-investigation\sft_v3_proposal.md`.
- Registry entry: `experiments\registry.json` (`agent-worker/lfm3-1p7b-sft-v3`).
- Detailed evaluation: `docs/V3_EVALUATION.md`.
