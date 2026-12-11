# Distillation architecture (Phase 8)

> **Superseded as current guidance (2026-12-10).** Historical Phase 8 design. The current data
> policy is `SMF_DATASET_POLICY_V1.md`; nothing here authorizes teacher-generated data
> (`teacher_generated` remains an empty, non-authorized partition).

Generated 2026-11-22. Design only — no teacher calls in this milestone.

## Off-policy distillation (primary design)

Full workflow, step by step, using the existing fleet infra:

1. **Task selection** — from the V5 corpus (real trajectories) or the phase-6
   `NEXT_EXPERIMENT_PROPOSAL.md`-style spec: one user objective + allowed PC-agent tools.
2. **Teacher prompt** — canonical system prompt for the 14 PC-agent tools, behavior
   requirements from `BEHAVIOR_COVERAGE.md` (a Phase 8 working-tree artifact, not tracked in
   this repository): finish on success, ask_user when blocked,
   multi-step with observation interpretation; no fabricated completion.
3. **Teacher action generation** — teacher chooses tool calls from the real tool
   definitions (see `TOOL_NAMESPACE_COVERAGE.md`).
4. **Execution in isolation** — run the actions through the local sandbox
   (`tools/sandbox` extension required): whitelisted commands, filesystem isolation under
   `D:\sandbox`, timeout + resource caps. Never run untrusted dataset commands.
5. **Observation recording** — capture stdout/stderr/exit codes as canonical `tool`
   messages (right-padded role=tool messages, `-100` prompt masking as in V4).
6. **Teacher continuation** — on error/retry, the teacher produces the next call; on
   success it produces a final answer. Permission violations are recorded.
7. **Independent verification** — the verification layer (`DISTILLATION_QUALITY.md`):
   file assertions, state comparisons, test execution.
8. **Scoring** — `smf_data_v5.quality_score_trajectory` (structure, final target,
   args, obs, error recovery, safety).
9. **Canonicalization** — map to the V4/V5 schema via the Pi/fable5 adapters' patterns.
10. **Provenance + partition tagging** — teacher + model + spec + version in `meta`;
    partition `teacher_generated` (synthetic) or `real_trajectory`; verification record.
11. **Accept/reject** — verified trajectories enter the corpus; unverified are quarantined.

## On-policy distillation (future design)

1. Student attempts a task on its own trajectory.
2. Teacher evaluates the student's actions turn-by-turn (no texts).
3. Teacher points out mistakes + proposes corrections (targeted supervision).
4. Independent verifier checks the final result.
5. Repeat with student-owned mistakes emphasized; require improvement thresholds.

## Self-distillation (future design)

- Multiple candidate attempts from the student; rank by `quality_score_trajectory`;
  pick the best; require ≥2 variants to differ on ≥50% of action sequences (diversity
  check). Self-generated data goes in the `synthetic` partition; unverified examples
  never enter trusted partitions.

## Logit-based knowledge distillation (feasibility)

- Requires: teacher+student tokenizer compatibility (same family), logit access
  (vLLM/SGLang), CPU/GPU memory for the teacher, Kaggle GPU constraints.
- Assessment: not currently practical — LFM3-1.7B is a local open-weight model; an
  external teacher would need API access with teacher access to the same 14 tools.
  Black-box distillation (this document) is the supported baseline; logit distillation
  is a candidate for later when a compatible teacher/student pair exists.

## Provider-independent teacher interface

```python
class TeacherProvider(Protocol):
    name: str                                          # e.g. "openai-codex", "anthropic", "local-teacher"
    def generate(self, task: dict, tools: list[dict]) -> list[dict]: ...  # student actions as calls
    def generate_observations(self, actions: list[dict]) -> list[dict]: ...  # tool results
```

`generate()` returns the full action sequence; `generate_observations()` maps to tool
observations. Implementations: `TeacherOpenAICodex`, `TeacherAnthropic`, `TeacherLocalVLLM`.
The off-policy pipeline above consumes only this interface — no provider-specific logic.

## Teacher dataset-objective alignment

Teacher prompts must require: complete trajectories with observations (no ended-on-tool),
explicit finish on success, ask_user on blocked ambiguity, validation of args against the
canonical namespace, and final verification. This closes the V3 class of regressions:
teachers that terminate early get filtered out by the verifier + case-level eval.
