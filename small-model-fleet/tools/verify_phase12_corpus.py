"""Strict end-to-end verification of a Phase 12 approved-source corpus.

Runs ``smf_data_v6.verify_manifest_v6`` and then re-validates the corpus rows
themselves, independent of the manifest's own claims:

- every record declares exactly the canonical 14-tool interface;
- every tool call passes strict schema validation (required keys, types, no
  extra keys, no ``__malformed__`` carrier);
- no record comes from a dataset that is not approved in
  ``data/dataset_decisions.json``;
- no terminal ``finish`` follows a failed shell execution or failed write;
- no final assistant turn admits failure;
- ``meta.split`` agrees with the train/val files and groups stay disjoint.

Usage:
    py -3.12 tools/verify_phase12_corpus.py --out DIR [--json]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

import smf_paths  # noqa: E402

paths = smf_paths
paths.configure_local_env()

import smf_data as D  # noqa: E402
import smf_data_v6 as V6  # noqa: E402
import smf_license as LIC  # noqa: E402


def _rows(path: str) -> list[dict]:
    out = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.strip():
                out.append(json.loads(line))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--json", action="store_true", help="print the full JSON report")
    args = ap.parse_args()
    out_dir = args.out
    errors: list[str] = []

    verification = V6.verify_manifest_v6(out_dir)
    errors.extend(f"manifest:{e}" for e in verification["errors"])

    manifest = json.load(open(os.path.join(out_dir, "v6_manifest.json"), encoding="utf-8"))
    corpus = _rows(os.path.join(out_dir, "v6_corpus.jsonl"))
    train = _rows(os.path.join(out_dir, "v6_train.jsonl"))
    val = _rows(os.path.join(out_dir, "v6_val.jsonl"))

    if len(corpus) != manifest.get("n_records"):
        errors.append(f"corpus_rows:{len(corpus)}!={manifest.get('n_records')}")
    if len(train) != manifest.get("n_train"):
        errors.append(f"train_rows:{len(train)}!={manifest.get('n_train')}")
    if len(val) != manifest.get("n_val"):
        errors.append(f"val_rows:{len(val)}!={manifest.get('n_val')}")

    canonical = V6.canonical_tool_names()
    approved = set(LIC.APPROVING)
    decisions = LIC.load_decisions().get("datasets") or {}

    tool_counter: Counter = Counter()
    source_counter: Counter = Counter()
    split_counter: Counter = Counter()
    checked_calls = 0
    for rec in corpus:
        meta = rec.get("meta") or {}
        source_counter[rec.get("source")] += 1
        split_counter[meta.get("split")] += 1
        got = [D.tool_name(t) for t in rec.get("tools") or []]
        if got != canonical:
            errors.append(f"noncanonical_tools:{rec.get('source')}")
            break
        # Licence: the dataset id must still be approved in the registry.
        ds = rec.get("source")
        decision = decisions.get(ds) or {}
        if ds not in decisions:
            # Pi records carry the builder source name, not the dataset id.
            ds = (rec.get("license_decision") or {}).get("dataset_id")
            decision = decisions.get(ds) or {}
        if decision.get("decision") not in approved:
            errors.append(f"unapproved_source:{rec.get('source')}->{ds}")
            break
        problems = V6.validate_canonical_v6(rec)
        if problems:
            errors.append(f"record_invalid:{rec.get('source')}:"
                          f"{str(meta.get('raw_id'))[:60]}:{problems[:2]}")
            break
        for m in rec.get("messages") or []:
            for c in m.get("tool_calls") or []:
                checked_calls += 1
                tool_counter[D.tool_name(c)] += 1

    corpus_by_uid = {(r.get("meta") or {}).get("record_uid"): r for r in corpus}
    train_uids = {(r.get("meta") or {}).get("record_uid") for r in train}
    val_uids = {(r.get("meta") or {}).get("record_uid") for r in val}
    if train_uids & val_uids:
        errors.append(f"record_uid_in_both_splits:{len(train_uids & val_uids)}")
    if train_uids | val_uids != set(corpus_by_uid):
        errors.append("split_files_do_not_cover_corpus")
    mismatched = sum(1 for r in train if (r.get("meta") or {}).get("split") != "train")
    mismatched += sum(1 for r in val if (r.get("meta") or {}).get("split") != "val")
    if mismatched:
        errors.append(f"split_tag_mismatch:{mismatched}")
    train_groups = {V6.group_key_v6(r) for r in train}
    val_groups = {V6.group_key_v6(r) for r in val}
    if train_groups & val_groups:
        errors.append(f"group_leak:{len(train_groups & val_groups)}")

    report = {
        "out_dir": out_dir,
        "ok": not errors,
        "errors": errors[:50],
        "n_records": len(corpus),
        "n_train": len(train),
        "n_val": len(val),
        "artifacts_checked": verification["n_checked"],
        "by_source": dict(source_counter),
        "by_split": dict(split_counter),
        "tool_calls_checked": checked_calls,
        "tool_usage": {t: tool_counter.get(t, 0) for t in canonical},
    }
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"{'OK' if report['ok'] else 'FAILED'}: {out_dir}")
        print(f"  records={len(corpus)} train={len(train)} val={len(val)} "
              f"artifacts={verification['n_checked']} calls={checked_calls}")
        print(f"  by_source={dict(source_counter)}")
        print(f"  by_split={dict(split_counter)}")
        for e in errors[:20]:
            print(f"  ERROR {e}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
