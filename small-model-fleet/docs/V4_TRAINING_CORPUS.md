# Proposed SFT v4 training corpus

> **Superseded (2026-12-10).** This 2026-11-21 proposal predates the V6/Phase 12 corpus. The
> current data policy is `SMF_DATASET_POLICY_V1.md` and the current corpus status is in
> `DATASET_INVENTORY.md` / `PROJECT_STATUS.md`. Kept for history; do not treat it as current.

Date: 2026-11-21. This is a data-only proposal. No GPU job or kernel push is proposed.

## Base corpus

| Source | Records | License | Status |
|---|---:|---|---|
| Existing LFM3 SFT v2/V3 base | 3,161 | LFM Open License v1.0 | existing |
| xLAM mirror | 2,325 | CC-BY-4.0 | existing |
| Hermes | 836 | Apache-2.0 | existing; V3 transformation applied |

## V4 additions from real public trajectories

| Source | Target records | License | Behaviors targeted |
|---|---:|---|---|
| `thomasmustier/pi-computer-use-sessions` | 1,000 | MIT | PC-agent coding, multi-step, observation use, error recovery, permission, clarification |
| `MaxDevv/real-pi-coding-agent-traces-sessions` | 1,500 | Other | Real coding-agent trajectories, error recovery, multi-step |
| `TMaxxx/agent-task-terminal-lego-15k-v1.1` | 2,000 | Apache-2.0 | Terminal tool selection, structured args, multi-step |
| `nvidia/Nemotron-RL-Agentic-Terminal-Pivot-v1` | 500 | CC-BY-4.0 | Terminal decision points, tool selection |
| `markov-ai/computer-use` | 500 | CC-BY-NC-4.0 | Real computer-use trajectories; non-commercial only |
| `Adorg/ToolBench` | 500 | Apache-2.0 (disputed - see `DATASET_REGISTRY.md`) | General tool-use base, multi-step |

## Target V4 composition

> **Unresolved arithmetic (flagged 2026-12-10).** The numbers below cannot all be honoured:
> base 6,322 + additions 6,000 = 12,322, but the Total row says 7,500, and the category rows
> sum to 10,800. No note in this file (or in the V4 evidence it cites) says that the additions
> are a pool to sample from, or that the category rows are overlapping multi-label targets -
> either would explain the difference, but neither is documented. Treat the per-category
> targets as aspirations, not a buildable composition, until the author reconciles them.

| Category | Target | Notes |
|---|---:|---|
| Total records | 7,500 | |
| Correct tool selection | 3,500 | xLAM, terminal, PC-agent traces |
| Multi-step tool execution | 2,000 | PC-agent and terminal trajectories |
| Observation interpretation | 1,000 | Hermes/Pi trajectories with real observations |
| Correct argument construction | 700 | terminal/ToolBench/PC-agent arguments |
| Ordinary final answers | 500 | real final reports preserved as assistant text |
| Explicit finish actions | 500 | only from public real completion patterns; not synthetic |
| Error recovery | 400 | Pi/Hermes error trajectories, non-synthetic |
| Retry decisions | 300 | timeout/error retry behavior from real traces |
| Clarification requests | 300 | ask_user-like behavior from real traces |
| Permission compliance | 300 | permission/safety patterns from real traces |
| Task verification | 300 | successful observation + concise summary/finish |
| Other tool calls | 600 | xLAM/terminal calls not in higher categories |
| Safety/refusal examples | 400 | direct answer without tool where appropriate |

## Transformation changes

1. Use `src/smf_data_v4.parse_calls_v3`, which parses both LFM3 XML and Hermes JSON-in-`<tool_call>`.
2. For public Pi/Hermes traces, preserve successful final answers as assistant text.
3. For terminal/ToolBench traces, normalize to the LFM3 tool namespace where the names map clearly.
4. Only create `finish` when the source represents completion, e.g. successful final summary or task verification.
5. Keep tool observations as `role=tool`; never train on observation-as-assistant.
6. Add explicit `ask_user` examples only when the source says the user must be asked; do not invent questions.
7. Use the existing completion window and prompt cap; adjust only if real traces require it.

## Exclusions

- Synthetic: GurkanOz, CompassioninMachineLearning, igidn, williamTLmiller.
- Non-commercial: exclude for commercial use; for research, CC-BY-NC-4.0 is okay if usage stays non-commercial.
- Windows-specific names: no licensed public corpus found; do not invent them.
- Frozen specialist-v1: excluded from training and hyperparameter selection.
- Duplicates and training/benchmark overlap: remove with dedupe and leakage checks.

## Licenses and revisions

- xLAM mirror: `lockon/xlam-function-calling-60k`, revision `26d14ebfe18b1f7b524bd39b404b50af5dc97866`, CC-BY-4.0.
- Hermes: `NousResearch/hermes-function-calling-v1`, revision `dae3e1d28cfbcf4b915c04ea1e072030529b4bda`, Apache-2.0.
- Pi sessions: `thomasmustier/pi-computer-use-sessions`, MIT.
- Real Pi sessions: `MaxDevv/real-pi-coding-agent-traces-sessions`, Other.
- Terminal tasks: `TMaxxx/agent-task-terminal-lego-15k-v1.1`, Apache-2.0.
- Terminal decisions: `nvidia/Nemotron-RL-Agentic-Terminal-Pivot-v1`, CC-BY-4.0.
- Computer use: `markov-ai/computer-use`, CC-BY-NC-4.0.
- ToolBench: `Adorg/ToolBench`, Apache-2.0 **claimed here but recorded as "none declared" /
  REJECT in `DATASET_REGISTRY.md`, with no entry in `dataset_decisions.json`** - do not ingest
  until that is resolved.

## Expected improvements

- Reduce false completion: preserve ordinary final answers and stop adding synthetic finish-after-observation examples.
- Improve multi-step recovery: add real error trajectories; retry/ask on timeout/error.
- Improve tool selection and arguments: add real PC-agent coding and terminal trajectories.
- Improve safety: add explicit permission/safety examples from real trajectories and benchmark-safe patterns.
- Keep case success competitive: train on successful real trajectories, not synthetic noise.

## Remaining risks

- Pi coding data is MIT/Other, not Windows; require filtering and namespace adaptation.
- Some terminal tool names are CLI/shell, not PC-agent browser/file tools; add hand-authored generic mappings.
- Public recovery data is sparse; V4 may improve recovery but not guarantee case-success parity.
- LFM3-1.7B is small; it may still struggle with rare finish/ask decisions.

## Evidence

- `D:\tmp\small-model-fleet\v4_quality_report.json`
- `D:\tmp\small-model-fleet\phase-6-research\PROPOSED_TRAINING_CORPUS.md`
- `D:\tmp\small-model-fleet\sft-v3-investigation\target_distribution.json`
- `D:\tmp\small-model-fleet\sft-v3-investigation\v3_target_distribution.json`
