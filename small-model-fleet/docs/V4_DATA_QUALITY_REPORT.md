# SFT v4 data quality report

> **Superseded (2026-12-10).** Historical V4-era measurement (2026-11-21) of the xLAM+Hermes
> build only. Current corpus quality evidence: `SMF_PHASE12_QUALITY_AUDIT.md` and
> `DATASET_INVENTORY.md`. Kept for the record.

Date: 2026-11-21. Live V4 build against the real pinned xLAM and Hermes blobs in
`D:\tmp\small-model-fleet\data-cache`.

## Measured V4 quality

Source data:

- xLAM: `lockon/xlam-function-calling-60k` @ `26d14ebfe18b1f7b524bd39b404b50af5dc97866`, CC-BY-4.0.
- Hermes: `NousResearch/hermes-function-calling-v1` @ `dae3e1d28cfbcf4b915c04ea1e072030529b4bda`, Apache-2.0.

V4 build:

- Total accepted records: **58,172**
- Train/val: **54,682 / 3,490**
- Source distribution:
  - xLAM: **57,184**
  - Hermes v4: **988**
- Final target kinds:
  - Ordinary final answers: **988**
  - Tool calls: **57,184**
  - Explicit finish actions: **0**
  - Explicit ask_user actions: **0**
- Observations: **927**
- Error observations: **71**
- Multi-step records: **0** in the real cached build; public Pi/terminal additions are planned for V4.
- Rejected records: **3,735**
  - invalid args: 2,455
  - final tool observation: 163
  - orphan tool: 10
  - no tools: 61
  - duplicate: 1,046

## Quality assessment

- **Tool selection signal is strong:** 57,184 xLAM tool-call targets.
- **Ordinary final answer coverage is weak:** only 988 Hermes final answers; most public trajectory data is tool-call-heavy.
- **Explicit finish/ask coverage is zero in the current real build:** planned V4 additions must supply these.
- **Observation coverage is thin:** 927 observations, 71 error observations.
- **Multi-step coverage is absent in the real build:** Pi coding, terminal, and computer-use trajectories are not yet ingested.
- **Rejection rate is explainable:** many xLAM invalid-arg rejects are duplicate/invalid third-party schemas; Hermes rejects are parser gaps and observation handling.

## Comparison with V2/V3

From `docs/V3_EVALUATION.md`:

- V2 had 777 finish-after-observation targets and 4 false-completion steps in evaluation.
- V3 had 0 false-completion steps but reduced case success, tool selection, argument validity, and parse validity.
- V4 plan targets:
  - preserve ordinary finals,
  - add real trajectories,
  - add explicit finish/recovery,
  - rebalance behaviors,
  - avoid synthetic data.

## Quality thresholds

Proposed gates before V4 training:

- ≥ 95% of source tool calls parse as valid LFM3 XML or Hermes JSON.
- ≤ 5% invalid-args rejection on real source rows.
- ≥ 200 ordinary final answers.
- ≥ 500 explicit finish/ask_user targets where public data supports them.
- ≥ 1,000 multi-step observations from public trajectories.
- 0 benchmark contamination.
- Splits reproducible with seed 7.

## Evidence

- `D:\tmp\small-model-fleet\v4_quality_report.json`
- `docs/V4_DATA_PIPELINE_DESIGN.md`
- `docs/AGENT_DATASET_RESEARCH.md`
- `docs/V4_TRAINING_CORPUS.md`
