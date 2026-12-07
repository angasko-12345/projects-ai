"""Build the V5 corpus for Phase 8 (CPU-only).

Usage:
    py -3.12 tools/build_corpus_v5.py [--maxdevv-files N] [--out D:\tmp\\small-model-fleet\\phase-8-v4-distillation]

Writes (all under the phase-8 dir):
    v5_manifest.json, v5_corpus.jsonl (train+val, canonical V5 records),
    v5_quality_scores.json, v5_rejected.json, corpus_stats.json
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
import smf_license as LIC  # noqa: E402

paths = smf_paths
paths.configure_local_env()

import smf_data_v5 as V5  # noqa: E402

PHASE8 = paths.temp_path("phase-8-v4-distillation")


def build_sources(thomas: list[str], maxdevv: list[str], fable5: str | None) -> dict:
    """Phase 10A source specs. Decisions come from data/dataset_decisions.json.

    Quarantined sources stay in the spec; ``V5.build_v5`` raises
    ``QuarantineError`` and the caller exits nonzero.
    """
    catalog = LIC.load_catalog()
    decisions = LIC.load_decisions()
    missing = LIC.check_catalog_completeness(catalog, decisions)
    if missing:
        raise LIC.CatalogMissError(
            "ingested sources missing from the catalogue: " + ", ".join(missing))

    sources: dict = {}
    if thomas:
        sources["pi_thomas"] = {
            "dataset_id": "thomasmustier/pi-computer-use-sessions",
            "adapter": V5.adapt_pi_sessions,
            "args": {"paths": thomas, "source": "pi_thomas",
                     "name_map": V5.THOMAS_PI_NAME_MAP, "source_type": "pi_session_v5"},
        }
    if maxdevv:
        sources["pi_maxdevv"] = {
            "dataset_id": "MaxDevv/real-pi-coding-agent-traces-sessions",
            "adapter": V5.adapt_pi_sessions,
            "args": {"paths": maxdevv, "source": "pi_maxdevv",
                     "name_map": V5.MAXDEVV_PI_NAME_MAP, "source_type": "pi_session_v5"},
        }
    if fable5:
        sources["fable5"] = {
            "dataset_id": "Nexlab/fable5-agentic-coding-sft",
            "adapter": V5.adapt_fable5,
            "args": {"paths": [fable5], "source": "fable5", "source_type": "coding_fable5_v5"},
        }

    out: dict = {}
    for name, spec in sources.items():
        entry = decisions["datasets"].get(spec["dataset_id"])
        if entry is None:
            raise LIC.CatalogMissError(f"{spec['dataset_id']}: no decision recorded")
        if entry["decision"] == "QUARANTINE":
            # Leave the spec; V5.build_v5 raises QuarantineError.
            out[name] = spec
            continue
        decision = LIC.assert_trainable(spec["dataset_id"], catalog=catalog, decisions=decisions)
        spec["revision"] = decision["revision"]
        spec["decision"] = decision
        out[name] = spec
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--maxdevv-files", type=int, default=0,
                    help="MaxDevv file cap; 0 = all (default)")
    ap.add_argument("--thomas-files", type=int, default=0, help="Thomas file cap; 0 = all")
    ap.add_argument("--fable5-sample-lines", type=int, default=20000,
                    help="cap fable5 lines parsed (full = 589MB is slow; default 20k)")
    ap.add_argument("--out", default=PHASE8)
    args = ap.parse_args()

    data_cache = paths.temp_path("data-cache")
    thomas = glob.glob(os.path.join(data_cache, "pi_computer_use_sessions", "datasets--*", "snapshots", "*", "*.jsonl"))
    maxdevv = glob.glob(os.path.join(data_cache, "real_pi_coding_traces", "datasets--*", "snapshots", "*", "*.jsonl"))
    fable5 = glob.glob(os.path.join(data_cache, "fable5_coding_sft", "datasets--*", "snapshots", "*", "sft_curated_full.jsonl"))
    if args.thomas_files:
        thomas = thomas[: args.thomas_files]
    if args.maxdevv_files:
        maxdevv = maxdevv[: args.maxdevv_files]

    print(f"sources: thomas={len(thomas)} maxdevv={len(maxdevv)} fable5={len(fable5)}", flush=True)
    try:
        sources = build_sources(thomas, maxdevv, fable5[0] if fable5 else None)
        built = V5.build_v5(sources, seed=7)
    except LIC.QuarantineError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        print("Resolve the quarantined entries in data/dataset_decisions.json "
              "(human review) before building.", file=sys.stderr)
        return 2
    train, val, records = built["train"], built["val"], built["records"]
    quality, rejected = built["quality"], built["rejected"]
    print(f"built: train={len(train)} val={len(val)} records={len(records)} rejected={len(rejected)}", flush=True)

    manifest = V5.manifest_v5(train, val, records, quality, rejected, sources, V5.sampling_plans_v5(),
                              license_decisions=built.get("license_decisions"))
    os.makedirs(args.out, exist_ok=True)

    with open(os.path.join(args.out, "v5_manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False, default=str)
    with open(os.path.join(args.out, "v5_corpus.jsonl"), "w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    with open(os.path.join(args.out, "v5_quality_scores.json"), "w", encoding="utf-8") as fh:
        json.dump(built["quality_scores"], fh, indent=2, ensure_ascii=False, default=str)
    with open(os.path.join(args.out, "v5_rejected.json"), "w", encoding="utf-8") as fh:
        json.dump(rejected, fh, indent=2, ensure_ascii=False, default=str)

    stats = {
        "n_train": len(train), "n_val": len(val), "n_records": len(records),
        "n_rejected": len(rejected), "behavior_coverage": quality,
        "quality_score": {
            "n": len(built["quality_scores"]),
            "mean": round(sum(built["quality_scores"].values()) / len(built["quality_scores"]), 3) if built["quality_scores"] else 0,
        },
        "sources": {k: len(v) if isinstance(v, list) else v for k, v in sources.items()},
    }
    with open(os.path.join(args.out, "corpus_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=2, ensure_ascii=False, default=str)
    print(json.dumps(stats["behavior_coverage"], indent=1)[:1200])
    print(f"wrote {args.out}/v5_manifest.json, v5_corpus.jsonl, v5_quality_scores.json, v5_rejected.json, corpus_stats.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
