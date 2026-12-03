"""Independently verify a built V7 corpus directory.

Re-hashes every artifact and re-derives UIDs, split disjointness, licence
provenance, token envelope, tool order, recovery-label source, and every
behavior floor. Never writes to the corpus.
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
import smf_data_v7 as V7  # noqa: E402
import smf_license as LIC  # noqa: E402


def _load_jsonl(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _check_example(e: dict, errors: list[str]) -> None:
    uid = e.get("example_uid")
    record_uid = e.get("record_uid")
    target_index = e.get("target_index")
    target_sha = e.get("target_sha256")
    if not uid or not record_uid or target_index is None or not target_sha:
        errors.append(f"missing_provenance:{uid}")
        return
    if V7.example_uid_v7(record_uid, int(target_index), target_sha) != uid:
        errors.append(f"example_uid_mismatch:{uid}")
    expected_record = V7._uid(
        "v7r_", e.get("dataset_id"), e.get("revision"), e.get("raw_id"),
        "" if e.get("source_line") is None else e.get("source_line"))
    if expected_record != record_uid:
        errors.append(f"record_uid_mismatch:{uid}")
    expected_group = V7._uid("v7g_", e.get("dataset_id"), e.get("group_id"))
    if expected_group != e.get("group_uid"):
        errors.append(f"group_uid_mismatch:{uid}")
    if not e.get("license") or not e.get("license_decision"):
        errors.append(f"missing_license:{uid}")
    elif (e.get("license_decision") or {}).get("status") not in LIC.APPROVING:
        errors.append(f"license_not_approving:{uid}")
    elif (e.get("license_decision") or {}).get("fixture"):
        errors.append(f"fixture_license:{uid}")
    if str(e.get("dataset_id") or "").startswith("fixture/") \
            or e.get("dataset_id") in V7.QUARANTINED_DATASETS:
        errors.append(f"quarantined_source:{uid}")
    names = [D.tool_name(t) for t in (e.get("tools") or [])]
    if names != V7.TOOL_NAMES:
        errors.append(f"tool_order:{uid}")
    if not (e.get("completion_text") or "").strip():
        errors.append(f"empty_target:{uid}")
    if int(e.get("prompt_tokens") or 0) > V7.MAX_PROMPT_TOKENS:
        errors.append(f"prompt_too_long:{uid}")
    if int(e.get("completion_tokens") or 0) > V7.MAX_COMPLETION_TOKENS:
        errors.append(f"completion_too_long:{uid}")
    if int(e.get("total_tokens") or 0) > V7.MAX_TOTAL_TOKENS:
        errors.append(f"total_too_long:{uid}")
    if (e.get("context") or {}).get("policy") != V7.CONTEXT_POLICY:
        errors.append(f"context_policy:{uid}")
    if not (e.get("context") or {}).get("first_user_preserved"):
        errors.append(f"first_user_not_preserved:{uid}")
    calls = (e.get("target_message") or {}).get("tool_calls") or []
    if len(calls) > 1:
        errors.append(f"multi_call_target:{uid}")
    if calls:
        bad = D.validate_call(D.tools_by_name(V7.TOOLS), calls[0])
        if bad:
            errors.append(f"invalid_target_call:{uid}:{';'.join(bad[:2])}")
    if (e.get("target_message") or {}).get("content") != e.get("completion_text"):
        errors.append(f"target_text_mismatch:{uid}")
    recovery = e.get("recovery_label")
    if recovery:
        if e.get("label_source") not in ("manual_review", "controlled_demo"):
            errors.append(f"recovery_label_not_manual:{uid}")
        if not (recovery.get("reviewers") or e.get("reviewers")):
            errors.append(f"recovery_label_without_reviewer:{uid}")
        if recovery.get("status") != "verified_recovery":
            errors.append(f"recovery_label_not_verified:{uid}")


def verify(out_dir: str) -> dict:
    base = V7.verify_v7(out_dir)
    errors = list(base.get("errors") or [])
    manifest_path = os.path.join(out_dir, "v7_manifest.json")
    if not os.path.exists(manifest_path):
        return {"ok": False, "errors": errors, "checked": base.get("checked") or []}
    with open(manifest_path, encoding="utf-8") as fh:
        manifest = json.load(fh)

    corpus_path = os.path.join(out_dir, "v7_corpus.jsonl")
    train_path = os.path.join(out_dir, "v7_train.jsonl")
    val_path = os.path.join(out_dir, "v7_val.jsonl")
    if not all(os.path.exists(p) for p in (corpus_path, train_path, val_path)):
        return {"ok": False, "errors": errors, "checked": base.get("checked") or []}
    rows = _load_jsonl(corpus_path)
    train = _load_jsonl(train_path)
    val = _load_jsonl(val_path)

    for e in rows:
        _check_example(e, errors)

    uids = [e.get("example_uid") for e in rows]
    if len(set(uids)) != len(uids):
        errors.append("duplicate_example_uid")
    train_groups = {e.get("group_uid") for e in train}
    val_groups = {e.get("group_uid") for e in val}
    if not train_groups.isdisjoint(val_groups):
        errors.append("train_val_group_overlap")
    if {e.get("example_uid") for e in train} & {e.get("example_uid") for e in val}:
        errors.append("train_val_example_overlap")
    if {e.get("example_uid") for e in train} | {e.get("example_uid") for e in val} != set(uids):
        errors.append("split_not_partition")

    floors = (manifest.get("build_config") or {}).get("floors") or {}
    report = V7.floor_report_v7(rows, floors)
    for behavior in report.get("missing") or []:
        errors.append(f"floor_unmet:{behavior}")
    for behavior in report.get("val_missing") or []:
        errors.append(f"floor_missing_from_validation:{behavior}")
    stored = manifest.get("floors") or {}
    if stored.get("floor_counts") != report.get("floor_counts"):
        errors.append("manifest_floor_counts_mismatch")

    controlled = manifest.get("controlled_demos") or {}
    reviewers = [r for r in (controlled.get("reviewers") or []) if str(r).strip()]
    if len(set(reviewers)) < 2:
        errors.append("controlled_demos_need_two_reviewers")
    if not controlled.get("records"):
        errors.append("controlled_demos_missing")
    if not (manifest.get("contamination") or {}).get("ok"):
        errors.append("contamination_not_clear")

    uid_proof = manifest.get("uid_proof") or {}
    if uid_proof.get("n_unique_example_uid") != len(set(uids)):
        errors.append("manifest_uid_proof_mismatch")
    split_proof = manifest.get("split_proof") or {}
    if not split_proof.get("disjoint"):
        errors.append("manifest_split_not_disjoint")
    if split_proof.get("overlap"):
        errors.append("manifest_split_overlap")

    return {"ok": not errors, "errors": errors, "checked": base.get("checked") or [],
            "n_examples": len(rows), "n_train": len(train), "n_val": len(val)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", required=True, help="built V7 corpus directory")
    args = ap.parse_args()
    result = verify(args.out)
    if result.get("ok"):
        print(f"OK: {result.get('n_examples')} examples "
              f"({result.get('n_train')} train / {result.get('n_val')} val), "
              f"{len(result.get('checked') or [])} artifacts checked")
        return 0
    print("FAIL: V7 corpus verification", file=sys.stderr)
    for err in result.get("errors") or []:
        print(f"  - {err}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
