# Model registry

Every entry records the exact revision that was executed, not just the model name.
Revisions are the Hugging Face commit SHAs resolved at run time and stored again in each
experiment's `results.json → model.revision_resolved`.

Researched: **2026-11-17**. Measured results updated **2026-11-21**.

## Planner candidates

### Qwen/Qwen3.5-4B — primary candidate

| Field | Value |
|---|---|
| Revision (resolved) | `851bf6e806efd8d0a36b00ddf55e13ccb7b8cd0a` |
| Licence | Apache-2.0 (clean for any use, no revenue threshold) |
| Architecture | `Qwen3_5ForConditionalGeneration` — **multimodal**, hybrid linear/full attention |
| Params / layers | 4B class; 32 text layers, hidden 2560, vocab 248,320, tied embeddings |
| Attention | 28 `linear_attention` layers + 4 `full_attention`; `full_attention_interval=4`, `head_dim=256`, `attn_output_gate=true` |
| Context | 262,144 |
| Extras | `vision_config` (24 layers) and one MTP head ship in the same checkpoint |
| Declared transformers | 4.57.0.dev0; Kaggle image has **5.20.2**, which knows `qwen3_5` |
| Likelihood on free GPU | medium risk: needs the linear-attention path, ships an unused vision tower, so more VRAM and more decode time than a plain 4B |

Why it matters: it is the newest generation and its stated strength is exactly the planner
job (reasoning, instruction following). The risk is infrastructure, not capability.

Measured baseline (kernel v1, bench 1.0.5, 26 cases, thinking on, 1536 cap): **50.0% case
success**, 53.8% tool selection, 80.8% argument validity, 80.8% parse validity, 0% false
completion, 0% permission violations, 51.738 s average latency, 15.26 tok/s, 9.377 GB peak
VRAM on a T4, 4,539,265,536 parameters. Eight of 26 cases hit the 1536 cap; five of those
never produced parseable output. The truncated-but-passing cases are documented in the
experiment README, which reports 42.3% under a strict finished-answer reading.

### Qwen/Qwen3-4B-Thinking-2507 — challenger

| Field | Value |
|---|---|
| Revision (resolved) | `768f209d9ea81521153ed38c47d515654e938aea` |
| Licence | Apache-2.0 |
| Architecture | `Qwen3ForCausalLM` — plain decoder, dense |
| Params / layers | 4B class; 36 layers, hidden 2560, GQA 32 heads / 8 KV, head_dim 128, vocab 151,936, tied embeddings |
| Context | 262,144, rope theta 5e6, no sliding window |
| Declared transformers | 4.51.0 — comfortable on any recent stack |
| Likelihood on free GPU | high: standard dense decoder; the T4 path is untested here |

Why it matters: the low-risk reference. A 2507 revision with an explicit thinking mode.
Whatever wins on the planner suite is chosen on measured behaviour, not on generation.

### Why not a 4B coder or a mixture-of-experts planner

A 4B dense model is the largest thing that runs comfortably on the free tier with room for
the harness. MoE models with ~4B active parameters need substantially more VRAM for the
router and expert tables, which pushes a free T4 into 4-bit and destroys latency. Rejected
for milestone 1.

## First specialist worker

### LiquidAI/LFM3-1.7B

| Field | Value |
|---|---|
| Revision (resolved) | `1da06bec6a819da10b54c67e5c90972b46d81871` |
| Licence | **LFM Open License v1.0** — Apache-style grant *with* a commercial threshold clause (section 5). Research and internal use are fine; a legal entity above the Threshold cannot use it commercially under this licence. Tracked in `DECISIONS.md` D-06. |
| Architecture | `Lfm3ForCausalLM`, custom code (`auto_map` → `trust_remote_code=True` required) |
| Params | 1.73B |
| Layers | 24 total: 13 gated short convolutions (`conv`), 5 sliding-window attention, 6 global attention |
| Details | hidden 2048, 16 heads / 4 KV, head_dim 128, embedding `vocab_size` 128,000 (padded; the tokenizer defines 124,893 base tokens + 140 added, max id 125,032 — see `SMF_TOKEN_LENGTH_REPORT.md`), sliding window 256, sandwich norm, `partial_rotary_factor` 0.5 on global layers |
| Context | 262,144 |
| Post-training | Liquid post-trained it explicitly for agentic harnesses (Hermes Agent, Pi, OpenClaw); the card claims tool calling and structured output as primary skills |
| Declared transformers | 5.12.1. Kaggle has 5.20.2, but `lfm3` is **not** a native config in it — the repo's own code must load via `trust_remote_code` |
| 4-bit footprint | ~1 GB (vendor figure), which is the point of this model |
| Official recipes | `Liquid4All/cookbook`: `lfm3_sft_with_trl.ipynb`, `lfm3_dpo_with_trl.ipynb`, `lfm3_grpo_with_trl.ipynb` (GRPO recipe = "call the right tool out of 108 phone-app tools", directly relevant to a later experiment) |
| Likelihood on free GPU | high: Liquid's `lfm3_sft_with_trl` notebook loads fp16 when `is_bf16_supported(including_emulation=False)` is false, which is exactly the T4 case |

