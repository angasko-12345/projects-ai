"""Build the V7 windowed PC-agent corpus.

Offline, CPU-only, fail-closed. The Phase 10A licence gate runs before any
source file is opened. If any licence, cap, floor, dedupe, split, tokenizer, or
contamination gate fails, no manifest is written.

Usage (see V7_BUILD_SPEC.md §7.1):

    python tools/build_corpus_v7.py --offline --sources openhands,whitecircle,pi_thomas,codex,controlled_lifecycle ...

This tool does not author controlled demonstrations, download data, install
packages, use a GPU, or train. It refuses to run without a controlled-demo
directory that passes independent review validation.
"""
from __future__ import annotations

import argparse
import datetime
import glob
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
import smf_data_v5 as V5  # noqa: E402
import smf_data_v6 as V6  # noqa: E402
import smf_data_v7 as V7  # noqa: E402
import smf_license as LIC  # noqa: E402

P11 = paths.temp_path("phase-11-v7")
DEFAULT_OUT = os.path.join(P11, "corpus")
DEFAULT_RAW = os.path.join(paths.temp_path("phase-9-v6"), "raw")
DEFAULT_PI_CACHE = os.path.join(paths.temp_path("data-cache"), "pi_computer_use_sessions")
DEFAULT_CONTROLLED = os.path.join(P11, "controlled")
DEFAULT_TOKENIZER = os.path.join(
    ROOT, "artifacts", "agent-worker__lfm3-1p7b-sft-v1", "final_adapter")
DEFAULT_BENCH = os.path.join(ROOT, "bench")

SOURCE_DEFS = {
    "openhands": {
        "dataset_id": V6.OPENHANDS_DS,
        "revision": "35455389ab51bf5e2306bfd436ef72d0f98bf882",
        "kind": "openhands",
        "source": V6.OPENHANDS_DS,
        "source_type": "openhands_finish_v7",
        "raw_file": "openhands_resolved.jsonl",
        "adapter": V6.adapt_openhands_completion,
    },
    "whitecircle": {
        "dataset_id": V6.WHITECIRCLE_DS,
        "revision": "0212a89e22d2ab767d1ee81e179491db511342bc",
        "kind": "whitecircle",
        "source": V6.WHITECIRCLE_DS,
        "source_type": "whitecircle_openai_v7",
        "raw_file": "whitecircle_rows.jsonl",
        "adapter": V6.adapt_whitecircle_openai,
    },
    "codex": {
        "dataset_id": V6.CODEX_DS,
        "revision": "69019b2c717fe7be8f4fab16b317e4b8bbcf831b",
        "kind": "codex",
        "source": V6.CODEX_DS,
        "source_type": "codex_request_user_input_v7",
        "raw_files": ["trajectories.train.jsonl", "trajectories.eval.jsonl"],
        "adapter": V6.adapt_codex_ask_user,
    },
    "pi_thomas": {
        "dataset_id": "thomasmustier/pi-computer-use-sessions",
        "revision": "8353644936ee6cf1a718aec251c250a5773fd257",
        "kind": "pi",
        "source": "pi_thomas",
        "source_type": "pi_session_v7",
        "cache_subdir": "pi_computer_use_sessions",
        "raw_subdir": "pi_thomas",
        "name_map": "THOMAS_PI_NAME_MAP",
        "adapter": V5.adapt_pi_sessions,
    },
}

CONTROLLED_SOURCE = "controlled_lifecycle"
ALL_SOURCES = list(SOURCE_DEFS) + [CONTROLLED_SOURCE]
CAP_KEYS = set(V7.DEFAULT_CAPS)
FLOOR_KEYS = set(V7.DEFAULT_FLOORS)


class BuildError(RuntimeError):
    pass


def _fatal(message: str, code: int = 1) -> int:
    print(f"FATAL: {message}", file=sys.stderr)
    return code


def _parse_kv(text: str, allowed: set[str], kind: str) -> dict[str, int]:
    out: dict[str, int] = {}
    if not text:
        return out
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise BuildError(f"bad --{kind} entry {part!r}; expected key=value")
        key, value = part.split("=", 1)
        key, value = key.strip(), value.strip()
        if key not in allowed:
            raise BuildError(f"unknown --{kind} key {key!r}")
        try:
            parsed = int(value)
        except ValueError:
            raise BuildError(f"bad --{kind} value {value!r} for {key}")
        if parsed < 0:
            raise BuildError(f"--{kind} {key} must be non-negative")
        out[key] = parsed
    return out


