"""CPU dry-run of the SFT v4 data pipeline against cached public sources.

Usage:
    py -3.12 tools/dryrun_v4.py
    py -3.12 tools/dryrun_v4.py --out D:\\tmp\\small-model-fleet\\v4_dryrun_summary.json

Prints the stats of a real V4 build and writes a JSON summary. Structural
check: every final target must be a non-empty assistant message. No GPU, no
training, no benchmark use.
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
import smf_data_v4 as V4  # noqa: E402

DEFAULT_SOURCES = {
    "xlam": r"D:\tmp\small-model-fleet\data-cache\xlam_function_calling_60k.json",
    "hermes": r"D:\tmp\small-model-fleet\data-cache\func-calling.json",
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=r"D:\tmp\small-model-fleet\v4_dryrun_summary.json")
    ap.add_argument("--sources", default=None, help="JSON {name: path} to override defaults")
    args = ap.parse_args()

    sources = json.loads(args.sources) if args.sources else dict(DEFAULT_SOURCES)
    train, val, records, quality, rejected = V4.build_v4(sources, seed=7)

    target_ok, target_fail = 0, 0
    for r in train + val:
        clean = [m for m in r["messages"] if m["role"] != "system"]
        if V4.validate_final_target_v4(clean):
            target_fail += 1
        else:
            target_ok += 1

    summary = {
        "n_train": len(train),
        "n_val": len(val),
        "n_records": len(records),
        "rejected": len(rejected),
        "target_check": {"ok": target_ok, "fail": target_fail},
        "quality": quality,
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, ensure_ascii=False, default=str)
    print(json.dumps(summary, indent=2, default=str)[:3000])
    return 0 if target_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
