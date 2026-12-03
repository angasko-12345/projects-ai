# Small Model Fleet architecture proposal

Date: 2026-11-21. Design proposal only; no implementation.

## Candidate architecture

A fleet of small, domain-specialized models connected by a lightweight supervisor.

### 1. Planner
- **Model:** LFM3-1.7B or Qwen3.5-4B.
- **Role:** Break a complex task into dependencies, choose worker, detect ambiguity, escalate.
- **Output:** JSON plan with tasks, worker assignments, and depends_on.

### 2. Worker / general PC agent
- **Model:** LFM3-1.7B with V4 data.
- **Role:** Execute tool-driven tasks on PC-agent toolset.
- **Output:** tool calls or ordinary final answers.

### 3. Coding specialist
- **Model:** Qwen3.5-4B or LFM3-1.7B, maybe bigger if feasible.
- **Role:** Explore repos, edit files, run tests, repair failures.
- **Output:** shell/fs tool calls and final code summary.

### 4. Fast utility model
- **Model:** LFM3-1.7B or Qwen2.5-1.5B.
- **Role:** Classification, extraction, routing.
- **Output:** short JSON decisions.

### 5. Verifier
- **Role:** Check claimed completion against evidence; ask for clarification.
- **Output:** pass/fail or clarification request.

### 6. Recovery specialist
- **Role:** Diagnose failures; choose retry, escalation, or ask_user.
- **Output:** recovery action or clarification.

### 7. Router
- **Role:** Choose model/adapter for each task.
- **Output:** routing decision with cost/latency reasoning.

## Hybrid options

- **Separate adapters on LFM3-1.7B:** one base, multiple LoRA adapters for planner/coder/verifier. Lower memory, faster load, but may require stronger base.
- **Shared base plus tiny routing heads:** one backbone, domain-specific adapters. More efficient than separate models.
- **Hybrid:** small general worker + cloud planner for complexity.

## Deployment target

- Keep worker local under llama.cpp GGUF on Windows.
- Use planner/verifier cloud if licensing/cost allows; planner currently Qwen3.5-4B on Kaggle.

## Evidence

- `docs/WORKER_MODEL_RESEARCH.md`
- `docs/MODEL_REGISTRY.md`
- `docs/V3_EVALUATION.md`
- `docs/AGENT_DATASET_RESEARCH.md`