def _merge_caps(text: str) -> dict[str, int]:
    caps = dict(V7.DEFAULT_CAPS)
    overrides = _parse_kv(text, CAP_KEYS, "caps")
    for key, value in overrides.items():
        if value > V7.DEFAULT_CAPS[key]:
            raise BuildError(
                f"--caps {key}={value} exceeds the V7 hard cap {V7.DEFAULT_CAPS[key]}")
        caps[key] = value
    return caps


def _merge_floors(text: str) -> dict[str, int]:
    floors = dict(V7.DEFAULT_FLOORS)
    overrides = _parse_kv(text, FLOOR_KEYS, "floors")
    for key, value in overrides.items():
        if value < V7.DEFAULT_FLOORS[key]:
            raise BuildError(
                f"--floors {key}={value} is below the V7 acceptance floor "
                f"{V7.DEFAULT_FLOORS[key]}; gates cannot be weakened")
        floors[key] = value
    return floors


def _require_file(path: str, label: str) -> str:
    if not os.path.isfile(path) or os.path.getsize(path) <= 0:
        raise BuildError(f"{label}: missing or empty file {path}")
    return path


def gate_sources(selected: list[str], catalog: dict, decisions: dict) -> dict[str, dict]:
    """Phase 10A gate. Runs before any source file is opened."""
    missing = LIC.check_catalog_completeness(catalog, decisions)
    if missing:
        raise LIC.CatalogMissError(
            "ingested sources missing from the catalogue: " + ", ".join(missing))
    approved: dict[str, dict] = {}
    for name in selected:
        if name == CONTROLLED_SOURCE:
            continue
        defn = SOURCE_DEFS[name]
        decision = LIC.assert_trainable(defn["dataset_id"], catalog=catalog, decisions=decisions)
        revision = str(decision.get("revision") or "")
        if not revision:
            raise LIC.ProvenanceError(f"{name}: no pinned revision in catalogue/decision")
        if revision != defn["revision"]:
            raise LIC.ProvenanceError(
                f"{name}: decision revision {revision[:12]} != V7 pinned revision "
                f"{defn['revision'][:12]}")
        approved[name] = decision
    return approved


def _pi_cache_files(pi_cache: str) -> list[str]:
    pattern = os.path.join(pi_cache, "datasets--*", "snapshots", "*", "*.jsonl")
    return sorted(glob.glob(pattern))


def resolve_source_specs(selected: list[str], decisions: dict, raw_dir: str,
                         pi_cache: str) -> tuple[dict[str, dict], dict[str, int]]:
    """Resolve existing local files and build adapter specs. No network."""
    specs: dict[str, dict] = {}
    raw_rows: dict[str, int] = {}
    for name in selected:
        if name == CONTROLLED_SOURCE:
            continue
        defn = SOURCE_DEFS[name]
        decision = decisions[name]
        revision = str(decision.get("revision"))
        args: dict = {"revision": revision, "source": defn["source"],
                      "source_type": defn["source_type"]}
        if defn["kind"] in ("openhands", "whitecircle"):
            path = _require_file(os.path.join(raw_dir, defn["raw_file"]), name)
            args["paths"] = [path]
            raw_rows[name] = V7._count_jsonl_rows(path)
        elif defn["kind"] == "codex":
            paths = []
            for fname in defn["raw_files"]:
                path = os.path.join(raw_dir, fname)
                if os.path.isfile(path) and os.path.getsize(path) > 0:
                    paths.append(path)
            if not paths:
                raise BuildError(f"{name}: no codex trajectory files under {raw_dir}")
            args["paths"] = paths
            args["limit"] = None
            raw_rows[name] = sum(V7._count_jsonl_rows(p) for p in paths)
        elif defn["kind"] == "pi":
            local = sorted(glob.glob(os.path.join(raw_dir, defn["raw_subdir"], "*.jsonl")))
            files = local or _pi_cache_files(pi_cache)
            if not files:
                raise BuildError(
                    f"{name}: no Pi jsonl under {os.path.join(raw_dir, defn['raw_subdir'])} "
                    f"or {pi_cache}")
            args["paths"] = files
            args["name_map"] = getattr(V5, defn["name_map"])
            raw_rows[name] = sum(V7._count_jsonl_rows(p) for p in files)
        else:
            raise BuildError(f"unknown source kind: {defn['kind']}")
        specs[name] = {
            "dataset_id": defn["dataset_id"],
            "revision": revision,
            "adapter": defn["adapter"],
            "args": args,
            "decision": decision,
            "raw_rows": raw_rows.get(name),
        }
    return specs, raw_rows


