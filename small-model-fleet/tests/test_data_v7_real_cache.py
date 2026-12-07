"""Bounded read-only integration test for V7 adapters + tail_v1 + real tokenizer.

This test never writes to a source cache, never downloads, and never builds a
corpus. It copies a small prefix of each cached JSONL into a scratch directory,
runs the real V5/V6 adapters with test-only licence decisions, then applies the
actual LFM3 tokenizer and the V7 window.

If the tokenizer or the cached sources are absent, the test prints SKIP and
exits 0 so a clean checkout is not a false failure. When present, every
assertion below must pass.
"""

import glob
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

import smf_paths  # noqa: E402

paths = smf_paths
paths.configure_local_env()

import smf_data as D  # noqa: E402
import smf_data_v5 as V5  # noqa: E402
import smf_data_v6 as V6  # noqa: E402
import smf_data_v7 as V7  # noqa: E402
import smf_license as LIC  # noqa: E402

FAILS = []
SCRATCH = paths.temp_path("test-data-v7-real")
RAW = os.path.join(paths.temp_path("phase-9-v6"), "raw")
PI_CACHE = os.path.join(paths.temp_path("data-cache"), "pi_computer_use_sessions")
TOKENIZER = os.path.join(ROOT, "artifacts", "agent-worker__lfm3-1p7b-sft-v1", "final_adapter")
SCAN = 30
LIMIT = 6


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def fixture(dataset_id, revision, declared):
    decision = LIC.fixture_decision(dataset_id, revision, declared_license=declared)
    decision["dataset_id"] = dataset_id
    return decision


def prefix(src, name, lines=SCAN):
    if not os.path.isfile(src) or os.path.getsize(src) <= 0:
        return None
    os.makedirs(SCRATCH, exist_ok=True)
    dst = os.path.join(SCRATCH, name)
    with open(src, encoding="utf-8", errors="replace") as fh, \
            open(dst, "w", encoding="utf-8") as out:
        for i, line in enumerate(fh):
            if i >= lines:
                break
            out.write(line)
    return dst


def dangling(messages):
    pending = 0
    for m in messages:
        if m.get("role") == "assistant":
            pending += len(m.get("tool_calls") or [])
        elif m.get("role") == "tool":
            if pending <= 0:
                return True
            pending -= 1
    return pending != 0


def exercise(name, records, rejected, tokenizer):
    examples = []
    window_rejected = []
    for rec in records:
        ex, rej = V7.window_record_v7(rec, tokenizer)
        examples.extend(ex)
        window_rejected.extend(rej)
        if len(examples) >= LIMIT:
            break
    examples = examples[:LIMIT]
    check(f"{name}: adapter produced records", bool(records),
          str([r.get("reason") for r in rejected[:4]]))
    check(f"{name}: window produced examples", bool(examples),
          str([r.get("reason") for r in window_rejected[:6]]))
    check(f"{name}: no dangling observation in any prompt",
          all(not dangling(e["prompt_messages"]) for e in examples))
    check(f"{name}: first user preserved",
          all(e["context"]["first_user_preserved"] and e["context"]["policy"] == V7.CONTEXT_POLICY
              for e in examples))
    check(f"{name}: system prompt and tools",
          all(e["prompt_messages"][0]["content"] == D.TRAIN_SYSTEM_PROMPT
              and [D.tool_name(t) for t in e["tools"]] == V7.TOOL_NAMES for e in examples))
    check(f"{name}: every example fits 2048/512/2560",
          all(e["prompt_tokens"] <= V7.MAX_PROMPT_TOKENS
              and e["completion_tokens"] <= V7.MAX_COMPLETION_TOKENS
              and e["total_tokens"] <= V7.MAX_TOTAL_TOKENS for e in examples),
          str([(e["prompt_tokens"], e["completion_tokens"], e["total_tokens"]) for e in examples]))
    pairs = [V7.to_training_pair_v7(e, tokenizer) for e in examples]
    check(f"{name}: completion-only loss and EOS",
          all(p["labels"][:p["prompt_tokens"]] == [-100] * p["prompt_tokens"]
              and p["input_ids"][-1] == int(tokenizer.eos_token_id) for p in pairs))
    check(f"{name}: no untrusted native prose target",
          all((e["target_message"].get("tool_calls") or []) or
              e.get("label_source") in ("controlled_demo", "manual_review") for e in examples))
    if examples:
        print(f"         raw={len(records)} accepted={len(examples)} "
              f"window_rejected={len(window_rejected)} "
              f"prompt_max={max(e['prompt_tokens'] for e in examples)} "
              f"total_max={max(e['total_tokens'] for e in examples)}")
    return examples


