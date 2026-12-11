# SFT v4 data pipeline design

> **Superseded (2026-12-10).** Historical V4-era design (2026-11-21). The current pipeline is
> the V6/Phase 12 one described in `SMF_DATASET_POLICY_V1.md` and `DATASET_INVENTORY.md`.
> Kept for the record.

Date: 2026-11-21.

## Goals

- Normalize heterogeneous public agent datasets into one canonical trajectory shape.
- Preserve provenance and raw row references.
- Fail closed on malformed or unsafe records.
- Measure quality before training.
- Keep benchmark data fully separated.

## Universal canonical trajectory format

`CanonicalTrajectory`:

```json
{
  "schema_version": "v4",
  "source": "xlam|hermes_func_calling|pi_sessions|terminal_tasks|toolbench",
  "revision": "...",
  "license": "CC-BY-4.0|Apache-2.0|MIT|Other",
  "tools": [canonical OpenAI tool objects],
  "messages": [canonical messages],
  "meta": {
    "raw_id": "...",
    "source_type": "...",
    "record_path": "...",
    "observations": [...],
    "calls": [...]
  }
}
```

`Message`:

```json
{
  "role": "user|assistant|tool",
  "content": "...",
  "tool_calls": [{"name": "...", "arguments": {...}}]
}
```

`ToolCall`: `{"name": "string", "arguments": "object"}`.

Rules:
- User messages are first non-system messages.
- Assistant messages may contain tool calls or ordinary text.
- Tool observations are role `tool` and must follow an assistant message.
- Final target is either a non-empty assistant message or an assistant tool call.
- Tool observations are never valid final targets.
- Assistant-only completion masking uses `labels = [-100] * prompt_ids + completion_ids`.

## Source adapters

Implemented in `src/smf_data_v4.py`:

- `adapt_xlam` — real xLAM rows.
- `adapt_hermes_v4` — real Hermes rows; parses XML and JSON-in-`<tool_call>`.
- `adapt_pi_sessions` — Pi coding session JSONL.
- `adapt_terminal_tasks` — real TMaxxx terminal tasks.
- `adapt_toolbench` — real ToolBench rows.

Fail-closed behavior:
- Malformed JSON or missing required fields → rejected.
- Invalid tool names/arguments → rejected.
- Orphan tool observations → rejected.
- Final tool observation → rejected.
- Duplicates → rejected.

## Validation

- Final target rules from `validate_final_target_v4`.
- Control flow: user/assistant/tool role alternation; orphan tool rejection.
- Tool schema validation with `D.validate_call`.
- Dedupe by `(first user text, sorted tool names)`.
- Stratified split by source, seed 7.
- Leakage scanning against frozen bench.
- Full-record SHA256 hashing and split hashes.

## Quality reporting

`data_quality` reports:
- record counts by source and split,
- final target kinds: ordinary final, tool call, explicit finish, ask_user,
- observation counts, error-observation counts, multi-step records,
- rejection reasons and counts,
- duplicate rate,
- sample rejected details.

A live example is in `D:\tmp\small-model-fleet\v4_quality_report.json`.

## Reproducibility

- All adapters are deterministic and revision-pinned.
- Manifest includes source revisions, licenses, and transformation version.
- Splits are reproducible with the same seed and source files.

## Evidence

- `src/smf_data_v4.py`
- `tests/test_data_v4.py`
- `docs/AGENT_DATASET_RESEARCH.md`
- `docs/AGENT_DATASET_COMPARISON.md`
- `docs/V4_TRAINING_CORPUS.md`
- `docs/V4_DATA_QUALITY_REPORT.md`
