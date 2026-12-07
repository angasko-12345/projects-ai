"""Bounded, read-only V7 smoke over the real cached sources.

This is not a corpus build. It copies a small prefix of each cached JSONL into a
scratch file, runs the V5/V6 adapters with fixture licence decisions, then applies
the real LFM3 tokenizer and ``tail_v1`` windowing. It never writes to a source
cache, never downloads, and never writes a V7 manifest.

The fixture decisions are test-only and are rejected by the production builder.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

import smf_paths  # noqa: E402

paths = smf_paths
paths.configure_local_env()

import smf_data_v5 as V5  # noqa: E402
import smf_data_v6 as V6  # noqa: E402
import smf_data_v7 as V7  # noqa: E402
import smf_license as LIC  # noqa: E402

DEFAULT_RAW = os.path.join(paths.temp_path("phase-9-v6"), "raw")
DEFAULT_PI_CACHE = os.path.join(paths.temp_path("data-cache"), "pi_computer_use_sessions")
DEFAULT_TOKENIZER = os.path.join(
    ROOT, "artifacts", "agent-worker__lfm3-1p7b-sft-v1", "final_adapter")
SCRATCH = os.path.join(paths.temp_path("phase-11-v7"), "smoke")


def _prefix_file(src: str, dst: str, lines: int) -> str | None:
    if not os.path.isfile(src) or os.path.getsize(src) <= 0:
        return None
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(src, encoding="utf-8", errors="replace") as fh, \
            open(dst, "w", encoding="utf-8") as out:
        for i, line in enumerate(fh):
            if i >= lines:
                break
            out.write(line)
    return dst


def _fixture(dataset_id: str, revision: str, license_id: str) -> dict:
    return LIC.fixture_decision(dataset_id, revision, declared_license=license_id)


def _summarize(name: str, records: list[dict], rejected: list[dict], tokenizer,
               limit: int) -> dict:
    examples: list[dict] = []
    window_rejected: list[dict] = []
    for rec in records:
        ex, rej = V7.window_record_v7(rec, tokenizer)
        examples.extend(ex)
        window_rejected.extend(rej)
        if len(examples) >= limit:
            break
    examples = examples[:limit]
    prompt = [int(e["prompt_tokens"]) for e in examples]
    completion = [int(e["completion_tokens"]) for e in examples]
    total = [int(e["total_tokens"]) for e in examples]
    dangling = 0
    for e in examples:
        pending = 0
        for m in e.get("prompt_messages") or []:
            if m.get("role") == "assistant":
                pending += len(m.get("tool_calls") or [])
            elif m.get("role") == "tool":
                if pending <= 0:
                    dangling += 1
                else:
                    pending -= 1
        if pending:
            dangling += 1
    return {
        "adapter_accepted": len(records),
        "adapter_rejected_by_reason": dict(Counter(str(r.get("reason")) for r in rejected)),
        "window_examples": len(examples),
        "window_rejected_by_reason": dict(Counter(str(r.get("reason")) for r in window_rejected)),
        "prompt_p50": V7._percentile(prompt, 0.5),
        "prompt_p95": V7._percentile(prompt, 0.95),
        "prompt_max": max(prompt) if prompt else None,
        "completion_p95": V7._percentile(completion, 0.95),
        "completion_max": max(completion) if completion else None,
        "total_max": max(total) if total else None,
        "examples_with_omissions": sum(
            1 for e in examples if int((e.get("context") or {}).get("messages_omitted") or 0) > 0),
        "dangling_observations": dangling,
        "behaviors": dict(Counter(b for e in examples for b in set(e.get("behaviors") or []))),
        "max_within_envelope": all(t <= V7.MAX_TOTAL_TOKENS for t in total),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--pi-cache", default=DEFAULT_PI_CACHE)
    ap.add_argument("--tokenizer", default=DEFAULT_TOKENIZER)
    ap.add_argument("--scan", type=int, default=200, help="raw lines/files to sample")
    ap.add_argument("--limit", type=int, default=20, help="max window examples per source")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    if not os.path.isdir(args.raw_dir):
        print(f"FATAL: raw cache missing: {args.raw_dir}", file=sys.stderr)
        return 2
    try:
        info = V7.tokenizer_info_v7(args.tokenizer)
    except Exception as exc:
        print(f"FATAL: tokenizer load failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    tokenizer = info.pop("tokenizer")

    os.makedirs(SCRATCH, exist_ok=True)
    report: dict = {"sources": {}, "quarantine": {}, "tokenizer": info}

    # Quarantine refusal is checked without opening either dataset.
    for ds in ("MaxDevv/real-pi-coding-agent-traces-sessions",
               "Nexlab/fable5-agentic-coding-sft"):
        try:
            LIC.assert_trainable(ds)
            report["quarantine"][ds] = "FAIL: not refused"
        except LIC.QuarantineError:
            report["quarantine"][ds] = "refused"
        except Exception as exc:
            report["quarantine"][ds] = f"refused({type(exc).__name__})"

    sources = [
        ("openhands", V6.OPENHANDS_DS, "35455389ab51bf5e2306bfd436ef72d0f98bf882",
         "cc-by-4.0", "openhands_resolved.jsonl",
         lambda p, d: V6.adapt_openhands_completion(
             paths=[p], revision=d["revision"], license=d,
             source=V6.OPENHANDS_DS, source_type="openhands_finish_v7")),
        ("whitecircle", V6.WHITECIRCLE_DS, "0212a89e22d2ab767d1ee81e179491db511342bc",
         "cc-by-4.0", "whitecircle_rows.jsonl",
         lambda p, d: V6.adapt_whitecircle_openai(
             paths=[p], revision=d["revision"], license=d,
             source=V6.WHITECIRCLE_DS, source_type="whitecircle_openai_v7")),
        ("codex", V6.CODEX_DS, "69019b2c717fe7be8f4fab16b317e4b8bbcf831b",
         "mit", "trajectories.train.jsonl",
         lambda p, d: V6.adapt_codex_ask_user(
             paths=[p], revision=d["revision"], license=d,
             source=V6.CODEX_DS, source_type="codex_request_user_input_v7", limit=None)),
    ]
    for name, ds, revision, lic, filename, adapter in sources:
        src = os.path.join(args.raw_dir, filename)
        dst = os.path.join(SCRATCH, f"{name}.jsonl")
        capped = _prefix_file(src, dst, args.scan)
        if not capped:
            report["sources"][name] = {"skipped": f"missing {src}"}
            continue
        decision = _fixture(ds, revision, lic)
        try:
            records, rejected = adapter(capped, decision)
        except Exception as exc:
            report["sources"][name] = {"error": f"{type(exc).__name__}: {exc}"}
            continue
        report["sources"][name] = _summarize(name, records, rejected, tokenizer, args.limit)

    pi_files = sorted(
        __import__("glob").glob(os.path.join(
            args.pi_cache, "datasets--*", "snapshots", "*", "*.jsonl")))
    if pi_files:
        decision = _fixture("thomasmustier/pi-computer-use-sessions",
                            "8353644936ee6cf1a718aec251c250a5773fd257", "mit")
        try:
            records, rejected = V5.adapt_pi_sessions(
                paths=pi_files[:args.scan], revision=decision["revision"], license=decision,
                source="pi_thomas", name_map=V5.THOMAS_PI_NAME_MAP,
                source_type="pi_session_v7")
            report["sources"]["pi_thomas"] = _summarize(
                "pi_thomas", records, rejected, tokenizer, args.limit)
        except Exception as exc:
            report["sources"]["pi_thomas"] = {"error": f"{type(exc).__name__}: {exc}"}
    else:
        report["sources"]["pi_thomas"] = {"skipped": "no cached pi files"}

    examples = sum(v.get("window_examples", 0) for v in report["sources"].values()
                   if isinstance(v, dict))
    envelope_ok = all(v.get("max_within_envelope", True) for v in report["sources"].values()
                      if isinstance(v, dict))
    dangling = sum(v.get("dangling_observations", 0) for v in report["sources"].values()
                   if isinstance(v, dict))
    report["totals"] = {"window_examples": examples, "envelope_ok": envelope_ok,
                        "dangling_observations": dangling}
    report["ok"] = bool(examples) and envelope_ok and dangling == 0 and all(
        v == "refused" or v.startswith("refused(") for v in report["quarantine"].values())

    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=1, sort_keys=True)
            fh.write("\n")
    shutil.rmtree(SCRATCH, ignore_errors=True)

    print(json.dumps(report["totals"], sort_keys=True))
    for name, stats in report["sources"].items():
        print(f"  {name}: " + json.dumps(stats, sort_keys=True))
    if not report["ok"]:
        print("FAIL: bounded real-cache smoke", file=sys.stderr)
        return 1
    print("OK: bounded real-cache smoke")
    return 0


if __name__ == "__main__":
    sys.exit(main())