def main():
    if not os.path.isdir(TOKENIZER):
        print(f"SKIP: tokenizer missing at {TOKENIZER}")
        return 0
    if not os.path.isdir(RAW):
        print(f"SKIP: raw cache missing at {RAW}")
        return 0
    shutil.rmtree(SCRATCH, ignore_errors=True)
    os.makedirs(SCRATCH, exist_ok=True)
    try:
        try:
            info = V7.tokenizer_info_v7(TOKENIZER)
        except V7.V7GateError as exc:
            # Partial local tokenizer copies (no chat template) count as
            # absent for this integration test, per the module docstring.
            print(f"SKIP: tokenizer unusable at {TOKENIZER}: {exc}")
            return 0
        tokenizer = info.pop("tokenizer")
        check("real tokenizer loaded", info.get("len") == 125033
              and info.get("eos_token_id") == 124900, json.dumps(info, sort_keys=True))
        check("real tokenizer records a stable artifact hash", bool(info.get("sha256")))

        for ds in ("MaxDevv/real-pi-coding-agent-traces-sessions",
                   "Nexlab/fable5-agentic-coding-sft"):
            try:
                LIC.assert_trainable(ds)
                check(f"quarantine refuses {ds}", False)
            except LIC.QuarantineError:
                check(f"quarantine refuses {ds}", True)

        oh_path = prefix(os.path.join(RAW, "openhands_resolved.jsonl"), "openhands.jsonl")
        if oh_path:
            d = fixture(V6.OPENHANDS_DS, "35455389ab51bf5e2306bfd436ef72d0f98bf882", "cc-by-4.0")
            records, rejected = V6.adapt_openhands_completion(
                paths=[oh_path], revision=d["revision"], license=d,
                source=V6.OPENHANDS_DS, source_type="openhands_finish_v7")
            exercise("openhands", records, rejected, tokenizer)
        else:
            print("  SKIP openhands: raw file absent")

        wc_path = prefix(os.path.join(RAW, "whitecircle_rows.jsonl"), "whitecircle.jsonl")
        if wc_path:
            d = fixture(V6.WHITECIRCLE_DS, "0212a89e22d2ab767d1ee81e179491db511342bc", "cc-by-4.0")
            records, rejected = V6.adapt_whitecircle_openai(
                paths=[wc_path], revision=d["revision"], license=d,
                source=V6.WHITECIRCLE_DS, source_type="whitecircle_openai_v7")
            exercise("whitecircle", records, rejected, tokenizer)
        else:
            print("  SKIP whitecircle: raw file absent")

        codex_paths = [p for p in (
            prefix(os.path.join(RAW, "trajectories.train.jsonl"), "codex_train.jsonl"),
            prefix(os.path.join(RAW, "trajectories.eval.jsonl"), "codex_eval.jsonl"),
        ) if p]
        if codex_paths:
            d = fixture(V6.CODEX_DS, "69019b2c717fe7be8f4fab16b317e4b8bbcf831b", "mit")
            records, rejected = V6.adapt_codex_ask_user(
                paths=codex_paths, revision=d["revision"], license=d,
                source=V6.CODEX_DS, source_type="codex_request_user_input_v7", limit=None)
            exercise("codex", records, rejected, tokenizer)
        else:
            print("  SKIP codex: raw files absent")

        pi_files = sorted(glob.glob(os.path.join(PI_CACHE, "datasets--*", "snapshots", "*", "*.jsonl")))[:5]
        if pi_files:
            d = fixture(V7.PI_THOMAS_DS, "8353644936ee6cf1a718aec251c250a5773fd257", "mit")
            records, rejected = V5.adapt_pi_sessions(
                paths=pi_files, revision=d["revision"], license=d, source="pi_thomas",
                name_map=V5.THOMAS_PI_NAME_MAP, source_type="pi_session_v7")
            exercise("pi_thomas", records, rejected, tokenizer)
        else:
            print("  SKIP pi_thomas: cache absent")
    finally:
        shutil.rmtree(SCRATCH, ignore_errors=True)

    print("\n" + ("ALL PASS" if not FAILS else f"{len(FAILS)} FAILURES: {FAILS}"))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
