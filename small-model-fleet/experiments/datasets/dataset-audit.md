# Dataset audit

This document explains what the SFT corpus is made of, which transformations are
applied, and which records are rejected. It is the document referenced by
`src/smf_data.py`. Exact counts for a specific run live in that run's
`dataset_manifest.json`; this file describes the rules, not a particular split.

The corpus is built only from public, licence-declared sources. The held-out
benchmark is never used for training, prompt selection, or hyperparameter choice.

## Sources

| Source | Hub repo | File | Revision | Licence | Role |
|---|---|---|---|---|---|
| xLAM (mirror) | `lockon/xlam-function-calling-60k` | `xlam_function_calling_60k.json` | `26d14ebfe18b1f7b524bd39b404b50af5dc97866` | CC-BY-4.0 | Single-turn tool selection and argument generation |
| Hermes FC | `NousResearch/hermes-function-calling-v1` | `func-calling.json` | `dae3e1d28cfbcf4b915c04ea1e072030529b4bda` | Apache-2.0 | Multi-turn calls with real observations and a closing answer |

The xLAM mirror is a convenience copy of `Salesforce/xlam-function-calling-60k`;
the upstream repository is recorded in the manifest. The Hermes config used is
`func_calling`.

Both revisions were the Hub HEAD on 2026-11-18. They are passed explicitly to
`hf_hub_download`, so a later source update cannot silently change a rerun.

## xLAM: the actual schema

The file is a JSON array. Each row has `id`, `query`, `answers`, and `tools`.
`tools` and `answers` are JSON strings, not arrays. The first real row (id 0):

```json
{
  "id": 0,
  "query": "Where can I find live giveaways for beta access and games?",
  "answers": "[{\"name\": \"live_giveaways_by_type\", \"arguments\": {\"type\": \"beta\"}}]",
  "tools": "[{\"name\": \"live_giveaways_by_type\", \"description\": \"...\", \"parameters\": {\"type\": {\"description\": \"...\", \"type\": \"str\", \"default\": \"game\"}}}]"
}
```

Two things differ from the OpenAI tool shape the rest of the project uses:

1. Tools are **flat** (`name`/`description`/`parameters` at top level), not
   nested under `function`.
2. `parameters` is a **property map**, not JSON Schema. There is no
   `{"type": "object", "properties": ...}` wrapper and no `required` list.
   Types use `str`/`int` aliases and optional properties carry `default`.

`canonicalise_tools` converts both shapes into one canonical form:

```json
{"type": "function", "function": {"name": "...", "description": "...", "parameters": {"type": "object", "properties": {...}, "required": [...]}}}
```

Conversion rules:

- `str` → `string`, `int` → `integer`, `float` → `number`, `bool` → `boolean`,
  `dict` → `object`, `list` → `array`; a suffix such as `", optional"` is removed.
- A property without `default` is added to `required`. A property with `default`
  stays optional, and the default value itself is not copied into the schema.
- Duplicate tool names keep the first occurrence, because validation and prompt
  rendering both key tools by name.
- A tool with no usable name is dropped. A row with no usable tools is dropped.

After canonicalisation, every expected call is validated against its own schema.
A row is dropped as `dropped_invalid_args` if any call has an unknown tool, a
missing required argument, or an argument of the wrong type. This is the check
that was silently inert before the schema upgrade: a flat parameter map has no
`properties` key, so the old validator found nothing to validate.

## Hermes: conversation shape

Rows are `{id, conversations, tools, category, subcategory, task}`. `tools` is a
JSON string containing already-wrapped OpenAI tools, so canonicalisation is a
no-op apart from validation. `conversations` alternates `system`, `human`, `gpt`,
and `tool`.

The dataset's system turn is removed; the project's own system prompt is used.
A `gpt` turn that contains tool calls is re-rendered into LFM3 XML. A `gpt` text
turn that follows a tool observation becomes a `finish` call whose `summary` is
the first 400 characters of the text. Any other `gpt` text turn stays as text and
is rejected later if it is the final target.

A sample of 100 consecutive rows (offset 0) ended in `gpt` for 85 rows and in
`tool` for 15 rows. The tool-final rows are truncated conversations, not valid
training examples. They are rejected as `dropped_ends_with_tool`; they are never
trained on with the observation as the target.

