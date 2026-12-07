"""Real-cache smoke build for V6 (Phase 9 stabilization).

Copies capped rows of the real cached OpenHands/Whitecircle/Codex sources and
the real Pi Thomas session files into a new scratch ``raw/`` directory, then runs
``tools/build_corpus_v6.py`` offline against the real Phase 8 catalogue. Source
caches are only read; their size and mtime are asserted unchanged.

The smoke fails closed when:

* a quarantined source is accepted (exit code 2 and no output directory),
* an existing V6 manifest would be overwritten (exit code 4),
* the build crashes or a post-build gate rejects the corpus,
* ``verify_manifest_v6`` finds a missing/mismatched artifact,
* duplicate or missing ``record_uid`` values appear,
* a quarantined dataset id reaches a record or the manifest,
* the split leaks a group across train/val,
* no terminal ``finish``/``ask_user`` record exists.

Usage:
    python tools/smoke_v6_real_cache.py [--out DIR] [--raw-source DIR]
        [--pi-cache DIR] [--catalog FILE] [--openhands-rows N]
        [--whitecircle-rows N] [--codex-rows N] [--pi-files N]
"""

from __future__ import annotations

import argparse
import datetime
import glob
import hashlib
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

import smf_paths  # noqa: E402

paths = smf_paths
paths.configure_local_env()

import smf_license as LIC  # noqa: E402
import smf_data_v6 as V6  # noqa: E402

APPROVED = ("openhands", "whitecircle", "codex", "pi_thomas")
QUARANTINED = {
    "pi_maxdevv": "MaxDevv/real-pi-coding-agent-traces-sessions",
    "fable5": "Nexlab/fable5-agentic-coding-sft",
}
EXPECTED_SOURCES = {
    "openhands": V6.OPENHANDS_DS,
    "whitecircle": V6.WHITECIRCLE_DS,
    "codex": V6.CODEX_DS,
    "pi_thomas": "pi_thomas",
}


class SmokeFailure(RuntimeError):
    """A smoke check failed; the message is the evidence."""


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _stat(path: str) -> dict:
    st = os.stat(path)
    return {"bytes": st.st_size, "mtime_ns": st.st_mtime_ns}


