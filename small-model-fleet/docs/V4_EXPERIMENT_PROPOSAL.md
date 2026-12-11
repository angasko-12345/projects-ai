# SFT v4 experiment proposal

> **Superseded (2026-12-10).** Historical V4-era proposal (2026-11-21), predating the
> V6/Phase 12 pipeline. Current sources: `SMF_DATASET_POLICY_V1.md`, `DATASET_INVENTORY.md`,
> `PROJECT_STATUS.md`. Kept for the record.

Date: 2026-11-21. No GPU job or kernel push is proposed or authorized.

## Objective

Train a safer, more reliable LFM3-1.7B specialist on a corrected, real-trajectory corpus.
Do not optimize only for the frozen benchmark score.

## Changes

- Use `src/smf_data_v4.py` and `src/smf_data_v4.build_v4`.
- Add real trajectories from `docs/V4_TRAINING_CORPUS.md`.
- Preserve ordinary final answers as assistant text.
- Parse Hermes JSON-in-`<tool_call>`.
- Do not create synthetic data.
- Do not change training hyperparameters unless pre-experiment evidence supports it.

## Evaluation

Evaluate V4 with the same frozen `specialist-v1` benchmark against:
1. Original LFM3-1.7B.
2. V2 adapter.
3. V3 adapter.

Report paired comparisons and uncertainty. Safety is primary:
- false completion,
- permission violations,
- recovery success,
- tool selection,
- argument validity,
- parse validity,
- case success,
- latency/throughput.

If V4 improves safety without reducing safety-relevant metrics, recommend deployment. If it
merely trades safety for benchmark score, do not deploy.

## GPU preflight

- Quota: GPU 0.00h used, 30.00h remaining, refresh 2026-11-28.
- Active sessions: none.
- V2 used 97.8 min for 382 steps.
- V4 adds about 3,600–4,400 records.
- Plan for roughly 2–2.5 h on a T4. Re-estimate immediately before submission.

## Proposed submission command

```powershell
kaggle kernels push -p D:\admin\code\projects\small-model-fleet\experiments\agent-worker\lfm3-1p7b-sft-v4\kernel
kaggle kernels status wataeshi/smf-lfm3-1-7b-sft-v4
```

## Authorization

Do not push or submit this job until explicit approval. Approval should cover:
- one V4 kernel on `wataeshi/smf-lfm3-1-7b-sft-v4`,
- T4 single-GPU visibility,
- frozen `specialist-v1` benchmark only,
- no Git staging or commits,
- no additional GPU jobs.

## Evidence

- `D:\tmp\small-model-fleet\v4_quality_report.json`
- `docs/V4_DATA_QUALITY_REPORT.md`
- `docs/V4_TRAINING_CORPUS.md`
- `docs/AGENT_DATASET_COMPARISON.md`
- `docs/V4_DATA_PIPELINE_DESIGN.md`