## Target integrity

Every accepted record must satisfy all of the following:

- the first non-system turn is a `user` message;
- the final turn is an `assistant` message;
- the final assistant content is non-empty and contains a rendered `<tool_call>`;
- a `tool` message is preceded by an assistant turn (no orphan observations);
- a conversation with no tool call and more than two turns is rejected as
  `dropped_no_calls_midconv`.

Reason codes are counted in the manifest under each source's `prep_stats`.
The global count `target_integrity_rejected` is a second pass over the deduped
records; it should be zero on a healthy corpus and is a hard signal if it is not.

`to_prompt_completion` repeats the last-turn check before tokenisation and returns
`target_not_assistant` or `empty_target` instead of rendering a bad example.

## Deduplication, split, and hashing

- Dedupe key: SHA-256 of `(first user message, sorted tool names)`. Identical
  prompts with different tool lists are kept; exact duplicates are removed.
- Split: 94/6, stratified by source, seeded by the run's `seed` value.
- The manifest records the actual seed; it is no longer hardcoded.
- `split_hash_train` and `split_hash_val` are SHA-256 over the canonical JSON of
  every record, including the assistant target, tool schemas, and metadata.
  Changing a target therefore changes the hash.
- Sources, revisions, source row counts, rejection counts, dedupe count,
  tokenisation statistics, and transformation descriptions are all recorded.

## Leakage policy

`check_bench_overlap` compares the training corpus against every planner input
and every specialist user turn. It inspects user messages, assistant targets,
tool observations, and the serialised tool schemas. A finding is either:

- a 6-word n-gram overlap of at least `0.6`, or
- an exact normalised match of a benchmark text of at least three words.

The result is fail-closed:

- a missing or unset bench root is an error, not a clean result;
- an empty bench directory is an error;
- zero benchmark prompts inspected is an error;
- a malformed result is an error;
- any finding blocks training before the model is loaded for training.

The dry-run and the SFT kernel call `assert_no_leakage`, so they cannot disagree
about what "clean" means.

## Dry-run measurements (2026-11-18)

The v7 CPU dry-run used `xlam_limit=200` to keep the free kernel short. Its manifest
(`experiments/agent-worker/lfm3-1p7b-sft-v1/dryrun/evidence/v7/dataset_manifest.json`)
records:

| Item | Value |
|---|---|
| xLAM rows sampled | 200 |
| xLAM kept | 192 |
| xLAM dropped for invalid arguments | 7 |
| xLAM dropped for shape (>4 calls) | 1 |
| Hermes rows | 1,893 |
| Hermes kept | 1,560 |
| Hermes dropped ending in a tool observation | 152 |
| Hermes dropped for invalid arguments | 110 |
| Hermes dropped for no calls mid-conversation | 10 |
| Hermes dropped for no usable tools | 61 |
| Records before de-duplication | 1,752 |
| Duplicates removed | 671 |
| Rejected by the final target-integrity pass | 0 |
| Final split | 1,017 train / 64 val |

The v7 run also recorded the bench manifest it validated: version `1.0.5`, sha256
`aca865f3b4b9…`. The full run uses `xlam_limit=2600`; its own manifest is authoritative.

## Known limitations

- xLAM has no observations. It teaches call selection and argument construction,
  not result reading.
- Hermes closing text is rewritten as `finish`, which is a project convention, not
  the source label.
- Neither source contains Windows/desktop tool calls. The tool names are web/API
  tools, so SFT teaches transferable tool discipline rather than PC-specific
  actions. This is the largest data gap in the project and is tracked in
  `BLOCKERS.md`.
- The 400-character truncation of a Hermes closing answer is lossy by design; it
  keeps `finish` summaries short enough for the completion window.
- Source revisions are pinned, but the xLAM file is a third-party mirror. If the
  mirror is withdrawn, the pinned revision is no longer fetchable.

## Reproduction

```powershell
$env:SMF_TMP = "D:\tmp\small-model-fleet"
py -3.12 tools\run_local_tests.py data
```

The full corpus is built on Kaggle by the CPU dry-run or by Stage A of
`experiments/agent-worker/lfm3-1p7b-sft-v1/kernel/run.py`; the manifest it writes
is the authoritative record for that run.
