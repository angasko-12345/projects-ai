# SFT v2 audit (2026-11-21)

The corrected kernel had already been submitted before this audit. Kaggle reports
`wataeshi/smf-lfm3-1-7b-sft-v1` as `COMPLETE`; the last run started 2026-11-20T11:16:16Z.
No new GPU job was submitted.

## Identity

| Item | Value |
|---|---|
| Kernel slug | `wataeshi/smf-lfm3-1-7b-sft-v1` (the brief's `smf-lfm3-1p7b-sft-v1` is not the real slug) |
| Version | 2 (`CONFIG["kernel_version"] = 2`) |
| Local driver raw SHA256 | `30d6a56c06cbfe3a741fd1c0cb4f7a4e89c8fcad5df06eeda7757c3e5e690201` |
| Local driver, LF-normalised SHA256 | `6735e3617e046a75665ce4b32ac141967838f4b7c864190bb1ca08527278a283` |
| Kaggle-served v2 raw SHA256 | `be6bc3c856884f05f7fcbb2bab1c8c6b50963c069222d546722393e54c83ad7c` |
| Kaggle-served v2, LF-normalised SHA256 | `6735e3617e046a75665ce4b32ac141967838f4b7c864190bb1ca08527278a283` |
| Content identical modulo newlines | `True` |

Kaggle stores the source with CRLF line endings; the local file has one stray CRLF and
otherwise LF. The raw hashes therefore differ, but the bytes are identical after newline
normalisation. The registry's `pushed_run_sha256` is the local raw hash.

## The v1 -> v2 diff

Exactly the intended changes, plus the kernel-id correction and comments:

1. `os.environ["CUDA_VISIBLE_DEVICES"] = "0"` is set before any `torch` or `smf_*` import.
2. `torch.cuda.device_count() == 1` is asserted before `K.load_model`.
3. The pilot failure path propagates the last exception line into `pilot_gate.reason`.
4. `CONFIG["kernel_id"]` is corrected from `smf-lfm3-1p7b-sft-v1` to `smf-lfm3-1-7b-sft-v1`.
5. A `gpu_visibility` note and a `visible_gpus` environment field are added.

No training hyperparameter, dataset revision, LoRA target, precision or evaluation setting
was changed. The full diff is in `v1_to_v2.diff`.

## Runtime confirmation

The execution log records `visible GPUs: 1`, `gpu_count: 1`, `native_bf16_supported: false`,
`gpu_names: ["Tesla T4"]`, and `nvidia_smi` still listing two physical T4s. The pin worked:
the process saw one device while the host had two.

## Residual defect found after the run

On a *passing* pilot, `pilot_gate["reason"]` still contains the initialisation string
`"pilot run failed"`. The gate decision itself is correct (`passed: true`), and stage D ran.
The string is a reporting defect introduced by the v2 failure-path change; it did not affect
the experiment. Fix it before any future SFT submission, not by re-running this one.
