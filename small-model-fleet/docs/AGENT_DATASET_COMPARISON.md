# Agent dataset comparison

> **Superseded (2026-12-10).** Historical 2026-11-21 comparison. Later audits re-read every
> candidate: see `DATASET_EXPANSION_REPORT.md`, `DATASET_INVENTORY.md` and
> `SMF_DATASET_POLICY_V1.md`. Several recommendations here (MaxDevv, markov-ai, ToolBench) are
> now quarantined, excluded or unresolved.

Date: 2026-11-21. Candidate evaluation is qualitative and based on API metadata, dataset cards,
and representative samples where available. No ingestion or benchmark use.

| Dataset | Type | License | Real vs simulated | Multi-step | Error recovery | Assistant final | Permission | Windows compatible | Recommendation |
|---|---|---|---|---|---|---|---|---|---|
| `thomasmustier/pi-computer-use-sessions` | coding-agent traces | MIT | real | yes | yes | yes | yes | low/general | strong real PC-agent coding candidate |
| `MaxDevv/real-pi-coding-agent-traces-sessions` | coding-agent traces | Other | real | yes | yes | yes | yes | low/general | broad real coding-agent corpus |
| `TMaxxx/agent-task-terminal-lego-15k-v1.1` | terminal tasks | Apache-2.0 | real | yes | limited | yes | yes | low/general | real terminal-agent SFT base |
| `nvidia/Nemotron-RL-Agentic-Terminal-Pivot-v1` | terminal decisions | CC-BY-4.0 | real | yes | limited | yes | yes | low/general | real terminal decision corpus |
| `birgermoell/terminal-agent-sft-mix` | terminal SFT mix | mixed permissive/Apache | real | yes | yes | yes | yes | low/general | broad terminal SFT mix |
| `markov-ai/computer-use` | computer-use trajectories | CC-BY-NC-4.0 | real | yes | yes | yes | limited | no | real computer-use, non-commercial only |
| `Adorg/ToolBench` | tool-use | Apache-2.0 | real | yes | limited | yes | yes | no | strong general tool-use base |
| `Foreverskyou/ToolBench-X` | benchmark | Other | benchmark | yes | yes | yes | yes | no | evaluation, not training |
| `GurkanOz/tool-failure-recovery-trajectories` | tool failure recovery | Apache-2.0 | synthetic | yes | yes | yes | no | no | excluded: synthetic |
| `CompassioninMachineLearning/agentic-tool-recovery-sft` | tool failure recovery | CC-BY-4.0 | synthetic | yes | yes | yes | no | no | excluded: synthetic |
| `igidn/tool-failure-recovery` | tool failure recovery | MIT | synthetic/harness | yes | yes | yes | no | no | excluded: synthetic |
| `williamTLmiller/tool-use-agent-trajectories-error-recovery` | tool failure recovery | CC-BY-NC-4.0 | synthetic | yes | yes | yes | no | no | excluded: synthetic and non-commercial |

## Selection recommendation

1. **Best real coding candidates:** `thomasmustier/pi-computer-use-sessions`,
   `MaxDevv/real-pi-coding-agent-traces-sessions`.
2. **Best terminal candidates:** `TMaxxx/agent-task-terminal-lego-15k-v1.1`,
   `nvidia/Nemotron-RL-Agentic-Terminal-Pivot-v1`.
3. **Best real computer-use candidate:** `markov-ai/computer-use`, with explicit non-commercial review.
4. **Best general tool-use base:** `Adorg/ToolBench`.
5. **Best evaluation data:** `Foreverskyou/ToolBench-X`.

## Evidence

- `D:\tmp\small-model-fleet\phase-6-research\AGENT_DATASET_RESEARCH.md`
- `D:\tmp\small-model-fleet\phase-6-research\AGENT_DATASET_COMPARISON.json`
- `D:\tmp\small-model-fleet\sft-v3-investigation\public_datasets_selected.json`
- `D:\tmp\small-model-fleet\dataset-samples\pi-computer-use-sessions\sample.jsonl`
- `D:\tmp\small-model-fleet\dataset-samples\markov-ai-computer-use\train-00000-of-00016.parquet`
