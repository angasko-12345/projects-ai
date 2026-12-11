# Public agent-training dataset research

> **Superseded (2026-12-10).** Historical 2026-11-21 research. Later audits re-read every
> candidate: see `DATASET_EXPANSION_REPORT.md`, `DATASET_INVENTORY.md` and
> `SMF_DATASET_POLICY_V1.md`. Several candidates recommended here are now quarantined or
> excluded.

Date: 2026-11-21. No dataset was ingested automatically. All candidates are research only.

## Current data limitations

The existing V2/V3 corpus is mostly web/API function-calling plus a small Hermes subset with
observations. It underrepresents:

- real PC-agent coding sessions,
- real terminal/desktop execution,
- real computer-use trajectories,
- explicit finish/ask_user actions,
- error-recovery and retry traces.

## Serious real-trajectory candidates

| Dataset | Host | Licence | Size / format | Observed content |
|---|---|---|---|---|
| `thomasmustier/pi-computer-use-sessions` | HF | MIT | real Pi session JSONL | user/tool/result/model events; real PC-agent coding traces; inspect for error/retry/recovery patterns. |
| `MaxDevv/real-pi-coding-agent-traces-sessions` | HF | Other | real Pi sessions, 21 sources | real human-AI coding trajectories; useful for observation and error recovery. |
| `TMaxxx/agent-task-terminal-lego-15k-v1.1` | HF | Apache-2.0 | 15,048 terminal tasks | terminal tool calls with ground truth and messages; strong real terminal-agent base. |
| `nvidia/Nemotron-RL-Agentic-Terminal-Pivot-v1` | HF | CC-BY-4.0 | ~31k terminal decision points | terminal decisions from successful trajectories; good generic terminal data. |
| `markov-ai/computer-use` | HF | CC-BY-NC-4.0 | 160 OSWorld trajectories, ~1,378 steps | real computer-use trajectories with successful agent behavior; non-commercial; not Windows-specific. |
| `Adorg/ToolBench` | HF | Apache-2.0 | large real ToolBench corpus | general tool-use data; not desktop-specific. |
| `Foreverskyou/ToolBench-X` | HF | Other | benchmark | tool-environment unreliability benchmark; use for evaluation, not training. |

## Additional discovery passes

Searches for `agent trajectory`, `coding agent`, `terminal agent`, `computer use`,
`error recovery`, `desktop automation`, `tool use`, `PC-agent`, and similar terms surfaced
more candidates. The serious ones are recorded above. Notable additional candidates include:

- `birgermoell/terminal-agent-sft-mix` — 47,986 mixed terminal-agent rows.
- `whysue/agent-real-pentest-trajectory` — real pentest agent trajectories (MIT).
- `WebArena-Pro/neurips_2026_traces_coding_agents` — coding-agent traces from multiple models.
- `Nexlab/fable5-agentic-coding-sft` — curated coding-agent trajectories.
- `keplerccc/agentic-robotics-coding-traces` — robotics coding traces.

None of these were used yet; they are candidates.

## Synthetic / non-compatible candidates

| Dataset | Why excluded or caution |
|---|---|
| `GurkanOz/tool-failure-recovery-trajectories` | synthetic, Apache-2.0, excluded by milestone. |
| `CompassioninMachineLearning/agentic-tool-recovery-sft` | synthetic, CC-BY-4.0, excluded by milestone. |
| `williamTLmiller/tool-use-agent-trajectories-error-recovery` | synthetic, CC-BY-NC-4.0, non-commercial, excluded by milestone. |
| `Necent/llm-jailbreak-prompt-injection-dataset` | prompt-injection/jailbreak, not agent task trajectories. |
| `markov-ai/computer-use-large` | 12,300 hours of screen recordings, not text trajectories. |
| `SmallCache/Multi-turn-tool-calling` | too little metadata; research candidate only. |

## Compatibility assessment

- **Real PC-agent coding:** Pi sessions, real Pi coding traces, and coding-agent trajectories.
- **Terminal:** TMaxxx terminal tasks, Nemotron terminal decisions, terminal SFT mixes.
- **Computer use:** OSWorld-style real computer-use trajectories, but not Windows.
- **General tool use:** ToolBench, xLAM, Hermes.
- **Recovery:** sparse in real public data; public synthetic options excluded.

## Recommended next data investment

Priority order:

1. Real Pi coding sessions and terminal agent trajectories for SFT v4.
2. A small amount of explicit finish/ask/recovery behavior derived from benchmark-safe patterns or real traces.
3. OSWorld/computer-use data for generic computer-use behavior, with licensing review.
4. Keep the frozen specialist-v1 benchmark entirely separate.

## Evidence

- `D:\tmp\small-model-fleet\phase-6-research\AGENT_DATASET_RESEARCH.md`
- `D:\tmp\small-model-fleet\phase-6-research\AGENT_DATASET_COMPARISON.json`
- `D:\tmp\small-model-fleet\sft-v3-investigation\public_datasets_report.md`
- `D:\tmp\small-model-fleet\sft-v3-investigation\public_datasets_selected.json`
- `D:\tmp\small-model-fleet\sft-v3-investigation\public_datasets_api/`