def _cap(src: str, dst: str, limit: int) -> int:
    """Write the first ``limit`` raw lines to ``dst``; never touch ``src``."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    n = 0
    with open(src, encoding="utf-8", errors="replace") as fh, \
            open(dst, "w", encoding="utf-8", newline="\n") as out:
        for line in fh:
            if n >= limit:
                break
            out.write(line)
            n += 1
    if n == 0:
        raise SmokeFailure(f"no rows read from {src}")
    return n


def _copy_pi(cache_root: str, dst: str, limit: int) -> list[tuple[str, str]]:
    files = sorted(glob.glob(os.path.join(
        cache_root, "datasets--*", "snapshots", "*", "*.jsonl")))
    if not files:
        files = sorted(glob.glob(os.path.join(cache_root, "*.jsonl")))
    if limit:
        files = files[:limit]
    if not files:
        raise SmokeFailure(f"no Pi jsonl files under {cache_root}")
    os.makedirs(dst, exist_ok=True)
    pairs = []
    for i, src in enumerate(files):
        target = os.path.join(dst, os.path.basename(src))
        if os.path.exists(target):
            stem, ext = os.path.splitext(os.path.basename(src))
            target = os.path.join(dst, f"{stem}_{i}{ext}")
        shutil.copyfile(src, target)
        pairs.append((src, target))
    return pairs


def _builder_cmd(out_dir: str, raw_dir: str, catalog: str, sources: str) -> list[str]:
    return [sys.executable, os.path.join(HERE, "build_corpus_v6.py"),
            "--sources", sources, "--offline", "--raw-dir", raw_dir,
            "--catalog", catalog, "--out", out_dir]


def _run_builder(out_dir: str, raw_dir: str, catalog: str,
                 sources: str) -> tuple[list[str], subprocess.CompletedProcess]:
    cmd = _builder_cmd(out_dir, raw_dir, catalog, sources)
    proc = subprocess.run(cmd, cwd=ROOT, text=True, encoding="utf-8",
                          errors="replace", capture_output=True)
    return cmd, proc


def _quarantine_checks(out_root: str, raw_dir: str, catalog: str) -> list[dict]:
    """Each quarantined source must exit 2 without creating its output dir."""
    results = []
    for source, ds_id in QUARANTINED.items():
        probe = os.path.join(out_root, f"quarantine-refusal-{source}")
        if os.path.exists(probe):
            raise SmokeFailure(f"quarantine probe dir already exists: {probe}")
        cmd, proc = _run_builder(probe, raw_dir, catalog, source)
        created = os.path.exists(probe)
        passed = proc.returncode == 2 and not created
        print(f"quarantine {source}: exit={proc.returncode} dir_created={created} "
              f"{'OK' if passed else 'FAIL'}")
        results.append({"source": source, "dataset_id": ds_id,
                        "exit_code": proc.returncode, "dir_created": created,
                        "passed": passed, "stderr_tail": proc.stderr.strip()[-400:]})
        if not passed:
            raise SmokeFailure(
                f"quarantine {source}: expected exit 2 and no output dir; "
                f"got exit {proc.returncode}, dir_created={created}")
    return results


def _overwrite_check(out_root: str, raw_dir: str, catalog: str) -> dict:
    """An existing V6 manifest must be refused before any gate or build."""
    probe = os.path.join(out_root, "overwrite-refusal")
    os.makedirs(probe)
    manifest_path = os.path.join(probe, "v6_manifest.json")
    sentinel = {"sentinel": "must-not-be-overwritten"}
    with open(manifest_path, "w", encoding="utf-8") as fh:
        json.dump(sentinel, fh)
    before = _sha256(manifest_path)
    cmd, proc = _run_builder(probe, raw_dir, catalog, "openhands")
    after = _sha256(manifest_path)
    passed = proc.returncode == 4 and before == after
    print(f"overwrite refusal: exit={proc.returncode} manifest_unchanged={before == after} "
          f"{'OK' if passed else 'FAIL'}")
    if not passed:
        raise SmokeFailure(
            f"overwrite refusal: expected exit 4 and unchanged manifest; "
            f"got exit {proc.returncode}, changed={before != after}")
    return {"exit_code": proc.returncode, "manifest_unchanged": before == after,
            "passed": passed}


def _load_jsonl(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _verify(out_dir: str, expected_sources: list[str]) -> dict:
    problems: list[str] = []
    verification = V6.verify_manifest_v6(out_dir)
    if not verification["ok"]:
        problems.extend(f"manifest:{e}" for e in verification["errors"])

    with open(os.path.join(out_dir, "v6_manifest.json"), encoding="utf-8") as fh:
        manifest = json.load(fh)
    rows = _load_jsonl(os.path.join(out_dir, "v6_corpus.jsonl"))
    train = _load_jsonl(os.path.join(out_dir, "v6_train.jsonl"))
    val = _load_jsonl(os.path.join(out_dir, "v6_val.jsonl"))

    if manifest.get("n_records") != len(rows):
        problems.append(f"n_records:{manifest.get('n_records')}!={len(rows)}")
    if manifest.get("n_train") != len(train) or manifest.get("n_val") != len(val):
        problems.append("split_counts_mismatch")
    if len(train) + len(val) != len(rows):
        problems.append("train_val_total_mismatch")
    if len(manifest.get("artifacts") or {}) != verification["n_checked"]:
        problems.append("artifact_inventory_incomplete")

    selection = manifest.get("source_selection")
    if selection != expected_sources:
        problems.append(f"source_selection:{selection}")

    by_source = manifest.get("by_source") or {}
    recomputed_by_source: dict[str, int] = {}
    for r in rows:
        recomputed_by_source[r["source"]] = recomputed_by_source.get(r["source"], 0) + 1
    if by_source != recomputed_by_source:
        problems.append(f"by_source:{by_source}!={recomputed_by_source}")
    expected_ids = {EXPECTED_SOURCES[s] for s in expected_sources}
    if set(recomputed_by_source) != expected_ids:
        problems.append(f"unexpected_sources:{sorted(set(recomputed_by_source) ^ expected_ids)}")
    for source, expected_id in EXPECTED_SOURCES.items():
        if source in expected_sources and recomputed_by_source.get(expected_id, 0) == 0:
            problems.append(f"zero_records:{source}")

    uids = [(r.get("meta") or {}).get("record_uid") for r in rows]
    if not all(uids):
        problems.append("missing_record_uid")
    if len(set(uids)) != len(uids):
        problems.append(f"duplicate_record_uid:{len(uids) - len(set(uids))}")
    raw_keys = [(r["source"], (r.get("meta") or {}).get("raw_id")) for r in rows]
    if not all(k[1] for k in raw_keys):
        problems.append("missing_raw_id")
    if len(set(raw_keys)) != len(raw_keys):
        problems.append(f"duplicate_source_raw_id:{len(raw_keys) - len(set(raw_keys))}")

    quarantine_ids = set(QUARANTINED.values())
    leaked = [r for r in rows
              if r["source"] in quarantine_ids
              or ((r.get("license_decision") or {}).get("dataset_id") in quarantine_ids)]
    if leaked:
        problems.append(f"quarantined_records:{len(leaked)}")
    for name, spec in (manifest.get("sources") or {}).items():
        if isinstance(spec, dict) and spec.get("dataset_id") in quarantine_ids:
            problems.append(f"quarantined_manifest_source:{name}")
    for r in rows:
        decision = r.get("license_decision") or {}
        if decision.get("status") not in LIC.APPROVING:
            problems.append(f"non_approving_status:{decision.get('status')}")
            break

    train_groups = {V6.group_key_v6(r) for r in train}
    val_groups = {V6.group_key_v6(r) for r in val}
    if not train_groups.isdisjoint(val_groups):
        problems.append(f"group_leak:{len(train_groups & val_groups)}")

    audit = V6.lifecycle_audit_v6(rows)
    manifest_audit = manifest.get("lifecycle_audit") or {}
    for key in ("explicit_finish", "explicit_ask_user", "ask_user_terminal",
                "ask_user_midtrajectory", "invalid_records"):
        if manifest_audit.get(key) != audit.get(key):
            problems.append(f"lifecycle_audit_mismatch:{key}")
    terminal = audit["explicit_finish"] + audit["explicit_ask_user"]
    if terminal <= 0:
        problems.append("no_terminal_lifecycle_records")
    gate = manifest.get("lifecycle_gate") or {}
    if gate.get("terminal_lifecycle_records") != terminal:
        problems.append("lifecycle_gate_mismatch")

    coverage = manifest.get("behavior_coverage") or {}
    summary = {
        "n_records": len(rows),
        "n_train": len(train),
        "n_val": len(val),
        "n_rejected": manifest.get("n_rejected"),
        "by_source": recomputed_by_source,
        "record_uids_unique": len(set(uids)) == len(uids),
        "source_raw_ids_unique": len(set(raw_keys)) == len(raw_keys),
        "lifecycle": audit,
        "recovery": {
            "candidates": coverage.get("recovery_candidates"),
            "verified": coverage.get("recovery_verified"),
            "unverified": coverage.get("recovery_unverified"),
            "verification_after_write": coverage.get("verification_after_write"),
        },
        "partitions": (manifest.get("partitions") or {}).get("counts"),
        "artifacts_checked": verification["n_checked"],
        "verification_ok": verification["ok"],
    }
    if problems:
        raise SmokeFailure("verification failed: " + "; ".join(problems))
    return summary


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None,
                    help="new (non-existent) scratch output directory")
    ap.add_argument("--raw-source", default=None,
                    help="cached raw input directory (default: phase-9-v6/raw)")
    ap.add_argument("--pi-cache", default=None,
                    help="Pi Thomas snapshot root (default: data-cache/pi_computer_use_sessions)")
    ap.add_argument("--catalog", default=None,
                    help="generated Phase 8 catalogue (default: smf_license.default_catalog_path)")
    ap.add_argument("--openhands-rows", type=int, default=40)
    ap.add_argument("--whitecircle-rows", type=int, default=40)
    ap.add_argument("--codex-rows", type=int, default=120)
    ap.add_argument("--pi-files", type=int, default=0, help="0 = all cached Pi files")
    args = ap.parse_args()

    raw_source = args.raw_source or os.path.join(paths.temp_path("phase-9-v6"), "raw")
    pi_cache = args.pi_cache or os.path.join(
        paths.temp_path("data-cache"), "pi_computer_use_sessions")
    catalog = args.catalog or LIC.default_catalog_path()
    if not catalog or not os.path.exists(catalog):
        print("FATAL: real Phase 8 catalogue not found; pass --catalog", file=sys.stderr)
        return 3
    if not os.path.isdir(raw_source):
        print(f"FATAL: raw source dir not found: {raw_source}", file=sys.stderr)
        return 3
    if not os.path.isdir(pi_cache):
        print(f"FATAL: Pi cache not found: {pi_cache}", file=sys.stderr)
        return 3
    sources = [
        os.path.join(raw_source, "openhands_resolved.jsonl"),
        os.path.join(raw_source, "whitecircle_rows.jsonl"),
        os.path.join(raw_source, "trajectories.train.jsonl"),
        os.path.join(raw_source, "trajectories.eval.jsonl"),
    ]
    missing = [p for p in sources if not os.path.exists(p)]
    if missing:
        print(f"FATAL: missing raw source files: {missing}", file=sys.stderr)
        return 3

    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = args.out or paths.temp_path(
        "phase-9-stabilization", f"real-cache-smoke-{stamp}-{os.getpid()}")
    if os.path.exists(out_dir):
        print(f"FATAL: --out must be a new directory, already exists: {out_dir}",
              file=sys.stderr)
        return 4
    os.makedirs(out_dir)
    report: dict = {"generated_utc": datetime.datetime.now(
        datetime.timezone.utc).isoformat(), "out_dir": out_dir,
        "raw_source": raw_source, "pi_cache": pi_cache, "catalog": catalog}

    try:
        raw_out = os.path.join(out_dir, "raw")
        os.makedirs(raw_out)
        source_stats_before = {p: _stat(p) for p in sources}
        rows = {}
        rows["openhands_resolved.jsonl"] = _cap(
            sources[0], os.path.join(raw_out, "openhands_resolved.jsonl"),
            args.openhands_rows)
        rows["whitecircle_rows.jsonl"] = _cap(
            sources[1], os.path.join(raw_out, "whitecircle_rows.jsonl"),
            args.whitecircle_rows)
        rows["trajectories.train.jsonl"] = _cap(
            sources[2], os.path.join(raw_out, "trajectories.train.jsonl"),
            args.codex_rows)
        rows["trajectories.eval.jsonl"] = _cap(
            sources[3], os.path.join(raw_out, "trajectories.eval.jsonl"),
            args.codex_rows)
        pi_pairs = _copy_pi(pi_cache, os.path.join(raw_out, "pi_thomas"),
                            args.pi_files)
        source_stats_before.update({src: _stat(src) for src, _ in pi_pairs})
        report["capped_rows"] = rows
        report["pi_files_copied"] = len(pi_pairs)
        report["scratch_sha256"] = {
            name: _sha256(os.path.join(raw_out, name)) for name in rows}
        print(f"scratch raw: {raw_out}")
        print(f"capped rows: {rows}; pi files: {len(pi_pairs)}")

        report["quarantine_checks"] = _quarantine_checks(
            out_dir, raw_out, catalog)
        report["overwrite_check"] = _overwrite_check(out_dir, raw_out, catalog)

        cmd, proc = _run_builder(
            out_dir, raw_out, catalog, ",".join(APPROVED))
        report["build"] = {"command": cmd, "exit_code": proc.returncode,
                           "stdout": proc.stdout, "stderr": proc.stderr}
        print(proc.stdout.rstrip())
        if proc.returncode != 0:
            print(proc.stderr.rstrip(), file=sys.stderr)
            raise SmokeFailure(f"builder exited {proc.returncode}")

        source_stats_after = {p: _stat(p) for p in source_stats_before}
        mutated = [p for p in source_stats_before
                   if source_stats_before[p] != source_stats_after[p]]
        report["source_caches_unchanged"] = not mutated
        report["mutated_source_caches"] = mutated
        if mutated:
            raise SmokeFailure(f"source caches changed: {mutated}")

        summary = _verify(out_dir, list(APPROVED))
        report["verification"] = summary
        report["status"] = "ok"
    except SmokeFailure as exc:
        report["status"] = "failed"
        report["failure"] = str(exc)
        with open(os.path.join(out_dir, "smoke_report.json"), "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, ensure_ascii=False, default=str)
        print(f"SMOKE FAILED: {exc}", file=sys.stderr)
        return 5

    with open(os.path.join(out_dir, "smoke_report.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, ensure_ascii=False, default=str)

    v = report["verification"]
    print(f"SMOKE OK: records={v['n_records']} train={v['n_train']} val={v['n_val']} "
          f"rejected={v['n_rejected']}")
    print(f"  by_source={v['by_source']}")
    print(f"  finish={v['lifecycle']['explicit_finish']} "
          f"ask_user_terminal={v['lifecycle']['explicit_ask_user']} "
          f"ask_user_mid={v['lifecycle']['ask_user_midtrajectory']} "
          f"invalid={v['lifecycle']['invalid_records']}")
    print(f"  recovery candidates={v['recovery']['candidates']} "
          f"verified={v['recovery']['verified']} unverified={v['recovery']['unverified']}")
    print(f"  artifacts_checked={v['artifacts_checked']} report={out_dir}/smoke_report.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