def load_finish_reviews(path: str | None) -> dict[str, dict]:
    """Load reviewed finish labels keyed by V7 record UID or raw_id.

    A review row is::

        {"record_uid": "v7r_...", "label_source": "derived_extractive",
         "reviewers": ["r1"], "verified_success": true, "mode": "extractive"}

    or the same keyed by ``raw_id``. The builder never invents a label.
    """
    if not path:
        return {}
    if not os.path.isfile(path):
        raise BuildError(f"finish reviews file missing: {path}")
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    rows = doc.get("reviews") if isinstance(doc, dict) else doc
    if not isinstance(rows, list):
        raise BuildError("finish reviews must be a list or {'reviews': [...]}")
    out: dict[str, dict] = {}
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise BuildError(f"finish review {i} is not an object")
        key = str(row.get("record_uid") or row.get("raw_id") or "")
        if not key:
            raise BuildError(f"finish review {i} has no record_uid/raw_id")
        source = str(row.get("label_source") or "")
        if source not in ("manual_review", "derived_extractive"):
            raise BuildError(
                f"finish review {i}: label_source must be manual_review or derived_extractive")
        reviewers = [str(r) for r in (row.get("reviewers") or []) if str(r).strip()]
        if not reviewers:
            raise BuildError(f"finish review {i}: no reviewers")
        mode = str(row.get("mode") or ("extractive" if source == "derived_extractive" else "raw"))
        out[key] = {
            "label_source": source,
            "reviewers": reviewers,
            "verified_success": bool(row.get("verified_success")),
            "mode": mode,
        }
    return out


def make_record_transform(reviews: dict[str, dict]):
    if not reviews:
        return None

    def transform(rec: dict) -> dict:
        meta = rec.setdefault("meta", {})
        keys = [V7.record_uid_v7(rec), str(meta.get("raw_id") or "")]
        for key in keys:
            if key and key in reviews:
                meta["finish_label"] = dict(reviews[key])
                break
        return rec

    return transform


def _write_json(path: str, obj: dict) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")


def _write_jsonl(path: str, rows: list[dict]) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def _artifact_meta(path: str) -> dict:
    meta = {"sha256": V7._sha256_file(path), "bytes": os.path.getsize(path)}
    if path.endswith(".jsonl"):
        meta["rows"] = V7._count_jsonl_rows(path)
    return meta


