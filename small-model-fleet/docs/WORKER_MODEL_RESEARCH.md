# Worker model research

Date: 2026-11-21. No additional model benchmarks were run.

## Current worker

`LiquidAI/LFM3-1.7B`

- Parameters: 1.73B
- Architecture: `Lfm3ForCausalLM`, custom code
- Licence: LFM Open License v1.0, Apache-style with commercial threshold
- Native tool-call template: yes
- Why keep: smallest model in the evaluated set, fits local T4, already has baseline/V2/V3 measurements.

## Alternatives

| Model | Parameters | Architecture | Licence | Local VRAM | Tool-call format | Why relevant |
|---|---:|---|---|---|---|---|
| `Qwen/Qwen3.5-4B` | 4.54B (4,539,265,536 measured; earlier 4.66B estimate superseded) | `Qwen3_5ForConditionalGeneration` | Apache-2.0 | ~9.4 GB peak, ~2 h if training | Qwen XML | Larger multimodal model; already a planner baseline. |
| `Qwen/Qwen3-4B-Thinking-2507` | 4.02B | `Qwen3ForCausalLM` | Apache-2.0 | ~4 GB class | Qwen JSON | Dense decoder, thinking-capable. |
| `Qwen/Qwen2.5-1.5B-Instruct` | 1.54B | `Qwen2ForCausalLM` | Apache-2.0 | ~2 GB | Qwen JSON | Smaller than LFM3, but likely less tool-capable. |
| `mistralai/Mistral-7B-Instruct-v0.3` | 7.24B | `MistralForCausalLM` | Apache-2.0 | ~7.2 GB | Mistral JSON | Strong tool support, but too large for small fleet. |
| `google/gemma-3-4b-it` | 4.30B | `Gemma3ForConditionalGeneration` | Gemma licence | ~4.3 GB | Google JSON | Google gated/restricted licence. |
| `meta-llama/Llama-3.1-8B-Instruct` | 8.03B | `LlamaForCausalLM` | Llama 3.1 community | ~8 GB | Llama JSON | Strong tool support, but not open-weight for general commercial use. |

## Recommendation

1. **Primary:** Keep `LiquidAI/LFM3-1.7B` and retrain with V4 data.
2. **Secondary:** Test `Qwen/Qwen3.5-4B` only if V4 on LFM3 fails and larger VRAM is acceptable.
3. **Not for this milestone:** Qwen2.5-1.5B, Mistral-7B, Gemma-3-4B, Llama-3.1-8B.

## Local hardware fit

Endpoint: Ryzen 5 4600G, AMD Vega integrated graphics, ~3 GB allocated graphics memory,
32 GB DDR4 RAM, Windows, llama.cpp, GGUF preference.

Viable local worker must fit concurrently with runtime memory and caches. LFM3-1.7B is the
best fit; Qwen3.5-4B is a possible larger alternative.

## Evidence

- `D:\tmp\small-model-fleet\phase-6-research\ALTERNATIVE_WORKER_MODELS.md`
- `docs/MODEL_REGISTRY.md`
- `docs/V3_EVALUATION.md`
