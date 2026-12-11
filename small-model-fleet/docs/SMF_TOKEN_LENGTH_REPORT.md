# SMF Token-Length Report

## Tokenizer

Actual **LFM3 tokenizer**, loaded offline via `transformers.AutoTokenizer.from_pretrained`.
Candidates (both present, both with a **124,893-token base BPE vocabulary** and a chat template).
The model's embedding matrix is larger: `vocab_size` 128,000 in the model config, while the
tokenizer has 124,893 base tokens + 140 added tokens (max id 125,032, measured 2026-12-10 from
`tokenizer.json`). Quote 124,893 for the tokenizer and 128,000 for the embedding; they are not
the same number:

- `D:\tmp\small-model-fleet\lfm3-model-files\tokenizer.json` (+ `chat_template.jinja`) — **used**
- `D:\admin\code\projects\small-model-fleet\artifacts\agent-worker__lfm3-1p7b-sft-v1\final_adapter`
  (`tokenizer.json` + `tokenizer_config.json`; used by `tests/test_data_v7_real_cache.py`)

No tokenizer is modified. `transformers` 5.24.1 + `jinja2` + `tokenizers` (`py -3.12`); tokenizer
works **without torch**. (Separate `python` 3.14 has torch 2.14.0+cpu.)

## Windowing / limits (fixed; `smf_data_v7.window_record_v7`, `MAX_*` constants)

- **`tail_v1`** windowing; first user preserved + system; no dangling observation; whole-oldest-unit
  drop; never truncate content; oversized first-user **rejected**.
- **max_prompt = 2048** tokens; **max_completion = 512**; **max_total = 2560**; per-record
  example caps (`apply_example_caps_v7`); completion length ≤512 or rejected.
- **completion-only loss**; prompt `-100`; supervised completion; **EOS** appended; input/label
  lengths equal; malformed args rejected; per-target loss recorded. `native_sft` finish policy.
- canonical 14 tools; real observations; `unknown`/overflow rejected.

## Phase 12 token statistics

- `v6_manifest.json.token_stats`: records 15,480; **calls 706,557**; observations **692,900**;
  users 15,480; **chars 2,912,541,828**; **words 196,211,408**; **avg 12,675 words/record**.
  (Char/word, not token.)
- V7 token layer (`window_record_v7`) output **not produced for full corpus** (CPU-slow; see
  `SMF_SFT_MIX_V1_REPORT.md`). No invented token counts.

## Raw conversation token lengths (actual LFM3 tokenizer, deterministic seed-7 sample, N=300)

Rendered full conversation (`apply_chat_template`, system excluded; `add_special_tokens=False`):

| metric | tokens |
|---|---:|
| min | 4,154 |
| max | 192,629 |
| mean | **50,643.2** |
| p50 | 47,884 |
| p95 | 93,388 |
| **over 2,048** | **300 / 300** |
| **over 2,560** | **300 / 300** |

**Every sampled raw conversation exceeds 2,048 and 2,560 tokens.** Raw conversations are not
directly trainable at 2048/512; **`tail_v1` is mandatory** to produce fitting examples (or
reject). Per-example (`window_record_v7`) tokenized stats require a completed windowed build —
not produced in this session; structure + limits are guaranteed, exact mix percentiles pending.

## SMF SFT Mix V1

Per-source train/val token-length distributions + example counts pending a completed
`tools/build_sft_mix_v1.py` run (`SMF_SFT_MIX_V1_REPORT.md`; `SMF_TOKEN_LENGTH_REPORT` would be
regenerated). Not invented.