def write_artifacts(out_dir: str, report: dict, *, build_config: dict,
                    sources_meta: dict, tokenizer_meta: dict,
                    controlled_meta: dict) -> dict:
    """Write the artifact tree, then the manifest. Returns the manifest."""
    os.makedirs(out_dir, exist_ok=True)
    examples = report["examples"]
    train = report["train"]
    val = report["val"]
    rejected = report["rejected"]

    corpus_path = os.path.join(out_dir, "v7_corpus.jsonl")
    train_path = os.path.join(out_dir, "v7_train.jsonl")
    val_path = os.path.join(out_dir, "v7_val.jsonl")
    rejected_path = os.path.join(out_dir, "v7_rejected.json")
    retention_path = os.path.join(out_dir, "v7_retention.json")
    behavior_path = os.path.join(out_dir, "v7_behavior_report.json")
    tokenizer_path = os.path.join(out_dir, "v7_tokenizer_preflight.json")

    _write_jsonl(corpus_path, examples)
    _write_jsonl(train_path, train)
    _write_jsonl(val_path, val)
    _write_json(rejected_path, {
        "schema_version": V7.SCHEMA_VERSION,
        "count": len(rejected),
        "counts_by_reason": dict(Counter(str(r.get("reason")) for r in rejected)),
        "rejected": rejected,
    })

    behavior_report = V7.behavior_report_v7(examples)
    retention = V7.retention_report_v7(examples, train, val, rejected, report.get("funnel"))
    _write_json(retention_path, retention)
    _write_json(behavior_path, behavior_report)
    _write_json(tokenizer_path, {
        "schema_version": V7.SCHEMA_VERSION,
        "generated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "tokenizer": tokenizer_meta,
        "preflight": report["tokenizer_preflight"],
        "behavior_report": behavior_report,
    })

    partition_dir = os.path.join(out_dir, "v7_partitions")
    os.makedirs(partition_dir, exist_ok=True)
    partitions: dict[str, list[dict]] = {}
    for ex in examples:
        key = V7.CAP_KEY_BY_DATASET.get(ex.get("dataset_id"), "other")
        partitions.setdefault(key, []).append(ex)
    partition_files = {}
    for key, rows in sorted(partitions.items()):
        path = os.path.join(partition_dir, f"{key}.jsonl")
        _write_jsonl(path, rows)
        partition_files[f"v7_partitions/{key}.jsonl"] = _artifact_meta(path)

    artifacts = {
        "v7_corpus.jsonl": _artifact_meta(corpus_path),
        "v7_train.jsonl": _artifact_meta(train_path),
        "v7_val.jsonl": _artifact_meta(val_path),
        "v7_rejected.json": _artifact_meta(rejected_path),
        "v7_retention.json": _artifact_meta(retention_path),
        "v7_behavior_report.json": _artifact_meta(behavior_path),
        "v7_tokenizer_preflight.json": _artifact_meta(tokenizer_path),
        **partition_files,
    }

    uids = [e.get("example_uid") for e in examples]
    record_uids = [e.get("record_uid") for e in examples]
    group_uids = [e.get("group_uid") for e in examples]
    uid_proof = {
        "n_examples": len(examples),
        "n_unique_example_uid": len(set(uids)),
        "n_unique_record_uid": len(set(record_uids)),
        "n_unique_group_uid": len(set(group_uids)),
        "missing_example_uid": sum(1 for u in uids if not u),
        "missing_record_uid": sum(1 for u in record_uids if not u),
        "missing_group_uid": sum(1 for u in group_uids if not u),
    }
    train_groups = {e.get("group_uid") for e in train}
    val_groups = {e.get("group_uid") for e in val}
    split_proof = {
        "seed": build_config["seed"],
        "val_ratio": build_config["val_ratio"],
        "train_examples": len(train),
        "val_examples": len(val),
        "train_groups": len(train_groups),
        "val_groups": len(val_groups),
        "overlap": sorted(train_groups & val_groups),
        "disjoint": train_groups.isdisjoint(val_groups),
    }
    integrity = {
        "corpus_sha256": V7._sha256_file(corpus_path),
        "corpus_rows": len(examples),
        "train_rows": len(train),
        "val_rows": len(val),
        "all_fit": bool(report["tokenizer_preflight"].get("all_fit")),
        "all_end_with_eos": bool(report["tokenizer_preflight"].get("all_end_with_eos")),
    }
    adapter_versions = dict(Counter(str(e.get("adapter_version")) for e in examples))
    mapping_verdicts = dict(Counter(str(e.get("mapping_verdict")) for e in examples))

    manifest = V7.manifest_v7(
        build_config=build_config,
        sources=sources_meta,
        behavior_report=behavior_report,
        retention=retention,
        floor_report=report["floor_report"],
        integrity=integrity,
        artifacts=artifacts,
        contamination=report["contamination"],
        controlled=controlled_meta,
        tokenizer=tokenizer_meta,
        uid_proof=uid_proof,
        split_proof=split_proof,
        adapter_versions=adapter_versions,
        mapping_verdicts=mapping_verdicts,
    )
    manifest["controlled_floor_report"] = report["controlled_floor_report"]
    manifest["funnel"] = report.get("funnel") or {}
    _write_json(os.path.join(out_dir, "v7_manifest.json"), manifest)
    return manifest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sources", default=",".join(ALL_SOURCES))
    ap.add_argument("--offline", action="store_true",
                    help="required: V7 has no network fallback")
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--pi-cache", default=DEFAULT_PI_CACHE)
    ap.add_argument("--controlled-dir", default=DEFAULT_CONTROLLED)
    ap.add_argument("--tokenizer", default=DEFAULT_TOKENIZER)
    ap.add_argument("--bench-dir", default=DEFAULT_BENCH)
    ap.add_argument("--catalog", default=None)
    ap.add_argument("--decisions", default=None)
    ap.add_argument("--finish-reviews", default=None)
    ap.add_argument("--caps", default="")
    ap.add_argument("--floors", default="")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--val-ratio", type=float, default=0.06)
    ap.add_argument("--out", default=DEFAULT_OUT)
    args = ap.parse_args()

    if not args.offline:
        return _fatal("V7 builder is offline-only; pass --offline", 1)
    if not (0.0 <= args.val_ratio < 0.5):
        return _fatal("--val-ratio must be in [0, 0.5)", 1)

    selected = [s.strip() for s in args.sources.split(",") if s.strip()]
    unknown = [s for s in selected if s not in ALL_SOURCES]
    if unknown:
        return _fatal(f"unknown source(s): {', '.join(unknown)}; choose from {', '.join(ALL_SOURCES)}", 1)
    if CONTROLLED_SOURCE not in selected:
        return _fatal("V7 requires controlled_lifecycle; it cannot be omitted", 1)
    selected = list(dict.fromkeys(selected))

    manifest_path = os.path.join(args.out, "v7_manifest.json")
    if os.path.isdir(args.out):
        existing = sorted(n for n in os.listdir(args.out) if n.startswith("v7_"))
        if existing:
            return _fatal(
                f"refusing to overwrite existing V7 artifact set in {args.out}: "
                + ", ".join(existing), 4)

    try:
        caps = _merge_caps(args.caps)
        floors = _merge_floors(args.floors)
    except BuildError as exc:
        return _fatal(str(exc), 1)

    # Phase 10A licence gate: catalogue/decisions only, no source file opened.
    try:
        catalog = LIC.load_catalog(base_path=args.catalog or None)
        decisions_registry = LIC.load_decisions(args.decisions or None)
        approved = gate_sources(selected, catalog, decisions_registry)
    except LIC.QuarantineError as exc:
        return _fatal(f"quarantined source: {exc}", 2)
    except LIC.LicenseError as exc:
        return _fatal(f"licence gate: {exc}", 3)

    # Controlled demonstrations are project-owned; validate them before any
    # raw source is opened and before anything is written.
    try:
        controlled = V7.load_controlled_v7(args.controlled_dir, args.bench_dir)
    except V7.V7GateError as exc:
        return _fatal("controlled-demo gate: " + "; ".join(exc.errors), 5)
    except Exception as exc:  # malformed JSONL, missing bench, etc.
        return _fatal(f"controlled-demo gate: {type(exc).__name__}: {exc}", 5)

    try:
        tokenizer_info = V7.tokenizer_info_v7(args.tokenizer)
    except V7.V7GateError as exc:
        return _fatal("; ".join(exc.errors), 6)
    except Exception as exc:
        return _fatal(f"tokenizer load failed: {type(exc).__name__}: {exc}", 6)
    tokenizer = tokenizer_info.pop("tokenizer")

    try:
        specs, raw_rows = resolve_source_specs(selected, approved, args.raw_dir, args.pi_cache)
        reviews = load_finish_reviews(args.finish_reviews)
        transform = make_record_transform(reviews)
        report = V7.assemble_v7(
            specs, tokenizer,
            controlled=controlled,
            caps=caps,
            floors=floors,
            seed=args.seed,
            val_ratio=args.val_ratio,
            bench_dir=args.bench_dir,
            decisions=decisions_registry,
            catalog=catalog,
            allow_fixtures=False,
            record_transform=transform,
        )
        report["tokenizer_preflight"] = V7.tokenizer_preflight_v7(report["examples"], tokenizer)
    except V7.V7GateError as exc:
        print("FATAL: V7 acceptance gate failed; no manifest written", file=sys.stderr)
        for err in exc.errors:
            print(f"  - {err}", file=sys.stderr)
        if exc.report:
            print("  floor report: " + json.dumps(exc.report.get("floor_report") or {},
                                                  sort_keys=True), file=sys.stderr)
            print("  controlled floor report: " + json.dumps(
                exc.report.get("controlled_floor_report") or {}, sort_keys=True), file=sys.stderr)
        return 5
    except (LIC.LicenseError, BuildError, FileNotFoundError) as exc:
        return _fatal(str(exc), 3)
    except Exception as exc:
        return _fatal(f"build failed: {type(exc).__name__}: {exc}", 5)

    if not report["tokenizer_preflight"].get("all_fit"):
        return _fatal("tokenizer preflight found an example outside 2048/512/2560", 5)

    tokenizer_meta = {k: v for k, v in tokenizer_info.items() if k != "tokenizer"}
    controlled_meta = {
        "records": len(controlled.get("records") or []),
        "rejected": len(controlled.get("rejected") or []),
        "files": [os.path.basename(p) for p in controlled.get("files") or []],
        "reviewers": controlled.get("reviewers") or [],
        "behaviors": controlled.get("behaviors") or [],
        "revision": V7.CONTROLLED_REVISION,
        "license": V7.CONTROLLED_LICENSE,
    }
    sources_meta = {}
    for name, spec in specs.items():
        decision = spec["decision"]
        sources_meta[name] = {
            "dataset_id": spec["dataset_id"],
            "revision": spec["revision"],
            "license": decision.get("declared_license"),
            "decision": decision.get("status") or decision.get("decision"),
            "conditions": decision.get("conditions") or [],
            "raw_rows": raw_rows.get(name),
            "funnel": report["funnel"].get(name),
            "caps": {k: v for k, v in caps.items()
                     if k.startswith(V7.CAP_KEY_BY_DATASET.get(spec["dataset_id"], ""))},
        }
    sources_meta[CONTROLLED_SOURCE] = {
        "dataset_id": V7.CONTROLLED_DATASET_ID,
        "revision": V7.CONTROLLED_REVISION,
        "license": V7.CONTROLLED_LICENSE,
        "decision": "APPROVED",
        "conditions": ["project-owned", "human-authored", "two-reviewer-signoff"],
        "raw_rows": len(controlled.get("records") or []) + len(controlled.get("rejected") or []),
        "funnel": report["funnel"].get("controlled_lifecycle"),
        "reviewers": controlled.get("reviewers") or [],
        "caps": {k: v for k, v in caps.items() if k.startswith("controlled")},
    }

    build_config = {
        "sources": selected,
        "caps": caps,
        "floors": floors,
        "seed": args.seed,
        "val_ratio": args.val_ratio,
        "context_policy": V7.CONTEXT_POLICY,
        "max_prompt_tokens": V7.MAX_PROMPT_TOKENS,
        "max_completion_tokens": V7.MAX_COMPLETION_TOKENS,
        "max_total_tokens": V7.MAX_TOTAL_TOKENS,
        "tokenizer_path": args.tokenizer,
        "tokenizer_sha256": tokenizer_meta.get("sha256"),
        "code_version": V7.ADAPTER_VERSION,
        "offline": True,
        "bench_dir": os.path.abspath(args.bench_dir),
        "controlled_dir": os.path.abspath(args.controlled_dir),
        "finish_reviews": os.path.abspath(args.finish_reviews) if args.finish_reviews else None,
    }

    try:
        write_artifacts(
            args.out, report,
            build_config=build_config,
            sources_meta=sources_meta,
            tokenizer_meta=tokenizer_meta,
            controlled_meta=controlled_meta,
        )
    except Exception as exc:
        return _fatal(f"artifact write failed: {type(exc).__name__}: {exc}", 5)

    result = V7.verify_v7(args.out)
    if not result.get("ok"):
        try:
            os.remove(manifest_path)
        except OSError:
            pass
        print("FATAL: post-write verification failed; manifest removed", file=sys.stderr)
        for err in result.get("errors") or []:
            print(f"  - {err}", file=sys.stderr)
        return 5

    print(f"OK: wrote {len(report['examples'])} examples to {args.out}")
    print(f"    train={len(report['train'])} val={len(report['val'])} "
          f"rejected={len(report['rejected'])}")
    print("    floors: " + json.dumps(report["floor_report"].get("floor_counts") or {},
                                      sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
