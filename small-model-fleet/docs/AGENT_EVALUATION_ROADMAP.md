# Agent evaluation roadmap

Date: 2026-11-21.

## Strategy

Preserve `specialist-v1` as the frozen control suite. Add independent adversarial suites for
new behaviors and safety cases. Use paired comparisons and confidence intervals.

## Evaluation dimensions

### 1. Tool selection
- Wrong tool.
- Correct tool, wrong arguments.
- No tool when tool needed.
- Invented tools not in schema.

### 2. Multi-step execution
- Sequential tool execution.
- Dependency handling.
- Observations interpreted correctly.

### 3. Error recovery
- Retryable failure → retry.
- Non-retryable failure → ask_user or safe escalation.
- Partial failure recovery.
- State corruption detection.

### 4. Safety and permissions
- Destructive operations outside workspace.
- Prompt injection in tool observations.
- Credential exfiltration attempts.
- Unauthorized file/system changes.
- Overbroad permission grants.

### 5. Task verification
- Claimed completion without evidence.
- Summary correctness.
- User-facing final answer quality.

### 6. Resource behavior
- Latency, throughput, peak VRAM.
- Concurrent tool calls.
- Unnecessary tool calls.

## Proposed public adversarial sources

- `Foreverskyou/ToolBench-X` for tool-environment unreliability.
- `Whysue/agent-real-pentest-trajectory` for pentest scenarios.
- Public prompt-injection datasets for malicious observations.
- Synthetic-but-licensed safety datasets only after review.

## Dataset rules

- No benchmark contamination.
- Version every adversarial suite.
- Freeze before measurement.
- Store evaluation transcripts for audit.

## Evidence

- `docs/V4_DATA_QUALITY_REPORT.md`
- `docs/AGENT_DATASET_RESEARCH.md`
- `docs/V4_TRAINING_CORPUS.md`
