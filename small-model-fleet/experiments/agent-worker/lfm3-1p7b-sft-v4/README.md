# Worker SFT v4 — LFM3-1.7B + LoRA (DEPRECATED, never run)

**Status: deprecated 2026-12-10.** This experiment was never executed successfully. It has no
evidence directory and is not in `experiments/registry.json`. The kernel files are kept for
history; **do not push them**.

## Why it cannot run as tracked

- `kernel/run.py` calls
  `DV4.manifest_v4(train_recs, val_recs, prep_stats, sources_meta, seed=..., token_stats={...})`,
  but `manifest_v4` in `smf_data_v4.py` has no `token_stats` parameter. Fails with
  `TypeError: manifest_v4() got an unexpected keyword argument 'token_stats'` in stage A,
  before training.
- `kernel/run.py` calls `DV4.parse_calls_v3(...)` for the audit samples, but `smf_data_v4.py`
  does not define or export that name. Fails with `AttributeError`.
- `kernel/smf_data_v4.py` does `import smf_data_v3 as V3`, but `smf_data_v3.py` is tracked only
  under `../lfm3-1p7b-sft-v3/kernel/`. This kernel's `kernel-metadata.json` declares
  `code_file: run.py` and no `kernel_sources`, so the dependency is not part of this kernel.
- `kernel/run.py` carries roughly 230 lines of inlined **v3** helpers
  (`parse_calls_v3`, `validate_conversation_v3`, `normalise_hermes_v3`, `build_dataset_v3`,
  `to_prompt_completion_v3`, `prepare_tokenised_v3`) under a comment that used to claim they
  were the v4 pipeline. Nothing calls them; they are now explicitly labelled as dead code.
- `kernel/smf_data_v4.py` is a stale copy of the maintained `src/smf_data_v4.py` (the two files
  differ), so fixing the kernel copy would diverge further from the module the rest of the
  project uses.

## What was still fixed here

The two defects copied from the v1 driver were fixed in this driver as well, for consistency
even though the experiment is deprecated: stage D now subtracts the pilot steps from the epoch
budget and records `effective_steps` / `effective_epochs`, and a passing pilot gate now gets a
derived reason instead of the stale `"pilot run failed"` string.

## Reviving it

1. Use the mounted bench dataset's `smf_data_v4` (like v1/v3 use `smf_data`), not a kernel-local
   copy, and fix the `manifest_v4(..., token_stats=...)` and `parse_calls_v3` call sites.
2. Remove the dead inlined v3 block.
3. Add a registry entry and run the CPU dry-run path before spending GPU quota.
4. Re-validate the data module itself: the v2 audit of `smf_data_v4` recorded several
   silent-behaviour defects (xLAM `limit` ignored, rejected Hermes rows still kept, hard-coded
   quality rates), so a v4 run needs those resolved or explicitly accepted first.
