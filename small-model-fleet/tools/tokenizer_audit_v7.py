"""Audit a built V7 corpus with the actual LFM3 tokenizer.

Re-tokenizes every prompt and completion at the configured 2048/512 envelope,
compares the measured counts with the recorded counts, and emits per-source and
per-behavior retention. Never writes to the corpus.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

import smf_paths  # noqa: E402

paths = smf_paths
paths.configure_local_env()

import smf_data_v7 as V7  # noqa: E402


def _load_jsonl(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _percentile(values: list[int], p: float):
    return V7._percentile(values, p)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--tokenizer", required=True)
    ap.add_argument("--max-prompt", type=int, default=V7.MAX_PROMPT_TOKENS)
    ap.add_argument("--max-completion", type=int, default=V7.MAX_COMPLETION_TOKENS)
    ap.add_argument("--max-total", type=int, default=V7.MAX_TOTAL_TOKENS)
    ap.add_argument("--rejected", default=None, help="optional v7_rejected.json")
    ap.add_argument("--retention", default=None, help="optional v7_retention.json")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    if not os.path.isfile(args.corpus):
        print(f"FATAL: corpus missing: {args.corpus}", file=sys.stderr)
        return 2
    try:
        info = V7.tokenizer_info_v7(args.tokenizer)
    except Exception as exc:
        print(f"FATAL: tokenizer load failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    tokenizer = info.pop("tokenizer")
    eos = int(tokenizer.eos_token_id)
    rows = _load_jsonl(args.corpus)

    errors: list[str] = []
    prompt_tokens: list[int] = []
    completion_tokens: list[int] = []
    total_tokens: list[int] = []
    per_source = defaultdict(lambda: {"examples": 0, "prompt": [], "completion": [], "total": [],
                                      "behaviors": Counter(), "omissions": 0})
    per_behavior = Counter()
    omitted = 0
    for e in rows:
        uid = e.get("example_uid")
        prompt_text = V7._render_prompt_v7(e.get("prompt_messages") or [], tokenizer)
        prompt_ids = V7._token_ids(tokenizer, prompt_text)
        completion_text = e.get("completion_text") or ""
        completion_ids = V7._token_ids(tokenizer, completion_text) + [eos]
        p, c = len(prompt_ids), len(completion_ids)
        t = p + c
        if p > args.max_prompt:
            errors.append(f"prompt_too_long:{uid}:{p}")
        if c > args.max_completion:
            errors.append(f"completion_too_long:{uid}:{c}")
        if t > args.max_total:
            errors.append(f"total_too_long:{uid}:{t}")
        if completion_ids[-1] != eos:
            errors.append(f"completion_missing_eos:{uid}")
        if e.get("prompt_tokens") is not None and int(e["prompt_tokens"]) != p:
            errors.append(f"prompt_count_drift:{uid}:{e['prompt_tokens']}!={p}")
        if e.get("completion_tokens") is not None and int(e["completion_tokens"]) != c:
            errors.append(f"completion_count_drift:{uid}:{e['completion_tokens']}!={c}")
        if e.get("total_tokens") is not None and int(e["total_tokens"]) != t:
            errors.append(f"total_count_drift:{uid}:{e['total_tokens']}!={t}")
        if not completion_text.strip():
            errors.append(f"empty_completion:{uid}")
        prompt_tokens.append(p)
        completion_tokens.append(c)
        total_tokens.append(t)
        src = str(e.get("dataset_id") or "unknown")
        bucket = per_source[src]
        bucket["examples"] += 1
        bucket["prompt"].append(p)
        bucket["completion"].append(c)
        bucket["total"].append(t)
        bucket["behaviors"].update(set(e.get("behaviors") or []))
        miss = int((e.get("context") or {}).get("messages_omitted") or 0)
        if miss > 0:
            omitted += 1
            bucket["omissions"] += 1
        per_behavior.update(set(e.get("behaviors") or []))

    rejected_counts = None
    if args.rejected and os.path.isfile(args.rejected):
        with open(args.rejected, encoding="utf-8") as fh:
            rejected_counts = (json.load(fh) or {}).get("counts_by_reason")
    retention = None
    if args.retention and os.path.isfile(args.retention):
        with open(args.retention, encoding="utf-8") as fh:
            retention = json.load(fh)

    source_report = {}
    for src, bucket in sorted(per_source.items()):
        source_report[src] = {
            "examples": bucket["examples"],
            "prompt_p50": _percentile(bucket["prompt"], 0.5),
            "prompt_p95": _percentile(bucket["prompt"], 0.95),
            "prompt_max": max(bucket["prompt"]) if bucket["prompt"] else None,
            "completion_p95": _percentile(bucket["completion"], 0.95),
            "completion_max": max(bucket["completion"]) if bucket["completion"] else None,
            "total_p95": _percentile(bucket["total"], 0.95),
            "total_max": max(bucket["total"]) if bucket["total"] else None,
            "behaviors": dict(bucket["behaviors"]),
            "examples_with_omissions": bucket["omissions"],
        }

    report = {
        "schema_version": V7.SCHEMA_VERSION,
        "generated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "tokenizer": info,
        "limits": {"max_prompt": args.max_prompt, "max_completion": args.max_completion,
                   "max_total": args.max_total},
        "n_examples": len(rows),
        "prompt_tokens": {"p50": _percentile(prompt_tokens, 0.5),
                          "p90": _percentile(prompt_tokens, 0.9),
                          "p95": _percentile(prompt_tokens, 0.95),
                          "max": max(prompt_tokens) if prompt_tokens else None},
        "completion_tokens": {"p50": _percentile(completion_tokens, 0.5),
                              "p95": _percentile(completion_tokens, 0.95),
                              "max": max(completion_tokens) if completion_tokens else None},
        "total_supervised_tokens": sum(completion_tokens),
        "total_tokens": {"p50": _percentile(total_tokens, 0.5),
                         "p95": _percentile(total_tokens, 0.95),
                         "max": max(total_tokens) if total_tokens else None},
        "examples_with_omissions": omitted,
        "behaviors": dict(per_behavior),
        "per_source": source_report,
        "rejected_by_reason": rejected_counts,
        "retention": retention,
        "errors": errors,
        "ok": not errors,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")

    if errors:
        print(f"FAIL: {len(errors)} tokenizer audit error(s)", file=sys.stderr)
        for err in errors[:20]:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print(f"OK: {len(rows)} examples fit {args.max_prompt}/{args.max_completion}/"
          f"{args.max_total}; prompt p95={report['prompt_tokens']['p95']} "
          f"completion p95={report['completion_tokens']['p95']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