Vendor caveat, quoted from the card: *"not recommended for agentic coding or complex
multi-step reasoning due to its small size."* That is consistent with using it as a
bounded-tool-executor and keeping planning on a 4B model.

Measured baseline (kernel v3, bench 1.0.5, 22 cases / 32 steps): **50.0% case success**,
68.8% tool selection, 87.5% argument validity, 81.2% parse validity, 12.5% permission
violations, 2.791 s average latency, 3.828 GB peak VRAM on a T4. The full table is in
`BENCHMARK_RESULTS.md`; the failure list is in the experiment README.

Measured fine-tune (SFT v1 kernel v2, same suite and harness): **54.5% case success**
(12/22), 71.9% tool selection, 96.9% argument validity, 93.8% parse validity, but **33.3%
false completion** and **21.9% permission violations**, 3.764 s average latency, 8.24 tok/s,
3.902 GB peak VRAM. The +4.5 pp case-success delta is not a demonstrated improvement: the
paired transitions are 4 gains and 3 losses (exact McNemar p=1.0), while false completion
rose from 0.0% and permission violations from 12.5%. The adapter (LoRA r=16, alpha=32,
16,105,472 trainable parameters, digest `d4779ece...`) is preserved under `artifacts/` but
**not approved for deployment**. The regression is premature `finish` after tool errors or
observations, not a new destructive action; see `EXPERIMENT_LOG.md` Run 8.

## Supporting models referenced but not trained in this milestone

| Model | Role | Note |
|---|---|---|
| `LiquidAI/LFM3-1.7B-Base` | base for future continued pretraining | same licence |
| `LiquidAI/LFM3-VL-*` | `vision` worker in the planner taxonomy | image modality |
| Qwen Coder family (≤4B dense) | `coder` worker | Apache-2.0, same toolchain |
| `LiquidAI/LFM2.5-1.2B-Instruct` | fallback/smaller worker | LFM Open License v1.0, 1.2B, newer than LFM2-1.2B |

## Compatibility matrix (executed vs prepared)

Qwen3.5 and LFM3 rows include measurements. The Qwen3-4B cells are static properties of the
pinned checkpoint, not measurements.

| Requirement | Qwen3.5-4B | Qwen3-4B-Thinking-2507 | LFM3-1.7B |
|---|---|---|---|
| `AutoModelForCausalLM` in transformers 5.20.2 | yes (`qwen3_5`) | yes (`qwen3`) | via `trust_remote_code` |
| fp16 on T4 (no bf16) | not exercised: the executed baseline used bf16 via emulation, matching the LFM3 baseline | untested here | **executed** - SFT trained fp16 AMP; baseline and adapter evaluation used `torch.bfloat16` via `is_bf16_supported()` emulation on sm75 |
| TRL SFT + PEFT LoRA | n/a (not trained) | n/a (not trained) | **executed** - `trl==1.16.0`, `peft==0.21.2`; 60 pilot + 382 full steps, adapter saved and reloaded |
| Native tool-call template | yes | yes | yes — `<tool_call><function=…><parameter=…>` |
| Benchmark executed here | **yes** - 50.0% case success, 26 cases; 8 hit the 1536 cap | no (v3 not pushed) | **yes** - baseline 50.0%, fine-tuned 54.5% (22 cases); the fine-tune is a tie with a termination regression |
| Bench-relevant risk | long reasoning traces overflow 1536 and dominate failures; 9.377 GB peak leaves little room for a larger cap | long reasoning traces inflate latency | small model, weak stopping/permission behaviour |
