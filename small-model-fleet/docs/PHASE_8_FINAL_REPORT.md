# Phase 8 — Final report (real-trajectory + distillation factory)

> **Historical record (2026-12-10).** Phase 8 was superseded by the Phase 12 corpus and the
> current policy. Its V5 corpus is 99.997% quarantined sources. Current sources:
> `SMF_DATASET_POLICY_V1.md`, `DATASET_INVENTORY.md`, `PROJECT_STATUS.md`.

Generated 2026-11-22. Mission brief: discover → license → quality → behavior → tool
mapping → mixing study → distillation design → validation → proposed corpus.
No GPU, no pushes, no training, no teacher calls (per constraints).

## Outcome

1. **Hugging Face dataset discovery (real-trajectory focus):**
   `src/hf_discovery.py` — 226 datasets from category searches + seed list;
   ranked catalog `DATASET_CATALOG.json` (`DATASET_DISCOVERY.md` table).
2. **License audit:** `DATASET_LICENSE_AUDIT.md` — 106 approved/conditions;
   exclusions documented (`RESEARCH_ONLY`, `REJECTED`, `UNKNOWN`, synthetic flags).
3. **V5 corpus build (real trajectories):** `tools/build_corpus_v5.py` —
   `v5_corpus.jsonl` (149,451 records), `v5_manifest.json`, `corpus_stats.json`.
   Sources: `pi_thomas` (5), `pi_maxdevv` (3,389), `fable5` (146,057).
   Adapters: `smf_data_v5.adapt_pi_sessions` (thomas + MaxDevv shapes),
   `smf_data_v5.adapt_fable5`. ToolBench excluded: generic API namespace
   (documented in `TOOL_NAMESPACE_COVERAGE.md`).
4. **Behavior coverage:** `BEHAVIOR_COVERAGE.md` (Phase 8 working-tree artifact; not tracked
   in this repository) — finish = 0, ask_user = 0
   (GAP documented), multi_step = 1,166, recovery = 1,092, error_obs = 4,033.
5. **Tool namespace mapping:** `TOOL_NAMESPACE_COVERAGE.md` — 14 PC-agent tools
   with source mappings; `select_range` (thomas) intentionally unmapped.
6. **Quality:** `DATASET_QUALITY_AUDIT.md` (dedupe, trajectory-level split,
   structure/arg validation, score stats) + `v5_quality_scores.json`.
7. **Mixing study:** `DATASET_MIXING_STUDY.md` — 5 reproducible plans,
   simulated against V5 coverage.
8. **Teacher distillation architecture:** `DISTILLATION_ARCHITECTURE.md`
   (off-policy workflow, on-policy/self/logit designs, provider interface),
   `TEACHER_SELECTION.md` (candidates, recommendations), `DISTILLATION_QUALITY.md`
   (scoring, verification layer design, SmartAD-style filtering).
9. **Experiment plan:** `EXPERIMENT_PLAN.md` — ablations E0–E7, completion-signal
   sequencing, verification, repro.
10. **Tests:** `tests/test_data_v5.py`, `tests/test_hf_discovery.py` (offline).
11. **Manifest:** `MANIFEST.sha256`; `recovery_manifest.json` updated (v5).
12. **Repro:** `py -3.12 src\hf_discovery.py`, `py -3.12 tools\build_corpus_v5.py`,
    `py -3.12 tools\phase8_docs.py` (not present in this repository checkout; it lived in the
    Phase 8 working tree), `py -3.12 tools\run_local_tests.py`.

## V5 corpus stats (committing to this build)

- Records: 149,451 (train 140,484 / val 8,967)
- Source mix: pi_thomas 5 / pi_maxdevv 3,389 / fable5 146,057 (99.98% of records)
- Behavior: finish 0, ask_user 0, multi_step 1,166, recovery 1,092,
  verification_after_write 0, destructive 1,413
- Quality: mean 0.764, min 0.571, max 1.0

## Decision gates (H: final readiness)

| Gate | Finding | Decision |
|---|---|---|
| A: Data quality | Structure/args/dedupe clean (0 invalid args, 0 invented tools) | **ok** |
| B: Behavioral coverage | finish = 0, ask_user = 0 (documented); multi_step/recovery real | **blocking gap** — see Step 0 of `EXPERIMENT_PLAN.md` |
| C: Tool compatibility | `fs_read` (4,361), `shell_run` (3), `fs_write` (12), `fs_list` (13), `screenshot` (6), `ui_type` (4); 12/14 bench tools uncovered | improving but large gaps |
| D: Distillation readiness | architecture + verification design + teacher selection; executor `tools/sandbox` = design only | **design ready** |
| E: Execution verification | sandbox design + verifier-annotated scenarios | design ready |
| F: Training readiness | V5 + completion gap; E1/E2/E5/E6 ablations = next | **NOT_READY without B fix** |

## Deliberate exclusions (no invented evidence)

- ToolBench (API namespace mismatch; documented in `TOOL_NAMESPACE_COVERAGE.md`).
- All synthetic datasets (`is_synthetic` flagged; catalog notes).
- Benchmarks, frozen suites untouched (`git ls-files` clean for bench/; no writes).

## License actions needed before using the corpus

1. `DATASET_LICENSE_AUDIT.md` approvals review; note `CC-BY-4.0` items are
   research/internal — product risk flagged in `BEHAVIOR_COVERAGE.md`/`EXPERIMENT_PLAN.md`.
2. Phase 7 finding re-verified: V3 root cause = V2 finish-over-rendering; V5 avoids it by preserving ordinary finals (documented).

## Next authorized steps

1. Run teacher validation (E0, bounded).
2. Close completion gap (Step 0).
3. Run E1/E2/E4 CPU dry-runs.
4. GPU V6 pilot after mixture sign-off (`EXPERIMENT_PLAN.md`).

## Artifacts index (phase-8 dir)

`DATASET_CATALOG.json`, `DATASET_DISCOVERY_STATS.json`, `DATASET_DISCOVERY.md`,
`DATASET_LICENSE_AUDIT.md`, `DATASET_QUALITY_AUDIT.md`, `BEHAVIOR_COVERAGE.md`,
`TOOL_NAMESPACE_COVERAGE.md`, `TEACHER_SELECTION.md`, `DISTILLATION_ARCHITECTURE.md`,
`DISTILLATION_QUALITY.md`, `EXPERIMENT_PLAN.md`, `DATASET_MIXING_STUDY.md`,
`v5_manifest.json`, `v5_corpus.jsonl`, `v5_quality_scores.json`, `v5_rejected.json`,
`corpus_stats.json`, `doc/`, `recovery_manifest.json` (updated).

Note: the corpus uses `v4` schema_version strings (V4 canonical shape reused);
`smf_data_v5` extensions (behavior coverage, namespace matrix, quality, plans)
are versioned `v5`. The freeze policy allows new versioned artifacts
(`manifest_v5`, `v5_corpus.jsonl`) without touching `V4`/`V3`/`V2` outputs.
