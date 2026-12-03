"""Independently verify a Phase 12 corpus, or compare two builds.

This does not trust the builder's success message. It re-hashes every listed
artifact, re-derives example and split identities, checks source accounting,
and can compare two output directories after removing the timestamp and the
manifest inventory whose hash necessarily changes between builds.

Usage::

    python tools/verify_corpus_phase12.py --corpus <dir>
    python tools/verify_corpus_phase12.py --compare <a> <b>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, HERE)

import smf_paths  # noqa: E402

smf_paths.configure_local_env()

import build_corpus_phase12 as B12  # noqa: E402


def _canonical(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _manifest_digest(manifest: dict, drop_artifacts: set[str]) -> str:
    copy = json.loads(json.dumps(manifest))
    copy.pop("generated_utc", None)
    copy.pop("self_check", None)
    arts = dict(copy.get("artifacts") or {})
    for name in drop_artifacts:
        arts.pop(name, None)
    copy["artifacts"] = arts
    return hashlib.sha256(_canonical(copy).encode()).hexdigest()


def compare(a: str, b: str) -> dict:
    with open(os.path.join(a, "v8_manifest.json"), encoding="utf-8") as fh:
        ma = json.load(fh)
    with open(os.path.join(b, "v8_manifest.json"), encoding="utf-8") as fh:
        mb = json.load(fh)
    drop = {"v8_artifact_inventory.json"}
    errors = []
    if ma.get("n_examples") != mb.get("n_examples"):
        errors.append("n_examples")
    if ma.get("by_source") != mb.get("by_source"):
        errors.append("by_source")
    if ma.get("by_source_train") != mb.get("by_source_train"):
        errors.append("by_source_train")
    if ma.get("by_source_val") != mb.get("by_source_val"):
        errors.append("by_source_val")
    if ma.get("split_proof") != mb.get("split_proof"):
        errors.append("split_proof")
    arts_a = {k: v.get("sha256") for k, v in (ma.get("artifacts") or {}).items()
              if k not in drop}
    arts_b = {k: v.get("sha256") for k, v in (mb.get("artifacts") or {}).items()
              if k not in drop}
    if arts_a != arts_b:
        errors.append("artifact_hashes")
    da = _manifest_digest(ma, drop)
    db = _manifest_digest(mb, drop)
    if da != db:
        errors.append("manifest_payload")
    return {
        "a": os.path.abspath(a), "b": os.path.abspath(b),
        "deterministic": not errors, "errors": errors,
        "manifest_sha256_a": da, "manifest_sha256_b": db,
        "artifact_differences": sorted(
            set(arts_a) ^ set(arts_b)
            | {k for k in set(arts_a) & set(arts_b) if arts_a[k] != arts_b[k]}),
        "excluded": sorted(drop | {"generated_utc", "self_check"}),
        "note": "v8_artifact_inventory.json embeds the manifest hash and is excluded from the comparison.",
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", default=None)
    ap.add_argument("--compare", nargs=2, metavar=("A", "B"), default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    if args.compare:
        report = compare(*args.compare)
        print(json.dumps(report, indent=1, sort_keys=True))
        if args.out:
            with open(args.out, "w", encoding="utf-8") as fh:
                json.dump(report, fh, indent=1, sort_keys=True)
                fh.write("\n")
        return 0 if report["deterministic"] else 1
    if not args.corpus:
        ap.error("pass --corpus DIR or --compare A B")
    report = B12.verify(args.corpus)
    print(json.dumps(report, indent=1, sort_keys=True))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=1, sort_keys=True)
            fh.write("\n")
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
