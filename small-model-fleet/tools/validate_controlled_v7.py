"""Validate human-authored V7 controlled demonstrations.

This is the independent gate for ``data/v7_controlled_demo_schema.json``. It
never authors, repairs, or synthesizes a demonstration. A missing directory, an
empty file, a model-generated label, a missing reviewer, benchmark text, or an
invalid tool call is a hard failure.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

import smf_paths  # noqa: E402

paths = smf_paths
paths.configure_local_env()

import smf_data_v7 as V7  # noqa: E402

DEFAULT_SCHEMA = os.path.join(ROOT, "data", "v7_controlled_demo_schema.json")
DEFAULT_BENCH = os.path.join(ROOT, "bench")


def _load_schema(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _schema_required(schema: dict) -> list[str]:
    return list((schema.get("items") or schema).get("required") or [])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dir", required=True, help="directory of controlled *.jsonl files")
    ap.add_argument("--schema", default=DEFAULT_SCHEMA)
    ap.add_argument("--bench-dir", default=DEFAULT_BENCH)
    ap.add_argument("--out", default=None, help="optional JSON report path")
    args = ap.parse_args()

    if not os.path.isdir(args.dir):
        print(f"FATAL: controlled directory missing: {args.dir}", file=sys.stderr)
        return 2
    files = sorted(glob.glob(os.path.join(args.dir, "*.jsonl")))
    if not files:
        print(f"FATAL: no controlled *.jsonl files in {args.dir}", file=sys.stderr)
        return 2
    if not os.path.isfile(args.schema):
        print(f"FATAL: controlled-demo schema missing: {args.schema}", file=sys.stderr)
        return 2
    schema = _load_schema(args.schema)
    required = _schema_required(schema)
    try:
        bench_texts = V7.load_bench_texts_v7(args.bench_dir)
    except V7.V7GateError as exc:
        print(f"FATAL: benchmark gate: {'; '.join(exc.errors)}", file=sys.stderr)
        return 2

    errors: list[str] = []
    records: list[dict] = []
    seen_ids: set[str] = set()
    reviewers: set[str] = set()
    behaviors: set[str] = set()
    per_file: dict[str, dict] = {}
    for path in files:
        name = os.path.basename(path)
        per_file[name] = {"rows": 0, "valid": 0, "invalid": 0}
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line_no, line in enumerate(fh, 1):
                if not line.strip():
                    continue
                per_file[name]["rows"] += 1
                try:
                    demo = json.loads(line)
                except Exception as exc:
                    errors.append(f"{name}:{line_no}: malformed_json: {exc}")
                    per_file[name]["invalid"] += 1
                    continue
                missing = [k for k in required if k not in demo]
                if missing:
                    errors.append(f"{name}:{line_no}: missing_schema_fields: {','.join(missing)}")
                    per_file[name]["invalid"] += 1
                    continue
                demo_id = str(demo.get("demo_id") or "")
                if demo_id in seen_ids:
                    errors.append(f"{name}:{line_no}: duplicate_demo_id: {demo_id}")
                    per_file[name]["invalid"] += 1
                    continue
                record, problems = V7.validate_controlled_demo_v7(
                    demo, len(records), bench_texts)
                if problems:
                    errors.extend(f"{name}:{line_no}:{demo_id}:{p}" for p in problems)
                    per_file[name]["invalid"] += 1
                    continue
                seen_ids.add(demo_id)
                records.append(record)
                per_file[name]["valid"] += 1
                meta = record.get("meta") or {}
                reviewers.update(meta.get("reviewers") or [])
                behaviors.update(meta.get("behavior_labels") or [])

    if not records:
        errors.append("no valid controlled demonstrations")
    if len(reviewers) < 2:
        errors.append(f"fewer than two distinct reviewers across the set: {sorted(reviewers)}")

    report = {
        "schema": os.path.abspath(args.schema),
        "schema_version": schema.get("$id") or schema.get("title"),
        "dir": os.path.abspath(args.dir),
        "files": per_file,
        "valid_records": len(records),
        "invalid_records": sum(v["invalid"] for v in per_file.values()),
        "reviewers": sorted(reviewers),
        "behaviors": sorted(behaviors),
        "errors": errors,
        "ok": not errors,
    }
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=1, sort_keys=True)
            fh.write("\n")
    if errors:
        print(f"FAIL: {len(errors)} controlled-demo error(s)", file=sys.stderr)
        for err in errors[:40]:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print(f"OK: {len(records)} controlled demonstrations from {len(files)} file(s); "
          f"reviewers={sorted(reviewers)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
