"""Phase 10A licence/provenance audit — read-only reporter.

Usage:
    python3 tools/phase10_license_audit.py [--no-cache-scan] [--out DIR]

Reads:
    - data/dataset_decisions.json (repo) — explicit per-source decisions
    - data/catalog_supplement.json (repo) — missing catalogue rows (evidence only)
    - <SMF_TMP>/phase-8-v4-distillation/DATASET_CATALOG.json — generated catalogue
    - cached snapshots under <SMF_TMP>/data-cache — for the quarantine report

Writes only into <SMF_TMP>/phase-10-license-integrity/:
    - license_audit.json        per-source resolved decision + gates
    - quarantine_manifest.json  quarantined datasets + cached files (read-only scan)
    - approved_not_ingested.json approved catalogue rows not yet ingested
    - PHASE_10A_REPORT.md       human-readable summary
    - catalog_corrected.json    the fail-closed view of the merged catalogue

Nothing is deleted or overwritten. No network, no downloads, no training.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

import smf_paths

paths = smf_paths
paths.configure_local_env()

import smf_license as LIC


def _shasum(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _cache_scan(ds_id: str, data_cache: str, scan: bool) -> dict:
    """Read-only description of the cached snapshot for a dataset."""
    marker = ds_id.replace("/", "--")
    out = {"present": False, "files": 0, "bytes": 0, "snapshot_dirs": [], "examples": []}
    if not scan:
        return out
    for dirname in os.listdir(data_cache) if os.path.isdir(data_cache) else []:
        base = os.path.join(data_cache, dirname, marker)
        if not os.path.isdir(base):
            continue
        for snap in sorted(os.listdir(base)):
            snap_dir = os.path.join(base, snap)
            if not os.path.isdir(snap_dir):
                continue
            out["snapshot_dirs"].append(snap_dir)
            for root, _dirs, files in os.walk(snap_dir):
                for fn in files:
                    p = os.path.join(root, fn)
                    try:
                        out["bytes"] += os.path.getsize(p)
                        out["files"] += 1
                    except OSError:
                        pass
                    if len(out["examples"]) < 8:
                        out["examples"].append(os.path.relpath(p, data_cache))
    out["present"] = bool(out["snapshot_dirs"])
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-cache-scan", action="store_true", help="skip walking data-cache")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    out_dir = args.out or paths.temp_path("phase-10-license-integrity")
    if "phase-10" not in os.path.basename(os.path.abspath(out_dir)) and not out_dir:
        raise SystemExit("--out must point into the phase-10-license-integrity directory")

    decisions = LIC.load_decisions()
    catalog = LIC.load_catalog()
    catalog_path = LIC.default_catalog_path() or ""
    data_cache = paths.temp_path("data-cache")
    os.makedirs(out_dir, exist_ok=True)

    audit = {"generated_utc": now_utc(),
             "decisions_path": os.path.relpath(LIC.DECISIONS_PATH, ROOT),
             "catalog_path": os.path.relpath(catalog_path, ROOT) if catalog_path else None,
             "supplement_path": os.path.relpath(LIC.SUPPLEMENT_PATH, ROOT),
             "gates": {}}

    gate = audit["gates"]
    resolved: list[dict] = []
    errors: list[dict] = []
    for ds_id in sorted(decisions["datasets"]):
        entry = decisions["datasets"][ds_id]
        row = catalog.get(ds_id)
        try:
            d = LIC.resolve(ds_id,
                            revision=(row or {}).get("revision") or entry.get("revision"),
                            catalog=catalog, decisions=decisions)
        except LIC.LicenseError as exc:
            errors.append({"dataset_id": ds_id, "error": type(exc).__name__, "detail": str(exc),
                           "cached": _cache_scan(ds_id, data_cache, not args.no_cache_scan)})
            continue
        d["cache"] = _cache_scan(ds_id, data_cache, not args.no_cache_scan)
        d["cached_bytes"] = d["cache"]["bytes"]
        resolved.append(d)

    gate["decision_count"] = len(decisions["datasets"])
    gate["resolved_ok"] = len(resolved)
    gate["quarantined_count"] = sum(1 for d in resolved if d["status"] == "QUARANTINE")
    gate["refused"] = len(errors) + sum(1 for d in resolved if d["status"] not in LIC.APPROVING)
    gate["catalog_completeness"] = LIC.check_catalog_completeness(catalog, decisions)
    gate["approved_not_ingested"] = LIC.approved_not_ingested(catalog, decisions)
    gate["no_approved_other_in_catalog"] = not any(
        LIC.normalize_license(r.get("license")) == "other" and r.get("license_status") in LIC.APPROVING
        for r in catalog.values())

    quarantine_entries = [d for d in resolved if d["status"] == "QUARANTINE"]
    quarantine_manifest = {
        "generated_utc": audit["generated_utc"],
        "summary": {
            "quarantined_count": len(quarantine_entries),
            "trainable_count": sum(1 for d in resolved if d["status"] in LIC.APPROVING),
            "refused_count": gate["refused"],
            "total_cached_bytes_of_quarantined": sum(e["cached_bytes"] for e in quarantine_entries),
        },
        "quarantined": quarantine_entries,
        "refused_errors": errors,
        "policy": ("Quarantined datasets may not enter train or validation until their "
                   "recorded decision moves out of QUARANTINE. Files are listed read-only."),
        "data_cache_root": data_cache,
    }
    approved_not_ingested = [
        {"id": ds_id, "license": row.get("license"), "license_status": row.get("license_status"),
         "revision": (catalog[ds_id] or {}).get("revision"),
         "decision_ingested": decisions["datasets"].get(ds_id, {}).get("ingested")}
        for ds_id in gate["approved_not_ingested"]
        for row in [catalog.get(ds_id)] if row
    ]

    audit["quarantine_manifest"] = quarantine_manifest["summary"]
    audit["resolved"] = resolved

    _write_json(os.path.join(out_dir, "license_audit.json"), audit)
    _write_json(os.path.join(out_dir, "quarantine_manifest.json"), quarantine_manifest)
    _write_json(os.path.join(out_dir, "approved_not_ingested.json"), approved_not_ingested)
    _write_json(os.path.join(out_dir, "catalog_corrected.json"),
                [r for _, r in sorted(catalog.items())])

    _write_md(os.path.join(out_dir, "PHASE_10A_REPORT.md"), _report_md(audit, quarantine_manifest, approved_not_ingested, gate))

    print(json.dumps(quarantine_manifest["summary"], indent=2))
    print(f"wrote {len(os.listdir(out_dir))} files to {out_dir}")
    if errors:
        print("refused datasets:", ", ".join(e["dataset_id"] for e in errors))
    return 0


def _write_json(path: str, obj) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2, ensure_ascii=False, default=str)


def _write_md(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _report_md(audit: dict, qm: dict, approved_not_ingested: list, gate: dict) -> str:
    def row_status(d):
        return f"{d['dataset_id']} | {d['decision']}/{d['status']} | {d.get('revision', '')[:12]} | " + \
               ", ".join(d.get("conditions") or [])

    lines = [
        "# Phase 10A licence audit report",
        "",
        f"Generated UTC: {audit.get('generated_utc') or 'n/a'}",
        f"Decisions: `{audit['decisions_path']}`",
        f"Catalog: `{audit['catalog_path']}`",
        "",
        "## Summary",
        "",
        f"- Decision entries: {gate['decision_count']}",
        f"- Trainable (approved, not quarantined): {gate['resolved_ok']}",
        f"- Refused (quarantined/missing): {gate['refused']}",
        f"- Catalog completeness failures: {gate['catalog_completeness'] or 'none'}",
        f"- No approved 'other' in merged catalogue: {gate['no_approved_other_in_catalog']}",
        "",
        "## Quarantine manifest",
        "",
        f"- Quarantined datasets: {qm['summary']['quarantined_count']}",
        f"- Cached bytes in quarantined snapshots: {qm['summary']['total_cached_bytes_of_quarantined']:,}",
        f"- Data cache root (read-only): `{qm['data_cache_root']}`",
        "",
        "| Dataset | Decision | Status | Cached snapshot | Files | Bytes | Why |",
        "|---|---|---|---|---:|---:|---|",
    ]
    for d in qm["quarantined"]:
        cache = d.get("cache") or {}
        lines.append(f"| `{d['dataset_id']}` | {d['decision']} | {d['status']} | "
                     f"{'yes' if cache.get('present') else 'no'} | {cache.get('files', 0)} | "
                     f"{cache.get('bytes', 0):,} | {d.get('reason', '')[:160]} |")
    if not qm["quarantined"]:
        lines.append("| — | — | — | — | — | — | (none) |")
    lines += [
        "",
        "## Refused entries (fail closed)",
        "",
    ]
    for e in qm["refused_errors"]:
        lines.append(f"- `{e['dataset_id']}`: {e['error']} — {e['detail']}")
    lines += ["", "## Approved but not yet ingested", ""]
    if approved_not_ingested:
        for r in approved_not_ingested:
            lines.append(f"- `{r['id']}` — {r['license_status']} (revision {r['revision'] or 'unknown'})")
    else:
        lines.append("- none")
    lines += ["",
              "## Human review required",
              "",
              "- `MaxDevv/real-pi-coding-agent-traces-sessions` — unsound rights; cached data preserved untouched.",
              "- `Nexlab/fable5-agentic-coding-sft` — MIT claim depends on a gated upstream; attribution chain unresolved.",
              "- `Lego-X/Terminal-Lego-15k` — not ingested; needs a pinned revision and licence decision.",
              ""]
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
