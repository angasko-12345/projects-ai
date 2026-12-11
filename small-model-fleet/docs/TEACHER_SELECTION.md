# Teacher selection (Phase 8, discovery-first)

> **Superseded as current guidance (2026-12-10).** Historical Phase 8 candidate list. Current
> data policy: `SMF_DATASET_POLICY_V1.md`; teacher-generated data is not authorized.

Generated 2026-11-22. No teacher was called in this milestone (no GPU, no API credits).

Hosted and open-weight teacher candidates, from `DATASET_CATALOG.json` plus
`phase-6-research/ALTERNATIVE_WORKER_MODELS.md`:

| Candidate | Type / size | Tool-use reliability | Notes |
|---|---|---|---|
| `google/asimov_agentic`, `nvidia/Nemotron-SFT-Agentic-v2/v4` | hosted/open | high | nemotron agentic SFT models - good tool-calling, large; compare against other options |
| `hanzoai/zen-agentic-dataset`, `interstellarninja/json-mode-agentic` | open | medium | targeted at tool-calling JSON mode; small |
| `openbmb/UltraData-SFT-Agent-2609` | open, ~20k × variants | medium-high | agentic SFT dataset, not a teacher per se - see candidate ranking in `EXPERIMENT_PLAN.md` |
| `Qwen/Qwen3.5-4B` (existing fleet planner) | open | high (planner; worker behaviour unverified) | reuse the proven fleet planner as teacher #1 candidate |
| `deepseek-ai/DeepSeek-V3.2` (check license/availability) | open | high | long-horizon reasoning; the licence on the model card has varied across versions - must be verified per version before use |
| `moonshotai/Kimi-K2-Instruct`, `z-ai/GLM-4.6` | open | high | good tool-use; verify licence and context window |
| `moonshotai/Kimi-K3-Coding` (`greghavens/kimi-k3-coding-and-debugging-traces` in catalog) | open coding | high | coding-specialised; check license (catalog: APPROVED) |
| `anthropic/claude-opus-4-5` / `openai/gpt-5.5` (via API, if a key is available) | hosted | very high | our own curated Pi data (thomas/maxdevv) came from these models, and the V2 finetune issues traced back to their behaviour - strong teacher candidates for verification work |

Selection criteria used here: (1) teacher reliabilty on the frozen specialist-v1
suite (base model + tool calls), (2) tool namespace compatibility with the 14 PC-agent
tools (see `TOOL_NAMESPACE_COVERAGE.md`), (3) licence (APPROVED for research/internal
use per `DATASET_LICENSE_AUDIT.md`), (4) long-context (≥64k) and multi-step execution
reliability, (5) practical cost/rate limits for the planned execution count.

**Recommended:** primary teacher = an open-weight agentic model available in Kaggle-GPU
terms or a hosted model with a usable API key. Since V2/V3 regressions were partly the
result of training on Claude/GPT behaviours (the Pi traces were Claude/GPT-driven),
the teacher must be validated against the frozen suite first: the evaluation loop in
`EXPERIMENT_PLAN.md` requires the teacher to beat the LFM3-1.7B baseline on specialist-v1
with tool selection + argument validity ≥ +10 pp before its trajectories are used
extensively.

**Note on self-distillation:** see `DISTILLATION_ARCHITECTURE.md` — Qwen3.5-4B is already
a fleet model; using it as teacher for the worker is only valuable if it beats LFM3-1.7B
on the suite.

## Where real teacher behaviour exists today

The V5 corpus contains real traces from Claude/GPT (thomas + MaxDevv). These are not
self-distillation from LFM3, but they are teacher-generated in the practical sense and
must be marked as such (they are real trajectories — recorded sessions — not synthetic).

## Expected quality gates before scaling up

- Teacher passes: ≥8/22 cases, ≥75% tool selection, on specialist-v1 via the
  baseline-vs-adapter comparison (`docs/BENCHMARK_RESULTS.md` style).
- Teacher tool-call rate ≥80% on validation samples; observation presence ≥100%.
- Teacher correctness on 30 hand-checked verifier-annotated scenarios.
