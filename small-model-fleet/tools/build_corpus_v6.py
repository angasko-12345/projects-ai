"""Build the V6 corpus (Phase 9). CPU-only; writes under D:.

Usage:
    py -3.12 tools/build_corpus_v6.py [--sources openhands,whitecircle,codex,pi_thomas]
                                      [--offline] [--raw-dir DIR] [--out DIR]

The Phase 10A licence gate runs before any file is opened. Quarantined sources
(pi_maxdevv, fable5) are never selected by default; selecting one explicitly
still fails the gate. A build refuses to overwrite an existing V6 manifest and
refuses to write a corpus with no terminal lifecycle record.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

import smf_paths  # noqa: E402
import smf_license as LIC  # noqa: E402

paths = smf_paths
paths.configure_local_env()

import hf_discovery as H  # noqa: E402
import smf_data as D  # noqa: E402
import smf_data_v5 as V5  # noqa: E402
import smf_data_v6 as V6  # noqa: E402

P9 = paths.temp_path("phase-9-v6")
RAW = os.path.join(P9, "raw")
DEFAULT_SOURCES = ["openhands", "whitecircle", "codex", "pi_thomas"]

SOURCE_DEFS = {
    "openhands": {
        "dataset_id": V6.OPENHANDS_DS,
        "kind": "openhands",
        "source": V6.OPENHANDS_DS,
        "expected_source": V6.OPENHANDS_DS,
        "raw_file": "openhands_resolved.jsonl",
        "input_schema": "jsonl{instance_id, repo, resolved:int, exit_status:str, trajectory:json}",
        "accounting_basis": "jsonl_rows",
        "filtering_rules": [
            "resolved != 1 -> filtered (not a successful execution)",
            "exit_status != 'submit' -> filtered (iteration cap, timeout, loop, exception)",
            "trajectory must contain exactly one native finish and it must be final",
            "str_replace_editor edit needs a prior full file read -> edit_without_base_content",
            "think/task_tracker dropped as planning-only calls",
            "args validated against the canonical 14-tool schemas (no extra keys)",
            "finish must not immediately follow a failed shell_run/fs_write",
        ],
    },
    "whitecircle": {
        "dataset_id": V6.WHITECIRCLE_DS,
        "kind": "whitecircle",
        "source": V6.WHITECIRCLE_DS,
        "expected_source": V6.WHITECIRCLE_DS,
        "raw_file": "whitecircle_rows.jsonl",
        "input_schema": "jsonl{task_id, messages:json-string, tools:json-string}",
        "accounting_basis": "jsonl_rows",
        "filtering_rules": [
            "messages must parse as JSON and contain a user turn",
            "source tool set must map to the canonical interface (unmapped_tool)",
            "edit requires prior full file content -> edit_without_base_content",
            "record must end with assistant text (no trailing tool call)",
            "final assistant text must not admit failure (final_failure_admission)",
            "args validated against the canonical 14-tool schemas (no extra keys)",
        ],
    },
    "codex": {
        "dataset_id": V6.CODEX_DS,
        "kind": "codex",
        "source": V6.CODEX_DS,
        "expected_source": V6.CODEX_DS,
        "raw_files": ["trajectories.train.jsonl", "trajectories.eval.jsonl"],
        "input_schema": "jsonl{id, turn_id, cwd, messages:[{role,content,tool_calls}]}",
        "accounting_basis": "jsonl_rows",
        "filtering_rules": [
            "row without a request_user_input call -> filtered (no clarification)",
            "request_user_input must have questions and a following tool answer",
            "question text -> canonical ask_user.question argument",
        ],
    },
    "pi_thomas": {
        "dataset_id": "thomasmustier/pi-computer-use-sessions",
        "kind": "pi",
        "source": "pi_thomas",
        "expected_source": "pi_thomas",
        "cache_subdir": "pi_computer_use_sessions",
        "raw_subdir": "pi_thomas",
        "name_map": "THOMAS_PI_NAME_MAP",
        "source_type": "pi_session_v6",
        "input_schema": "jsonl event stream {type:'message', message:{role,content}}",
        "accounting_basis": "terminal_segments",
        "filtering_rules": [
            "non-message event lines are counted as filtered_events, not sessions",
            "source tool names mapped through THOMAS_PI_NAME_MAP; unknown -> unmapped_tool",
            "source-only argument keys (app/window/ref) dropped and recorded",
            "session must not end on a tool call (ends_with_tool)",
            "session must end with an assistant turn (last_not_assistant)",
            "args validated against the canonical 14-tool schemas (no extra keys)",
        ],
    },
    "pi_maxdevv": {
        "dataset_id": "MaxDevv/real-pi-coding-agent-traces-sessions",
        "kind": "pi",
        "source": "pi_maxdevv",
        "expected_source": "pi_maxdevv",
        "cache_subdir": "real_pi_coding_traces",
        "raw_subdir": "pi_maxdevv",
        "name_map": "MAXDEVV_PI_NAME_MAP",
        "source_type": "pi_session_v6",
        "input_schema": "jsonl event stream {type:'message', message:{role,content}}",
        "accounting_basis": "terminal_segments",
        "filtering_rules": [
            "QUARANTINED source: the licence gate refuses it before any file is opened",
        ],
    },
    "fable5": {
        "dataset_id": "Nexlab/fable5-agentic-coding-sft",
        "kind": "fable5",
        "source": "fable5",
        "expected_source": "fable5",
        "cache_subdir": "fable5_coding_sft",
        "raw_subdir": "fable5",
        "cache_glob": "sft_curated_full.jsonl",
        "source_type": "coding_fable5_v6",
        "input_schema": "jsonl{messages:[{role,content,tool_calls}]}",
        "accounting_basis": "jsonl_rows",
        "filtering_rules": [
            "QUARANTINED source: the licence gate refuses it before any file is opened",
        ],
    },
}


class BuildGateError(RuntimeError):
    """A post-build invariant failed; no artifacts were written."""


def gate_sources(selected: list[str], catalog_path: str | None = None,
                 decisions_path: str | None = None) -> tuple[dict, dict, dict]:
    """Fail-closed Phase 10A gating, before any source file is resolved.

    Every selected source needs a catalogue row, a recorded decision, and a
    pinned revision. Quarantined sources raise. Returns (catalog, decisions,
    per-source decision objects).
    """
    catalog = LIC.load_catalog(base_path=catalog_path or None)
    decisions = LIC.load_decisions(decisions_path or None)
    missing = LIC.check_catalog_completeness(catalog, decisions)
    if missing:
        raise LIC.CatalogMissError(
            "ingested sources missing from the catalogue: " + ", ".join(missing))
    approved = {}
    for name in selected:
        approved[name] = LIC.assert_trainable(
            SOURCE_DEFS[name]["dataset_id"], catalog=catalog, decisions=decisions)
    return catalog, decisions, approved


def _hf_get(url: str, timeout: int = 180) -> dict | None:
    return H.hf_get(url, timeout=timeout)


def _fetch_pages(make_url, rows: list[dict], limit: int | None = None,
                 max_retries: int = 40, sleep_s: float = 2.0) -> dict:
    """Page through datasets-server `/rows` or `/filter` endpoints with retries.

    Returns {"total": num_rows_total or None, "last_page": int}.
    """
    offset = 0
    retries = 0
    total = None
    last_page = 0
    while True:
        d = _hf_get(make_url(offset))
        if d is None:
            retries += 1
            if retries >= max_retries:
                break
            time.sleep(sleep_s)
            continue
        retries = 0
        entries = d.get("rows") or []
        total = d.get("num_rows_total", total)
        if not entries:
            if total and offset < total:
                retries += 1
                if retries >= max_retries:
                    break
                time.sleep(sleep_s)
                continue
            break
        rows.extend(r["row"] for r in entries)
        offset += len(entries)
        retries = 0
        last_page = offset
        if limit and len(rows) >= limit:
            break
        if total and offset >= total:
            break
        if len(entries) < 100 and not (total and offset < total):
            break
    return {"total": total, "last_page": last_page}


def _fetch_pages_parallel(make_url, rows: list[dict], limit: int | None = None,
                          n_workers: int = 8, page_len: int = 100,
                          max_retries: int = 30, sleep_s: float = 2.0) -> dict:
    """Parallel page fetcher for datasets-server `/rows`/`/filter` endpoints."""
    d0 = _hf_get(make_url(0))
    if d0 is None:
        return {"total": None, "n": 0}
    total = d0.get("num_rows_total")
    pages: dict[int, list] = {0: d0.get("rows") or []}
    if not pages[0]:
        return {"total": total, "n": 0}
    if total:
        offsets = [o for o in range(page_len, total + 1, page_len)]
    else:
        offsets = []
        off = page_len
        while True:
            d = _hf_get(make_url(off))
            if not d or not d.get("rows"):
                break
            offsets.append(off)
            off += page_len

    def fetch_page(off: int):
        for _ in range(max_retries):
            d = _hf_get(make_url(off))
            if d is not None and d.get("rows"):
                return d["rows"]
            time.sleep(sleep_s)
        return []

    if offsets:
        with ThreadPoolExecutor(max_workers=n_workers) as ex:
            futs = {off: ex.submit(fetch_page, off) for off in offsets}
            for off in sorted(futs):
                try:
                    pages[off] = futs[off].result()
                except Exception:
                    pages[off] = []
    count = 0
    for off in sorted(pages):
        for e in pages[off]:
            rows.append(e["row"])
            count += 1
        if limit and count >= limit:
            break
        if total and count >= total:
            break
    return {"total": total, "n": count}


def fetch_whitecircle_rows(out_path: str, limit: int | None = None) -> dict:
    """Download whitecircle rows via datasets-server into a jsonl file."""
    ds_id = V6.WHITECIRCLE_DS
    rows: list[dict] = []
    info = _fetch_pages_parallel(lambda off: (
        f"https://datasets-server.huggingface.co/rows?dataset={ds_id}&config=default"
        f"&split=train&offset={off}&length=100"), rows, limit=limit)
    with open(out_path, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    return {"rows": len(rows), "dataset_total": info["total"]}


def fetch_openhands_rows(out_path: str, limit: int | None = None) -> dict:
    """Download OpenHands rows with resolved == 1 via datasets-server."""
    ds_id = V6.OPENHANDS_DS
    rows: list[dict] = []
    info = _fetch_pages_parallel(lambda off: (
        f"https://datasets-server.huggingface.co/filter?dataset={ds_id}&config=default"
        f"&split=train&where=%22resolved%22%3D1&offset={off}&length=100"), rows, limit=limit)
    with open(out_path, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    return {"rows": len(rows), "dataset_total": info["total"]}


def fetch_if_missing(ds_id: str, url_suffix: str, out_path: str) -> str:
    if os.path.exists(out_path) and os.path.getsize(out_path) > 0:
        return out_path
    url = f"https://huggingface.co/datasets/{ds_id}/resolve/main/{url_suffix}"
    d = _hf_get(url, timeout=300)
    if not d:
        raise RuntimeError(f"failed to download {url}")
    with open(out_path, "wb") as fh:
        fh.write(d)
    return out_path


def _write_json(path: str, obj: dict) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, default=str)


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _require_raw(path: str, label: str, offline: bool) -> bool:
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return True
    if offline:
        raise FileNotFoundError(f"{label}: missing raw file {path} (offline mode)")
    return False


def _pi_cache_files(defn: dict) -> list[str]:
    base = paths.temp_path("data-cache")
    pattern = os.path.join(base, defn["cache_subdir"], "datasets--*", "snapshots", "*", "*.jsonl")
    return sorted(glob.glob(pattern))


def _cap_fable5(src: str, out_dir: str, lines: int) -> str:
    if not lines:
        return src
    cap_dir = os.path.join(out_dir, "_capped")
    os.makedirs(cap_dir, exist_ok=True)
    dst = os.path.join(cap_dir, f"fable5_capped_{lines}.jsonl")
    with open(dst, "w", encoding="utf-8") as fh, \
            open(src, encoding="utf-8", errors="replace") as source:
        for i, line in enumerate(source):
            if i >= lines:
                break
            fh.write(line)
    return dst


def resolve_sources(selected: list[str], decisions: dict, catalog: dict,
                    raw_dir: str, out_dir: str, offline: bool,
                    openhands_limit: int, whitecircle_limit: int,
                    fable5_lines: int, maxdevv_files: int,
                    thomas_files: int) -> dict:
    """Resolve raw files and build adapter specs. Licence gate already passed."""
    sources: dict = {}
    for name in selected:
        defn = SOURCE_DEFS[name]
        decision = decisions[name]
        revision = (decision.get("revision")
                    or (catalog.get(defn["dataset_id"]) or {}).get("revision"))
        if not revision:
            raise LIC.ProvenanceError(f"{name}: no pinned revision in catalogue/decision")
        kind = defn["kind"]
        args: dict = {"revision": revision, "source": defn["source"]}
        if kind == "openhands":
            path = os.path.join(raw_dir, defn["raw_file"])
            if not _require_raw(path, name, offline):
                fetch_openhands_rows(path, limit=openhands_limit or None)
            args.update({"paths": [path], "source_type": "openhands_finish_v6"})
            adapter = V6.adapt_openhands_completion
        elif kind == "whitecircle":
            path = os.path.join(raw_dir, defn["raw_file"])
            if not _require_raw(path, name, offline):
                fetch_whitecircle_rows(path, limit=whitecircle_limit or None)
            args.update({"paths": [path], "source_type": "whitecircle_openai_v6"})
            adapter = V6.adapt_whitecircle_openai
        elif kind == "codex":
            paths = []
            for fname in defn["raw_files"]:
                path = os.path.join(raw_dir, fname)
                if not _require_raw(path, name, offline):
                    fetch_if_missing(V6.CODEX_DS, fname, path)
                paths.append(path)
            args.update({"paths": paths, "source_type": "codex_request_user_input_v6",
                         "limit": None})
            adapter = V6.adapt_codex_ask_user
        elif kind == "pi":
            local = sorted(glob.glob(os.path.join(raw_dir, defn["raw_subdir"], "*.jsonl")))
            local = [f for f in local if os.path.basename(f) != "manifest.jsonl"]
            files = local or _pi_cache_files(defn)
            limit = thomas_files if name == "pi_thomas" else maxdevv_files
            if limit:
                files = files[:limit]
            if not files:
                raise FileNotFoundError(
                    f"{name}: no Pi jsonl files under {os.path.join(raw_dir, defn['raw_subdir'])} "
                    f"or the local data-cache (offline={offline})")
            args.update({"paths": files, "name_map": getattr(V5, defn["name_map"]),
                         "source_type": defn["source_type"]})
            adapter = V6.adapt_pi_sessions_v6
        elif kind == "fable5":
            local = sorted(glob.glob(os.path.join(raw_dir, defn["raw_subdir"], "*.jsonl")))
            cache = sorted(glob.glob(os.path.join(
                paths.temp_path("data-cache"), defn["cache_subdir"],
                "datasets--*", "snapshots", "*", defn["cache_glob"])))
            files = local or cache
            if not files:
                raise FileNotFoundError(
                    f"{name}: no fable5 jsonl under {os.path.join(raw_dir, defn['raw_subdir'])} "
                    f"or the local data-cache")
            src = files[0]
            args.update({"paths": [_cap_fable5(src, out_dir, fable5_lines)],
                         "source_type": defn["source_type"]})
            adapter = V5.adapt_fable5
        else:
            raise ValueError(f"unknown source kind: {kind}")
        sources[name] = {
            "dataset_id": defn["dataset_id"],
            "adapter": adapter,
            "args": args,
            "source": defn["source"],
            "expected_source": defn["expected_source"],
            "decision": decision,
            "input_schema": defn.get("input_schema"),
            "filtering_rules": defn.get("filtering_rules") or [],
            "accounting_basis": defn.get("accounting_basis"),
        }
    return sources


def check_build(built: dict, sources: dict) -> list[str]:
    """Post-build invariants. Any error aborts before artifacts are written."""
    errors = []
    train, val, records = built["train"], built["val"], built["records"]
    if not records:
        errors.append("build produced zero records")
    if len(train) + len(val) != len(records):
        errors.append(f"train+val ({len(train)}+{len(val)}) != records ({len(records)})")
    audit = built["lifecycle"]
    terminal = audit.get("explicit_finish", 0) + audit.get("explicit_ask_user", 0)
    if terminal <= 0:
        errors.append("lifecycle gate: no terminal finish/ask_user record "
                      "(refusing to write a corpus without lifecycle targets)")
    by_source = Counter(r["source"] for r in records)
    allowed = {spec["expected_source"] for spec in sources.values()}
    for name, spec in sources.items():
        if by_source.get(spec["expected_source"], 0) == 0:
            errors.append(f"source {name}: zero records after adaptation/filtering")
    unexpected = sorted(set(by_source) - allowed)
    if unexpected:
        errors.append(f"unapproved source(s) in corpus: {', '.join(unexpected)}")
    uids = [(r.get("meta") or {}).get("record_uid") for r in records]
    if not all(uids):
        errors.append("missing record_uid on at least one record")
    if len(set(uids)) != len(uids):
        errors.append("duplicate record_uid in build output")
    raw_keys = [(r["source"], (r.get("meta") or {}).get("raw_id")) for r in records]
    if not all(k[1] for k in raw_keys):
        errors.append("missing raw_id on at least one record")
    if len(set(raw_keys)) != len(raw_keys):
        errors.append("duplicate source/raw_id in build output")
    # Per-source accounting identity (raw = malformed + filtered + rejected + accepted).
    errors.extend(V6.source_accounting_v6(built.get("source_stats") or {}))
    # Split disjointness by group.
    train_groups = {V6.group_key_v6(r) for r in train}
    val_groups = {V6.group_key_v6(r) for r in val}
    if train_groups & val_groups:
        errors.append(f"group leakage across splits: {len(train_groups & val_groups)} groups")
    # Canonical 14-tool interface on every record, with strict argument keys.
    canonical = V6.canonical_tool_names()
    for r in records:
        got = [D.tool_name(t) for t in (r.get("tools") or [])]
        if got != canonical:
            errors.append(f"non-canonical tool list: {r['source']}:"
                          f"{str((r.get('meta') or {}).get('raw_id'))[:60]}")
            break
    for r in records:
        problems = V6.validate_canonical_v6(r)
        if problems:
            errors.append(f"canonical_validation: {r['source']}:"
                          f"{str((r.get('meta') or {}).get('raw_id'))[:60]}: {problems[:2]}")
            break
    return errors


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", default=",".join(DEFAULT_SOURCES),
                    help="comma-separated source names (default: approved sources)")
    ap.add_argument("--offline", action="store_true",
                    help="never use the network; require raw files under --raw-dir")
    ap.add_argument("--raw-dir", default=RAW)
    ap.add_argument("--catalog", default=None, help="generated DATASET_CATALOG.json")
    ap.add_argument("--decisions", default=None, help="dataset_decisions.json override")
    ap.add_argument("--openhands-limit", type=int, default=0)
    ap.add_argument("--whitecircle-limit", type=int, default=0)
    ap.add_argument("--fable5-lines", type=int, default=120000)
    ap.add_argument("--maxdevv-files", type=int, default=0)
    ap.add_argument("--thomas-files", type=int, default=0)
    ap.add_argument("--out", default=P9)
    args = ap.parse_args()

    selected = [s.strip() for s in args.sources.split(",") if s.strip()]
    unknown = [s for s in selected if s not in SOURCE_DEFS]
    if unknown:
        print(f"FATAL: unknown source(s): {', '.join(unknown)}; "
              f"choose from {', '.join(SOURCE_DEFS)}", file=sys.stderr)
        return 1
    if not selected:
        print("FATAL: no sources selected", file=sys.stderr)
        return 1
    selected = list(dict.fromkeys(selected))

    manifest_path = os.path.join(args.out, "v6_manifest.json")
    if os.path.exists(manifest_path):
        print(f"FATAL: refusing to overwrite existing V6 artifact set: {manifest_path}",
              file=sys.stderr)
        return 4

    # Phase 10A gate runs before any file is opened or fetched.
    try:
        catalog, decision_registry, decisions = gate_sources(
            selected, args.catalog, args.decisions)
    except LIC.QuarantineError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        print("Quarantined sources cannot be ingested. Select approved sources "
              "or complete human review in data/dataset_decisions.json.", file=sys.stderr)
        return 2
    except LIC.LicenseError as exc:
        print(f"FATAL: licence gate: {exc}", file=sys.stderr)
        return 3

    os.makedirs(args.out, exist_ok=True)
    raw_dir = os.path.abspath(args.raw_dir)
    t0 = time.time()
    try:
        sources = resolve_sources(
            selected, decisions, catalog, raw_dir, args.out, args.offline,
            args.openhands_limit, args.whitecircle_limit, args.fable5_lines,
            args.maxdevv_files, args.thomas_files)
    except (FileNotFoundError, RuntimeError, LIC.ProvenanceError) as exc:
        print(f"FATAL: source resolution: {exc}", file=sys.stderr)
        return 3

    try:
        built = V6.build_v6(sources, seed=7, val_ratio=0.06,
                            bench_cases_path=f"{ROOT}/bench/specialist/cases.json",
                            decisions=decision_registry, catalog=catalog)
    except LIC.QuarantineError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 2
    except LIC.LicenseError as exc:
        print(f"FATAL: licence gate: {exc}", file=sys.stderr)
        return 3

    train, val, records = built["train"], built["val"], built["records"]
    audit = built["lifecycle"]
    terminal = audit.get("explicit_finish", 0) + audit.get("explicit_ask_user", 0)
    print(f"built: train={len(train)} val={len(val)} records={len(records)} "
          f"rejected={len(built['rejected'])} ({time.time() - t0:.0f}s)")
    print(f"lifecycle: finish={audit.get('explicit_finish', 0)} "
          f"ask_user={audit.get('explicit_ask_user', 0)} "
          f"finish_calls={audit.get('finish_calls_anywhere', 0)} "
          f"ask_user_calls={audit.get('ask_user_calls_anywhere', 0)} "
          f"ask_user_mid={audit.get('ask_user_midtrajectory', 0)} "
          f"recovery_verified={audit.get('recovery_records', 0)}")
    errors = check_build(built, sources)
    if errors:
        for err in errors:
            print(f"FATAL: build gate: {err}", file=sys.stderr)
        return 5

    by_source = Counter(r["source"] for r in records)

    def write_jsonl(path, rows):
        with open(path, "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
        return path

    corpus_file = write_jsonl(os.path.join(args.out, "v6_corpus.jsonl"), records)
    train_file = write_jsonl(os.path.join(args.out, "v6_train.jsonl"), train)
    val_file = write_jsonl(os.path.join(args.out, "v6_val.jsonl"), val)
    rejected_file = os.path.join(args.out, "v6_rejected.json")
    _write_json(rejected_file, {"rejected": built["rejected"]})
    tool_matrix = V6.tool_matrix_v6(built["quality"])
    stats_file = os.path.join(args.out, "v6_stats.json")
    _write_json(stats_file, {
        "behavior_coverage": built["quality"],
        "lifecycle_audit": built["lifecycle"],
        "token_stats": built["token_stats"],
        "tool_matrix": tool_matrix,
        "contamination": built["contamination"],
        "partitions": built["partitions"],
        "build": {
            "sources_selected": selected,
            "by_source": dict(by_source),
            "source_stats": built.get("source_stats") or {},
            "offline": bool(args.offline),
            "raw_dir": raw_dir,
            "record_uids_unique": len({(r.get("meta") or {}).get("record_uid")
                                       for r in records}) == len(records),
        },
    })

    # Partition views (independent files per behavior partition; tag lists overlap).
    part_dir = os.path.join(args.out, "v6_partitions")
    os.makedirs(part_dir, exist_ok=True)
    partition_files = {}
    for name in V6.PARTITIONS:
        rows = [r for r in records if name in (r.get("meta", {}).get("partitions") or [])]
        pfile = write_jsonl(os.path.join(part_dir, f"{name}.jsonl"), rows)
        partition_files[name] = {"file": os.path.relpath(pfile, args.out), "count": len(rows),
                                 "sha256": _sha256_file(pfile)}
        if not rows and name not in ("teacher_generated", "preference_data"):
            print(f"  WARN: partition {name} has 0 rows")

    artifacts = {}

    def _inventory(path: str, rows: int | None = None) -> None:
        rel = os.path.relpath(path, args.out).replace(os.sep, "/")
        entry = {"path": rel, "bytes": os.path.getsize(path),
                 "sha256": _sha256_file(path)}
        if rows is not None:
            entry["rows"] = rows
        artifacts[rel] = entry

    _inventory(corpus_file, len(records))
    _inventory(train_file, len(train))
    _inventory(val_file, len(val))
    _inventory(stats_file)
    _inventory(rejected_file)
    for info in partition_files.values():
        _inventory(os.path.join(args.out, info["file"]), info["count"])

    manifest = V6.manifest_v6(
        train, val, records, built["quality"], built["rejected"], sources,
        built["partitions"], built["lifecycle"], built["contamination"], built["token_stats"],
        _sha256_file(corpus_file), _sha256_file(train_file), _sha256_file(val_file),
        hashlib.sha256(json.dumps([partition_files[p]["sha256"] for p in sorted(partition_files)],
                                  sort_keys=True).encode()).hexdigest(),
        built["plans"], tool_matrix,
        license_decisions=built.get("license_decisions"),
        artifact_inventory=artifacts,
        source_stats=built.get("source_stats"),
        by_source=dict(by_source))
    manifest["partition_files"] = partition_files
    manifest["source_selection"] = selected
    manifest["by_source"] = dict(by_source)
    manifest["build_mode"] = {"offline": bool(args.offline), "raw_dir": raw_dir}
    manifest["lifecycle_gate"] = {
        "required": True,
        "terminal_lifecycle_records": terminal,
        "explicit_finish": audit.get("explicit_finish", 0),
        "explicit_ask_user": audit.get("explicit_ask_user", 0),
        "finish_calls_anywhere": audit.get("finish_calls_anywhere", 0),
        "ask_user_calls_anywhere": audit.get("ask_user_calls_anywhere", 0),
        "ask_user_midtrajectory": audit.get("ask_user_midtrajectory", 0),
    }
    _write_json(manifest_path, manifest)

    verification = V6.verify_manifest_v6(args.out)
    if not verification["ok"]:
        for err in verification["errors"]:
            print(f"FATAL: manifest verification: {err}", file=sys.stderr)
        return 6
    print(f"wrote: {corpus_file} ({os.path.getsize(corpus_file)} B), "
          f"{train_file}, {val_file}, v6_manifest.json, v6_rejected.json, v6_stats.json, "
          f"v6_partitions/")
    print(f"verified: {verification['n_checked']} artifact hashes/sizes/row counts")
    return 0


if __name__ == "__main__":
    sys.exit(main())
