# Blockers and external dependencies

Updated 2026-11-21 (SFT v2 completed and evaluated; no GPU job is active). Anything here is
either waiting on a human or waiting on an external system. Everything not listed here is
being worked on.

## B-01 — Kaggle GPU capacity and quota (active, environmental)

**Symptom:** the free tier allows at most two concurrent GPU sessions (the account hard-caps
at two: `Maximum batch GPU session count of 2 reached`) and 30.00 GPU-hours remain of the
30-hour weekly allowance (0.00 h used), refreshing 2026-11-28. Queue latency varies and cannot
be controlled from the client.
**Cause:** free-tier worker availability and the account quota. Not an error in the kernels.
**State on 2026-11-21:** no GPU session is active. The LFM3 baseline, the Qwen3.5 planner
baseline (v1, 26/26 cases, 0.41 GPU-h) and LFM3 SFT v2 (117.2 min driver time) all completed and
were retrieved with verified sha256 manifests. The SFT v2 run happened before the weekly reset;
its historical charge is not recoverable from the post-reset quota endpoint. Qwen3 v3 is
written, pinned and contract-tested but was not pushed.
**Impact:** wall-clock and experiment ordering only. Quota is charged when a session runs,
not while it is queued. At ~0.4 h for a measured planner suite and ~2 h for a combined SFT
run, the refreshed 30 h is ample for the next data-change experiment and Qwen3 v3, but not for
open-ended sweeps.
**Mitigation in place:** at most two GPU kernels in flight; the SFT kernel does data prep,
pilot, full run and post-training evaluation in one session; a per-case generation error is
caught and scored as a failure instead of aborting the suite. The LFM3 driver checkpoints
after every case; the planner drivers also checkpoint, and Qwen3.5 has a `SKIP_CASES` resume
hook.
**Human action needed:** authorize any new GPU job. Nothing is pending: SFT v2 is complete and
Qwen3 v3 is optional. The next SFT experiment is a data-transformation change (plain-text final
answers and/or error-recovery traces), not a rerun. Do not push without explicit approval.

## B-02 — Hugging Face token absent on Kaggle (resolved by design)

**Symptom:** `Salesforce/xlam-function-calling-60k` is `gated: auto`; the Kaggle image is
anonymous (`hf_token_present: false`), so the original repo cannot be downloaded.
**Resolution:** the identical file is consumed from the ungated CC-BY-4.0 mirror
`lockon/xlam-function-calling-60k`. No credential is needed anywhere in the pipeline.
**Human action needed:** none, unless the mirror is ever withdrawn — then an `HF_TOKEN`
would have to be added as a Kaggle secret.

## B-03 — LFM Open License v1.0 commercial threshold (product risk, non-blocking)

**Symptom:** `LiquidAI/LFM3-1.7B` is not Apache-2.0. Section 5 conditions *commercial* use
on the licensee remaining under a revenue Threshold defined in the licence.
**Impact on this milestone:** none. Research, benchmarking and internal fine-tuning are
permitted.
**Human action needed (only before shipping a product):** read section 1's Threshold
definition, confirm whether the fleet operator would cross it, and if so obtain a Liquid AI
commercial licence or substitute an Apache-2.0 worker. Recorded as `DECISIONS.md` D-06.

## B-04 — No text-format PC-agent training corpus exists (research gap)

**Symptom:** Every surveyed desktop/OS dataset ships screenshots plus pyautogui actions, not
typed function calls with observations. `playwright-mcp-toolcalling` (MIT) is the closest but
publishes no tool schemas.
**Impact:** the first SFT teaches tool-use discipline and the LFM3-native serialisation, not
Windows-specific tool names. Stated plainly in the results.
**Human action needed:** none for this milestone. Recommended next data investment is
documented in `DATASET_REGISTRY.md`.

## B-05 — Stock-image torchao is too old for peft (resolved in code)

**Symptom:** the Kaggle image ships `torchao 0.10.0`. `peft 0.21.2` calls
`is_torchao_available()`, which raises `ImportError` for any version below `0.16.0` instead
of returning False, so attaching a LoRA adapter fails before training starts.
**Resolution:** `smf_sft.ensure_lora_environment()` uninstalls the unusable package — nothing
in this project uses torchao — verifies it is no longer importable, clears peft's cached
check, and records `{torchao_installed, action, pip_rc}` in `lora_setup.json`. The CPU
dry-run exercises this path; `tests/test_sft.py` pins the version decision.
**Residual risk:** a future image that ships torchao ≥ 0.16.0 is left untouched and the
repair becomes a no-op; an image without torchao is also a no-op.
**Human action needed:** none.

## Not a blocker, but worth stating

- No paid compute was used, and no paid fallback exists in any script.
- Nothing was made public: the bench dataset and all kernels are private.
- No credential was read, printed or written by this project. `KAGGLE_CONFIG_DIR` is
  `D:\admin\code\secrets\kaggle`, which is used by the Kaggle CLI for OAuth state.
