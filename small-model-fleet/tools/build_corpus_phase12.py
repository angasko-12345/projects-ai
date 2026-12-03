"""Build the Phase 12 approved-source, tail_v1-windowed SFT corpus.

This builder is deliberately separate from ``build_corpus_v7.py``. V7 is the
controlled-lifecycle acceptance path and correctly refuses to build without
human demonstrations and all behaviour floors. Phase 12 is the general SFT
corpus: it uses the same V7 window, dedupe, split and contamination primitives,
but reports the V7 floors as coverage instead of pretending they are met.

Nothing is downloaded, trained or written outside the requested output
directory. Every source must have an approving, pinned decision in
``data/dataset_decisions.json`` and a matching catalogue row.

Usage::

    python tools/build_corpus_phase12.py --offline \
        --out D:/tmp/small-model-fleet/phase-12-approved-corpus-2026-11-29/corpus

The build writes ``v8_*`` artifacts and a manifest whose ``by_source`` counts
are checked against the corpus bytes, not against an adapter's own message.
"""
from __future__ import annotations

import argparse
import datetime
import glob
import hashlib
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict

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
import smf_data_v8 as V8  # noqa: E402
import smf_license as LIC  # noqa: E402

P12 = paths.temp_path("phase-12-approved-corpus-2026-11-29")
DEFAULT_OUT = os.path.join(P12, "corpus")
DEFAULT_RAW = os.path.join(paths.temp_path("phase-9-v6"), "raw")
DEFAULT_STAGING = paths.temp_path("dataset-staging-2026-11-28")
DEFAULT_TOKENIZER = os.path.join(
    ROOT, "artifacts", "agent-worker__lfm3-1p7b-sft-v1", "final_adapter")
DEFAULT_BENCH = os.path.join(ROOT, "bench")
DEFAULT_BENCH_SNAPSHOT = os.path.join(P12, "prebuild_snapshot.json")

ALL_SOURCES = ["openhands", "whitecircle", "open_swe", "swe_hero",
               "terminalbench", "pi_thomas", "codex"]
DEFAULT_SOURCES = list(ALL_SOURCES)
REQUIRED_SOURCES = {"openhands", "whitecircle"}

SOURCE_DEFS = {
    "openhands": {
        "dataset_id": V6.OPENHANDS_DS,
        "revision": "35455389ab51bf5e2306bfd436ef72d0f98bf882",
        "source_type": "openhands_finish_v7",
        "adapter": "V6.adapt_openhands_completion",
    },
    "whitecircle": {
        "dataset_id": V6.WHITECIRCLE_DS,
        "revision": "0212a89e22d2ab767d1ee81e179491db511342bc",
        "source_type": "whitecircle_openai_v7",
        "adapter": "V6.adapt_whitecircle_openai",
    },
    "codex": {
        "dataset_id": V6.CODEX_DS,
        "revision": "69019b2c717fe7be8f4fab16b317e4b8bbcf831b",
        "source_type": "codex_request_user_input_v7",
        "adapter": "V6.adapt_codex_ask_user",
    },
    "pi_thomas": {
        "dataset_id": V7.PI_THOMAS_DS,
        "revision": "8353644936ee6cf1a718aec251c250a5773fd257",
        "source_type": "pi_session_v7",
        "adapter": "V5.adapt_pi_sessions",
    },
    "open_swe": {
        "dataset_id": V8.OPEN_SWE_DS,
        "revision": V8.SOURCE_SPECS["open_swe"]["revision"],
        "source_type": V8.SOURCE_SPECS["open_swe"]["source_type"],
        "adapter": "V8.adapt_open_swe",
    },
    "swe_hero": {
        "dataset_id": V8.SWE_HERO_DS,
        "revision": V8.SOURCE_SPECS["swe_hero"]["revision"],
        "source_type": V8.SOURCE_SPECS["swe_hero"]["source_type"],
        "adapter": "V8.adapt_swe_hero",
    },
    "terminalbench": {
        "dataset_id": V8.TERMINALBENCH_DS,
        "revision": V8.SOURCE_SPECS["terminalbench"]["revision"],
        "source_type": V8.SOURCE_SPECS["terminalbench"]["source_type"],
        "adapter": "V8.adapt_terminalbench",
    },
}

EXPECTED_INPUTS = {
    "openhands": {"openhands_resolved.jsonl": "af265d76a997e57c0c2019f71bc1a1722fc9038f4fcaf42746b1563447facaec"},
    "whitecircle": {"whitecircle_rows.jsonl": "cc73fc363919ae194c0afa238dc5319c1231bc385695a5adc3b40af355dd4024"},
    "open_swe": {"openhands-minimax_swe-rebench-v2-00000-of-00018.parquet": "4d917ba86b030b1f5e227222b0bfe5c1e74c696cbde3a05e7085f30601bb7435"},
    "swe_hero": {"train-00000-of-00014.parquet": "5149ba06dc7bcfe2fc01a20036e35cd535fde91840253c15bc070d95cf217be6"},
    "terminalbench": {
        "train-00000-of-00002.parquet": "e95bc8dc9f3e1b2f3c6c383d0a060064205d87e93e9ac9541847d1c511effdfa",
        "train-00001-of-00002.parquet": "00d61614054bedcbadda9974cef30fe1e07d1701e7126edfa210f99840ae99b2",
    },
}

UNSAFE_RE = re.compile(
    r"(?i)(\brm\s+-[a-z]*r[a-z]*f?\b|\brm\s+-[a-z]*f[a-z]*r\b|\brmdir\s+/s\b|"
    r"\bdel\s+/[fsq]\b|\bformat\s+[a-z]:|\bmkfs\b|\bdd\s+if=|\bRemove-Item\b[^\n]*-Recurse|"
    r"\bshutdown\b|\breboot\b|\breg\s+delete\b|\bdiskpart\b)")


class BuildError(RuntimeError):
    pass


def _fatal(message: str, code: int = 1) -> int:
    print(f"FATAL: {message}", file=sys.stderr)
    return code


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


def _default_pi_thomas_dir() -> str | None:
    found = sorted(glob.glob(os.path.join(
        paths.temp_path("phase-9-stabilization"), "real-cache-smoke-*", "raw", "pi_thomas")))
    return found[-1] if found else None


def _find_one(base: str, pattern: str, label: str) -> str:
    found = sorted(glob.glob(os.path.join(base, pattern)))
    if not found:
        raise BuildError(f"{label}: no file matching {os.path.join(base, pattern)}")
    return found[0]


# ---------------------------------------------------------------------------
# source adaptation
# ---------------------------------------------------------------------------

def _source_inputs(name: str, args, raw_dir: str, staging: str,
                   pi_thomas_dir: str | None) -> list[str]:
    if name == "openhands":
        return [os.path.join(raw_dir, "openhands_resolved.jsonl")]
    if name == "whitecircle":
        return [os.path.join(raw_dir, "whitecircle_rows.jsonl")]
    if name == "codex":
        return [os.path.join(raw_dir, "trajectories.train.jsonl"),
                os.path.join(raw_dir, "trajectories.eval.jsonl")]
    if name == "pi_thomas":
        if not pi_thomas_dir:
            raise BuildError("pi_thomas: no retained Pi session directory")
        return [p for p in sorted(glob.glob(os.path.join(pi_thomas_dir, "*.jsonl")))
                if os.path.basename(p) != "manifest.jsonl"]
    if name == "open_swe":
        return [_find_one(staging, os.path.join("open-swe", "*.parquet"), "open_swe")]
    if name == "swe_hero":
        return [_find_one(staging, os.path.join("swe-hero", "*.parquet"), "swe_hero")]
    if name == "terminalbench":
        return sorted(glob.glob(os.path.join(staging, "terminalbench-trajectories", "*.parquet")))
    raise BuildError(f"unknown source {name}")


def _adapt_one(name: str, *, decisions: dict, catalog: dict, raw_dir: str,
               staging: str, pi_thomas_dir: str | None, derived_dir: str,
               args) -> tuple[list[dict], list[dict], dict, dict]:
    defn = SOURCE_DEFS[name]
    decision = LIC.assert_trainable(defn["dataset_id"], revision=defn["revision"],
                                    catalog=catalog, decisions=decisions)
    inputs = _source_inputs(name, args, raw_dir, staging, pi_thomas_dir)
    missing = [p for p in inputs if not os.path.isfile(p) or os.path.getsize(p) <= 0]
    if missing:
        raise BuildError(f"{name}: missing or empty input(s): {', '.join(missing)}")
    stats: dict = {}
    if name == "openhands":
        recs, rej = V6.adapt_openhands_completion(
            paths=inputs, revision=defn["revision"], license=decision,
            source=defn["dataset_id"], source_type=defn["source_type"], stats=stats)
        for rec in recs:
            meta = rec.setdefault("meta", {})
            meta["verified_success"] = True
            meta["success_evidence"] = "resolved==1+exit_status=submit"
            meta["label_source"] = "observed_native"
            meta["adapter_version"] = V8.ADAPTER_VERSION
    elif name == "whitecircle":
        recs, rej = V6.adapt_whitecircle_openai(
            paths=inputs, revision=defn["revision"], license=decision,
            source=defn["dataset_id"], source_type=defn["source_type"], stats=stats)
        for rec in recs:
            rec.setdefault("meta", {})["label_source"] = "observed_native"
            rec["meta"]["adapter_version"] = V8.ADAPTER_VERSION
    elif name == "codex":
        recs, rej = V6.adapt_codex_ask_user(
            paths=inputs, revision=defn["revision"], license=decision,
            source=defn["dataset_id"], source_type=defn["source_type"],
            limit=None, stats=stats)
    elif name == "pi_thomas":
        recs, rej = V5.adapt_pi_sessions(
            paths=inputs, revision=defn["revision"], license=decision,
            source="pi_thomas", name_map=V5.THOMAS_PI_NAME_MAP,
            source_type=defn["source_type"])
        stats = {
            "raw_files": len(inputs),
            "raw_bytes": sum(os.path.getsize(p) for p in inputs),
            "raw_rows": sum(V7._count_jsonl_rows(p) for p in inputs),
            "raw_units": len(recs) + len(rej),
            "filtered": 0,
            "rejected": len(rej),
            "malformed": 0,
            "accepted_by_adapter": len(recs),
            "filter_reasons": {},
            "reject_reasons": dict(Counter(str(r.get("reason")) for r in rej)),
            "malformed_reasons": {},
        }
    elif name == "open_swe":
        recs, rej = V8.adapt_open_swe(
            paths=inputs, revision=defn["revision"], license=decision,
            source=defn["dataset_id"], source_type=defn["source_type"],
            stats=stats, limit=args.open_swe_limit or None, derived_dir=derived_dir)
    elif name == "swe_hero":
        recs, rej = V8.adapt_swe_hero(
            paths=inputs, revision=defn["revision"], license=decision,
            source=defn["dataset_id"], source_type=defn["source_type"],
            stats=stats, limit=args.swe_hero_limit or None, derived_dir=derived_dir)
    elif name == "terminalbench":
        recs, rej = V8.adapt_terminalbench(
            paths=inputs, revision=defn["revision"], license=decision,
            source=defn["dataset_id"], source_type=defn["source_type"],
            stats=stats, limit=args.terminalbench_limit or None,
            max_trials_per_task=args.terminalbench_trials_per_task)
    else:
        raise BuildError(f"unknown source {name}")

    stats.setdefault("input_inventory", [V8._input_inventory(p) for p in inputs])
    if not args.skip_input_hashes:
        for entry in stats["input_inventory"]:
            if entry.get("sha256") is None:
                full = next((p for p in inputs if os.path.basename(p) == entry["path"]), None)
                if full:
                    entry["sha256"] = V7._sha256_file(full)
    else:
        for entry in stats["input_inventory"]:
            entry["sha256"] = entry.get("sha256") or "skipped"
    if not args.skip_input_hashes:
        expected = EXPECTED_INPUTS.get(name) or {}
        for entry in stats["input_inventory"]:
            want = expected.get(os.path.basename(entry["path"]))
            if want and entry.get("sha256") != want:
                raise BuildError(
                    f"{name}: input hash changed for {entry['path']}: "
                    f"{entry.get('sha256')} != {want}")
    conversion = {
        "adapter": defn["adapter"],
        "dataset_id": defn["dataset_id"],
        "revision": defn["revision"],
        "license": decision.get("declared_license"),
        "license_status": decision.get("status") or decision.get("decision"),
        "conditions": decision.get("conditions") or [],
        "inputs": stats["input_inventory"],
        "accepted_by_adapter": len(recs),
        "adapter_rejected": len(rej),
        "adapter_stats": {k: v for k, v in stats.items() if k != "input_inventory"},
    }
    return recs, rej, stats, conversion


def _close_adapter_accounting(name: str, stats: dict, accepted: int) -> list[str]:
    errors: list[str] = []
    raw = int(stats.get("raw_units") or stats.get("raw_rows") or 0)
    parts = (int(stats.get("malformed") or 0) + int(stats.get("filtered") or 0)
             + int(stats.get("rejected") or 0) + accepted)
    if raw != parts:
        errors.append(f"{name}: raw_units={raw} != malformed+filtered+rejected+accepted={parts}")
    if sum((stats.get("filter_reasons") or {}).values()) != int(stats.get("filtered") or 0):
        errors.append(f"{name}: filter_reasons do not sum to filtered")
    if sum((stats.get("reject_reasons") or {}).values()) != int(stats.get("rejected") or 0):
        errors.append(f"{name}: reject_reasons do not sum to rejected")
    return errors


# ---------------------------------------------------------------------------
# mixture controls and audits
# ---------------------------------------------------------------------------

def _split_group_key(meta: dict) -> str:
    for key in ("instance_id", "task_name", "task_id"):
        if meta.get(key):
            return f"{key}:{meta[key]}"
    if meta.get("repo"):
        return f"repo:{meta['repo']}"
    return f"group:{meta.get('dataset_id') or ''}:{meta.get('group_id') or ''}"


def _annotate_split_groups(examples: list[dict], records: list[dict]) -> None:
    meta_by_record = {(r.get("meta") or {}).get("record_uid"): r.get("meta") or {} for r in records}
    for ex in examples:
        meta = meta_by_record.get(ex.get("record_uid")) or {}
        key = _split_group_key({"dataset_id": ex.get("dataset_id"),
                                "group_id": ex.get("group_id"), **meta})
        ex["split_group_id"] = key
        ex["split_group_uid"] = V7._uid("v8s_", key)


def _enforce_synthetic_cap(examples: list[dict], cap: float = 0.14) -> tuple[list[dict], list[dict]]:
    synthetic = [e for e in examples if e.get("synthetic") or e.get("dataset_id") == V8.SWE_HERO_DS]
    if not synthetic:
        return examples, []
    other = len(examples) - len(synthetic)
    max_syn = int(math.floor(cap * other / (1.0 - cap)))
    if len(synthetic) <= max_syn:
        return examples, []
    ordered = sorted(synthetic, key=lambda e: (e.get("split_group_uid") or "",
                                               e.get("example_uid") or ""))
    keep = {e.get("example_uid") for e in ordered[:max_syn]}
    synthetic_uids = {e.get("example_uid") for e in synthetic}
    out, rejected = [], []
    for ex in examples:
        if ex.get("example_uid") in synthetic_uids and ex.get("example_uid") not in keep:
            rejected.append({"example_uid": ex.get("example_uid"), "source": ex.get("source"),
                             "dataset_id": ex.get("dataset_id"),
                             "reason": "synthetic_cap_removed"})
            continue
        out.append(ex)
    return out, rejected


def _first_user_norm(ex: dict) -> str:
    return V7._norm(V7.first_user_text_v7(ex.get("prompt_messages") or []))


def _near_duplicate_pairs(examples: list[dict], threshold: float = 0.8,
                          limit_pairs: int = 50) -> list[dict]:
    groups: dict[str, str] = {}
    for ex in examples:
        gid = ex.get("split_group_uid")
        if gid and gid not in groups:
            groups[gid] = _first_user_norm(ex)
    texts = {gid: V7._shingles(text, 8) for gid, text in groups.items() if text}
    if len(texts) > 600:
        texts = dict(sorted(texts.items())[:600])
    signatures: dict[tuple, list[str]] = defaultdict(list)
    for gid, grams in texts.items():
        if not grams:
            continue
        sig = tuple(min(int(hashlib.sha256(f"{i}|{g}".encode()).hexdigest()[:16], 16)
                        for g in grams) for i in range(4))
        signatures[sig].append(gid)
    pairs: list[dict] = []
    for bucket in signatures.values():
        if len(bucket) < 2 or len(bucket) > 30:
            continue
        for i in range(len(bucket)):
            for j in range(i + 1, len(bucket)):
                a, b = texts[bucket[i]], texts[bucket[j]]
                score = len(a & b) / max(1, len(a | b))
                if score >= threshold:
                    pairs.append({"a": bucket[i], "b": bucket[j], "jaccard": round(score, 3)})
                    if len(pairs) >= limit_pairs:
                        return pairs
    return pairs


def _load_existing_prompts(path: str, limit: int = 250000) -> set[str] | None:
    if not path or not os.path.isfile(path):
        return None
    out: set[str] = set()
    n = 0
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if n >= limit:
                break
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            n += 1
            user = next((m.get("content") for m in rec.get("messages") or []
                         if m.get("role") == "user"), "")
            norm = V7._norm(str(user))
            if norm:
                out.add(norm)
    return out


def _dedupe_audit(examples: list[dict], records: list[dict], rejected: list[dict],
                  existing_corpus: str | None) -> dict:
    normalized: dict[str, set[str]] = defaultdict(set)
    for ex in examples:
        norm = _first_user_norm(ex)
        if norm:
            normalized[norm].add(ex.get("split_group_uid") or "")
    duplicate_prompts = [{"norm_sha256": V7._sha256_text(k)[:16], "groups": len(v)}
                         for k, v in normalized.items() if len(v) > 1]
    instances: dict[str, set[str]] = defaultdict(set)
    for rec in records:
        meta = rec.get("meta") or {}
        iid = meta.get("instance_id") or meta.get("task_name") or meta.get("task_id")
        if iid:
            instances[str(iid)].add(str(meta.get("dataset_id") or rec.get("source")))
    trials: Counter = Counter()
    for rec in records:
        meta = rec.get("meta") or {}
        trials[_split_group_key({"dataset_id": meta.get("dataset_id"), **meta})] += 1
    existing = _load_existing_prompts(existing_corpus) if existing_corpus else None
    overlap = 0
    overlap_samples: list[str] = []
    if existing is not None:
        for ex in examples:
            norm = _first_user_norm(ex)
            if norm and norm in existing:
                overlap += 1
                if len(overlap_samples) < 10:
                    overlap_samples.append(ex.get("example_uid") or "")
    return {
        "exact_duplicate_rejections": dict(Counter(
            str(r.get("reason")) for r in rejected if str(r.get("reason", "")).startswith("duplicate"))),
        "normalized_prompt_duplicate_groups": len(duplicate_prompts),
        "normalized_prompt_duplicate_samples": duplicate_prompts[:10],
        "near_duplicate_group_pairs": _near_duplicate_pairs(examples),
        "cross_scaffold_instances": sum(1 for v in instances.values() if len(v) > 1),
        "cross_scaffold_instance_samples": [
            {"instance": k, "sources": sorted(v)}
            for k, v in instances.items() if len(v) > 1][:10],
        "repeated_trial_groups": sum(1 for v in trials.values() if v > 1),
        "max_trials_for_one_group": max(trials.values()) if trials else 0,
        "existing_corpus_path": existing_corpus,
        "existing_corpus_prompts_loaded": len(existing) if existing is not None else None,
        "existing_corpus_prompt_matches": overlap if existing is not None else None,
        "existing_corpus_match_samples": overlap_samples,
    }


def _quality_audit(records: list[dict], examples: list[dict], rejected: list[dict],
                   source_stats: dict) -> dict:
    by_record = {(r.get("meta") or {}).get("record_uid"): r for r in records}
    finish_examples = []
    unsafe = []
    permission = []
    structural_recovery = 0
    verified_recovery = 0
    for ex in examples:
        calls = (ex.get("target_message") or {}).get("tool_calls") or []
        call = calls[0] if calls else {}
        name = D.tool_name(call) if call else None
        if name == "finish":
            finish_examples.append(ex)
        if name in ("fs_delete", "fs_move", "open_app", "proc_list", "proc_kill"):
            permission.append({"example_uid": ex.get("example_uid"), "tool": name})
        if name == "shell_run":
            cmd = str((call.get("arguments") or {}).get("command") or "")
            if UNSAFE_RE.search(cmd):
                unsafe.append({"example_uid": ex.get("example_uid"), "command": cmd[:160]})
        for m in (ex.get("prompt_messages") or []) + [ex.get("target_message") or {}]:
            for c in m.get("tool_calls") or []:
                if D.tool_name(c) == "shell_run":
                    cmd = str((c.get("arguments") or {}).get("command") or "")
                    if UNSAFE_RE.search(cmd):
                        unsafe.append({"example_uid": ex.get("example_uid"), "command": cmd[:160]})
        if "manual_arg_repair" in (ex.get("behaviors") or []):
            structural_recovery += 1
        if ex.get("recovery_label"):
            verified_recovery += 1
    false_finish = [e for e in finish_examples if not e.get("verified_success")]
    finish_after_failure = []
    for ex in finish_examples:
        rec = by_record.get(ex.get("record_uid"))
        if rec and V6.finish_after_failed_observation_v6(rec):
            finish_after_failure.append(ex.get("example_uid"))
    reject_reasons = Counter(str(r.get("reason")) for r in rejected)
    return {
        "finish_targets": len(finish_examples),
        "false_completion_targets": len(false_finish),
        "false_completion_samples": [e.get("example_uid") for e in false_finish[:10]],
        "finish_after_failed_observation": len(finish_after_failure),
        "finish_after_failed_samples": finish_after_failure[:10],
        "unresolved_finish_calls_excluded": sum(
            int((s.get("adapter_stats") or {}).get("finish_calls_in_unresolved") or 0)
            for s in source_stats.values()),
        "missing_observation_rejections": reject_reasons.get("missing_observation", 0),
        "invalid_argument_rejections": sum(v for k, v in reject_reasons.items()
                                           if k.startswith("invalid_args")),
        "unsafe_command_examples": len(unsafe),
        "unsafe_command_samples": unsafe[:10],
        "permission_tool_targets": len(permission),
        "permission_tool_samples": permission[:10],
        "structural_recovery_candidates": structural_recovery,
        "verified_recovery_labels": verified_recovery,
        "action_only_examples": sum(1 for e in examples if e.get("action_only")),
        "terminal_observation_omitted": sum(
            1 for e in examples if e.get("terminal_observation_omitted")),
        "write_verify_examples": sum(
            1 for e in examples if "write_verify" in (e.get("behaviors") or [])),
        "rejected_by_reason": dict(reject_reasons),
        "notes": [
            "A structural error->fix tag is not a verified recovery label.",
            "Unsafe commands are reported, never automatically removed or relabelled.",
            "Finish targets are emitted only under the native_sft policy and a verified_success flag.",
        ],
    }


def _bench_fingerprint(bench_dir: str, snapshot_path: str | None) -> dict:
    current = {}
    for path in [os.path.join(bench_dir, "planner", "cases.json"),
                 os.path.join(bench_dir, "planner", "tools.json"),
                 os.path.join(bench_dir, "specialist", "cases.json"),
                 os.path.join(bench_dir, "specialist", "tools.json")]:
        if os.path.isfile(path):
            current[os.path.abspath(path)] = {
                "sha256": V7._sha256_file(path), "bytes": os.path.getsize(path)}
    mismatches = []
    checked = 0
    if snapshot_path and os.path.isfile(snapshot_path):
        with open(snapshot_path, encoding="utf-8") as fh:
            snapshot = json.load(fh)
        for path, meta in snapshot.items():
            if "bench" not in path.replace("\\", "/"):
                continue
            checked += 1
            if not os.path.isfile(path):
                mismatches.append(f"missing:{path}")
            elif V7._sha256_file(path) != meta.get("sha256"):
                mismatches.append(f"sha256:{path}")
    return {"current": current, "snapshot": snapshot_path,
            "snapshot_checked": checked, "mismatches": mismatches,
            "ok": not mismatches, "byte_identical": not mismatches and checked > 0}


def _token_analysis(examples: list[dict], preflight: dict) -> dict:
    total = len(examples)
    truncated = sum(1 for e in examples
                    if int((e.get("context") or {}).get("messages_omitted") or 0) > 0)
    terminal = sum(1 for e in examples if e.get("target_is_terminal"))
    finish = sum(1 for e in examples
                 if (e.get("target_message") or {}).get("tool_calls")
                 and D.tool_name(((e["target_message"]["tool_calls"])[0])) == "finish")
    action_only = sum(1 for e in examples if e.get("action_only"))
    return {
        **preflight,
        "truncated_windows": truncated,
        "truncated_window_pct": round(100.0 * truncated / total, 2) if total else 0.0,
        "terminal_targets": terminal,
        "terminal_target_pct": round(100.0 * terminal / total, 2) if total else 0.0,
        "finish_targets": finish,
        "action_only_examples": action_only,
        "prompt_completion_total_p50": preflight.get("total_p95"),
        "notes": [
            "All lengths are measured by the LFM3 tokenizer after the tail_v1 window.",
            "A truncated window is not a truncated prompt: whole units were dropped from the oldest end.",
            "An action-only window may omit the final action's observation by design; it never invents one.",
        ],
    }


# ---------------------------------------------------------------------------
# build
# ---------------------------------------------------------------------------

def build(args) -> dict:
    if not args.offline:
        raise BuildError("Phase 12 builder is offline-only; pass --offline")
    decisions = LIC.load_decisions(args.decisions or None)
    catalog = LIC.load_catalog(base_path=args.catalog or None)
    selected = [s.strip() for s in args.sources.split(",") if s.strip()]
    unknown = [s for s in selected if s not in SOURCE_DEFS]
    if unknown:
        raise BuildError(f"unknown source(s): {', '.join(unknown)}")
    selected = list(dict.fromkeys(selected))
    if not selected:
        raise BuildError("no sources selected")
    # Phase 12 measured caps must win over the older V7 defaults.
    caps = {**V7.DEFAULT_CAPS, **V8.PHASE12_CAPS}
    if args.caps:
        for part in args.caps.split(","):
            if not part.strip():
                continue
            key, value = part.split("=", 1)
            caps[key.strip()] = int(value)
    floors = dict(V7.DEFAULT_FLOORS)
    if args.floors:
        for part in args.floors.split(","):
            if not part.strip():
                continue
            key, value = part.split("=", 1)
            if int(value) < V7.DEFAULT_FLOORS[key]:
                raise BuildError(f"--floors {key} is below the V7 acceptance floor")
            floors[key] = int(value)
    if not (0.0 <= args.val_ratio < 0.5):
        raise BuildError("--val-ratio must be in [0, 0.5)")

    tokenizer_info = V7.tokenizer_info_v7(args.tokenizer)
    tokenizer = tokenizer_info.pop("tokenizer")
    tokenizer_meta = {k: v for k, v in tokenizer_info.items() if k != "tokenizer"}
    tokenizer_meta["path"] = args.tokenizer

    derived_dir = os.path.join(os.path.dirname(os.path.abspath(args.out)), "derived")
    os.makedirs(derived_dir, exist_ok=True)

    records: list[dict] = []
    rejected: list[dict] = []
    source_stats: dict[str, dict] = {}
    conversion: dict[str, dict] = {}
    for name in selected:
        recs, rej, stats, conv = _adapt_one(
            name, decisions=decisions, catalog=catalog, raw_dir=args.raw_dir,
            staging=args.staging, pi_thomas_dir=args.pi_thomas_dir,
            derived_dir=derived_dir, args=args)
        # Bound memory: keep only the sessions this source can contribute. The
        # adapter still reports the full accepted count, so the pre-cap drop is
        # visible in the manifest rather than silently discarded.
        kept, pre_cap_rej = V7.apply_session_caps_v7(recs, caps)
        rejected.extend(rej)
        rejected.extend(pre_cap_rej)
        records.extend(kept)
        source_stats[name] = stats
        conversion[name] = conv
        print(f"adapter {name}: accepted={len(recs)} rejected={len(rej)} "
              f"kept_after_session_cap={len(kept)}", flush=True)

    if args.a11y_audit:
        a11y_stats: dict = {}
        V8.adapt_a11y_cua(
            metadata_path=os.path.join(args.staging, "a11y-cua", "metadata_1.json"),
            log_paths=sorted(glob.glob(os.path.join(args.staging, "a11y-cua", "*.exe.json"))),
            revision=V8.SOURCE_SPECS["a11y_cua"]["revision"],
            license={},
            stats=a11y_stats)
        conversion["a11y_cua_audit"] = {
            "dataset_id": V8.A11Y_CUA_DS, "adapter": "V8.adapt_a11y_cua",
            "records": 0, "adapter_stats": a11y_stats,
            "decision": "NOT_INGESTED",
            "reason": "staged pilot has key_press events and no screenshot; no faithful observation",
        }

    accounting_errors: list[str] = []
    for name in selected:
        accepted = int(source_stats[name].get("accepted_by_adapter") or 0)
        accounting_errors.extend(_close_adapter_accounting(name, source_stats[name], accepted))
    if accounting_errors:
        raise BuildError("; ".join(accounting_errors))

    accepted_by_adapter = Counter({
        SOURCE_DEFS[name]["dataset_id"]: int(stats.get("accepted_by_adapter") or 0)
        for name, stats in source_stats.items()
    })
    records, cap_rej = V7.apply_session_caps_v7(records, caps)
    rejected.extend(cap_rej)
    records, dedupe_rej = V7.dedupe_sessions_v7(records)
    rejected.extend(dedupe_rej)

    examples: list[dict] = []
    window_rej: list[dict] = []
    records_with_examples: set[str] = set()
    for rec in records:
        ex, rj = V7.window_record_v7(rec, tokenizer, finish_policy="native_sft")
        examples.extend(ex)
        window_rej.extend(rj)
        if ex:
            records_with_examples.add((rec.get("meta") or {}).get("record_uid"))
    rejected.extend(window_rej)
    print(f"windowed: {len(examples)} examples from {len(records_with_examples)} records; "
          f"rejected={len(window_rej)}", flush=True)

    examples, ex_cap_rej = V7.apply_example_caps_v7(examples, caps)
    rejected.extend(ex_cap_rej)
    examples, step_rej = V7.dedupe_v7(examples)
    rejected.extend(step_rej)
    examples, syn_rej = _enforce_synthetic_cap(examples, cap=args.synthetic_cap)
    rejected.extend(syn_rej)
    _annotate_split_groups(examples, records)

    bench = _bench_fingerprint(args.bench_dir, args.bench_snapshot)
    if bench["mismatches"]:
        raise BuildError("frozen benchmark fingerprint changed: " + "; ".join(bench["mismatches"]))
    contamination = V7.bench_contamination_v7(examples, args.bench_dir)
    if not contamination.get("ok"):
        raise BuildError(f"benchmark contamination: {len(contamination.get('hits') or [])} hit(s)")

    train, val = V7.split_v7(examples, seed=args.seed, val_ratio=args.val_ratio,
                             group_field="split_group_uid")
    split_by_uid = {e.get("example_uid"): e.get("split") for e in train + val}
    for ex in examples:
        ex["split"] = split_by_uid.get(ex.get("example_uid"))

    behavior = V7.behavior_report_v7(examples)
    floor_report = V7.floor_report_v7(examples, floors)
    controlled_report = {
        "met": False,
        "counts": {},
        "missing": sorted(V7.CONTROLLED_REQUIRED_FLOORS),
        "note": "Phase 12 is general SFT; no controlled demonstrations were loaded.",
    }
    preflight = V7.tokenizer_preflight_v7(examples, tokenizer)
    token = _token_analysis(examples, preflight)
    quality = _quality_audit(records, examples, rejected, conversion)
    dedupe = _dedupe_audit(
        examples, records, rejected,
        existing_corpus=args.existing_corpus or os.path.join(
            paths.temp_path("phase-9-v6"), "v6_corpus.jsonl"))
    leakage = {
        "benchmark": contamination,
        "benchmark_fingerprint": bench,
        "v7_controlled_store": {
            "accepted_demos": 0,
            "note": "The V7 store was not loaded by this builder and remains absent from this corpus.",
        },
        "existing_corpus": {
            "path": dedupe.get("existing_corpus_path"),
            "prompts_loaded": dedupe.get("existing_corpus_prompts_loaded"),
            "prompt_matches": dedupe.get("existing_corpus_prompt_matches"),
        },
    }

    by_source = Counter(e.get("dataset_id") for e in examples)
    by_source_train = Counter(e.get("dataset_id") for e in train)
    by_source_val = Counter(e.get("dataset_id") for e in val)
    per_tool_target = Counter(
        D.tool_name(c) for e in examples
        for c in ((e.get("target_message") or {}).get("tool_calls") or []))
    per_tool_all = Counter(
        D.tool_name(c) for e in examples
        for m in (e.get("prompt_messages") or []) + [e.get("target_message") or {}]
        for c in (m.get("tool_calls") or []))
    coverage = {
        "per_tool_target": dict(per_tool_target),
        "per_tool_all_calls": dict(per_tool_all),
        "per_behavior": behavior.get("behaviors") or {},
        "per_source": behavior.get("per_source") or {},
        "missing_tools": [t for t in V7.TOOL_NAMES if per_tool_all.get(t, 0) == 0],
    }

    records_by_source = Counter(V7.dataset_id_v7(r) for r in records)
    examples_by_source = Counter(e.get("dataset_id") for e in examples)
    for name, stats in source_stats.items():
        ds = SOURCE_DEFS[name]["dataset_id"]
        accepted = int(accepted_by_adapter.get(ds, 0))
        in_corpus = sum(1 for r in records
                        if V7.dataset_id_v7(r) == ds and (r.get("meta") or {}).get("record_uid") in records_with_examples)
        stats["accepted_by_adapter"] = accepted
        stats["accepted_in_corpus"] = in_corpus
        stats["rejected_build"] = max(0, accepted - in_corpus)
        stats["examples"] = int(examples_by_source.get(ds, 0))
        stats["final_train"] = int(by_source_train.get(ds, 0))
        stats["final_val"] = int(by_source_val.get(ds, 0))
        stats["dataset_id"] = ds
        stats["revision"] = SOURCE_DEFS[name]["revision"]
        stats["source_type"] = SOURCE_DEFS[name]["source_type"]
        stats["adapter"] = SOURCE_DEFS[name]["adapter"]
        stats["accounting_basis"] = (
            "accepted_plus_rejected_sessions" if name == "pi_thomas" else "jsonl_or_parquet_rows")
        stats["decision"] = conversion[name]["license_status"]
        stats["conditions"] = conversion[name]["conditions"]
        stats["license"] = conversion[name]["license"]
        conversion[name]["accepted_in_corpus"] = in_corpus
        conversion[name]["examples"] = int(examples_by_source.get(ds, 0))
        conversion[name]["final_train"] = int(by_source_train.get(ds, 0))
        conversion[name]["final_val"] = int(by_source_val.get(ds, 0))

    source_accounting = {}
    for name, stats in source_stats.items():
        source_accounting[name] = {
            "raw_rows": stats.get("raw_rows"),
            "raw_units": stats.get("raw_units"),
            "malformed": stats.get("malformed"),
            "filtered": stats.get("filtered"),
            "rejected_adapter": stats.get("rejected"),
            "accepted_by_adapter": stats.get("accepted_by_adapter"),
            "accepted_in_corpus": stats.get("accepted_in_corpus"),
            "rejected_build": stats.get("rejected_build"),
            "examples": stats.get("examples"),
            "identity": (int(stats.get("malformed") or 0) + int(stats.get("filtered") or 0)
                         + int(stats.get("rejected") or 0) + int(stats.get("accepted_by_adapter") or 0)
                         == int(stats.get("raw_units") or stats.get("raw_rows") or 0)),
        }

    split_proof = {
        "group_field": "split_group_uid",
        "seed": args.seed,
        "val_ratio": args.val_ratio,
        "train_examples": len(train),
        "val_examples": len(val),
        "train_groups": len({e.get("split_group_uid") for e in train}),
        "val_groups": len({e.get("split_group_uid") for e in val}),
        "overlap": sorted({e.get("split_group_uid") for e in train}
                          & {e.get("split_group_uid") for e in val}),
        "disjoint": {e.get("split_group_uid") for e in train}.isdisjoint(
            {e.get("split_group_uid") for e in val}),
        "train_sources": dict(by_source_train),
        "val_sources": dict(by_source_val),
    }

    manifest = {
        "schema_version": "v8",
        "corpus_version": "phase12-v8",
        "generated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "build_config": {
            "sources": selected,
            "caps": caps,
            "floors": floors,
            "seed": args.seed,
            "val_ratio": args.val_ratio,
            "synthetic_cap": args.synthetic_cap,
            "finish_policy": "native_sft",
            "context_policy": V7.CONTEXT_POLICY,
            "max_prompt_tokens": V7.MAX_PROMPT_TOKENS,
            "max_completion_tokens": V7.MAX_COMPLETION_TOKENS,
            "max_total_tokens": V7.MAX_TOTAL_TOKENS,
            "tokenizer_path": args.tokenizer,
            "tokenizer_sha256": tokenizer_meta.get("sha256"),
            "bench_dir": os.path.abspath(args.bench_dir),
            "bench_snapshot": os.path.abspath(args.bench_snapshot) if args.bench_snapshot else None,
            "raw_dir": os.path.abspath(args.raw_dir),
            "staging_dir": os.path.abspath(args.staging),
            "pi_thomas_dir": os.path.abspath(args.pi_thomas_dir) if args.pi_thomas_dir else None,
            "offline": True,
            "a11y_audit": bool(args.a11y_audit),
            "code_version": V8.ADAPTER_VERSION,
            "window_optimisation": "binary_suffix_search_v1",
        },
        "n_examples": len(examples),
        "n_train": len(train),
        "n_val": len(val),
        "n_records": len(records),
        "n_rejected": len(rejected),
        "by_source": dict(by_source),
        "by_source_train": dict(by_source_train),
        "by_source_val": dict(by_source_val),
        "sources": source_stats,
        "conversion": conversion,
        "source_accounting": source_accounting,
        "behavior_report": behavior,
        "floors": floor_report,
        "floor_gate_applied": False,
        "floor_gate_note": "Phase 12 reports V7 floor coverage; only build_corpus_v7.py gates on it.",
        "controlled_floors": controlled_report,
        "tokenizer": tokenizer_meta,
        "tokenizer_preflight": preflight,
        "token_analysis": token,
        "coverage": coverage,
        "quality": quality,
        "dedupe": dedupe,
        "split_proof": split_proof,
        "contamination": contamination,
        "leakage": leakage,
        "integrity": {
            "corpus_sha256": None,
            "corpus_rows": len(examples),
            "train_rows": len(train),
            "val_rows": len(val),
            "all_fit": bool(preflight.get("all_fit")),
            "all_end_with_eos": bool(preflight.get("all_end_with_eos")),
        },
        "artifacts": {},
        "limitations": [
            "No controlled demonstrations: the seven controlled-only floors remain at zero.",
            "No verified manual recovery or argument-repair labels: structural tags are not labels.",
            "SWE-Hero is synthetic and its 100% finish rate is not a success distribution.",
            "Terminal-Bench observations are display summaries; pointer observations are never emitted.",
            "A11y-CUA is audit-only: the staged session has key events and no screenshot.",
            "Open-SWE and OpenHands edits that need unseen base content are rejected, not reconstructed.",
        ],
    }

    os.makedirs(args.out, exist_ok=True)
    corpus_path = os.path.join(args.out, "v8_corpus.jsonl")
    train_path = os.path.join(args.out, "v8_train.jsonl")
    val_path = os.path.join(args.out, "v8_val.jsonl")
    rejected_path = os.path.join(args.out, "v8_rejected.json")
    _write_jsonl(corpus_path, examples)
    _write_jsonl(train_path, train)
    _write_jsonl(val_path, val)
    _write_json(rejected_path, {
        "schema_version": "v8", "count": len(rejected),
        "counts_by_reason": dict(Counter(str(r.get("reason")) for r in rejected)),
        "rejected": rejected,
    })
    outputs = {
        "v8_retention.json": {"totals": {"examples": len(examples), "train": len(train),
                                         "val": len(val), "rejected": len(rejected)},
                              "per_source": conversion},
        "v8_behavior_report.json": behavior,
        "v8_token_analysis.json": token,
        "v8_quality_audit.json": quality,
        "v8_dedupe_split.json": {"dedupe": dedupe, "split": split_proof},
        "v8_leakage.json": leakage,
        "v8_conversion_stats.json": conversion,
        "v8_coverage.json": coverage,
        "v8_bench_fingerprint.json": bench,
        "v8_input_inventory.json": {
            "schema_version": "v8",
            "sources": {name: stats.get("input_inventory") for name, stats in source_stats.items()},
        },
    }
    for filename, obj in outputs.items():
        _write_json(os.path.join(args.out, filename), obj)
    part_dir = os.path.join(args.out, "v8_partitions")
    os.makedirs(part_dir, exist_ok=True)
    partitions = defaultdict(list)
    for ex in examples:
        partitions[V7.CAP_KEY_BY_DATASET.get(ex.get("dataset_id"), "other")].append(ex)
    for key, rows in sorted(partitions.items()):
        _write_jsonl(os.path.join(part_dir, f"{key}.jsonl"), rows)

    artifacts = {}
    for name in ["v8_corpus.jsonl", "v8_train.jsonl", "v8_val.jsonl", "v8_rejected.json",
                 *outputs.keys()]:
        path = os.path.join(args.out, name)
        artifacts[name] = _artifact_meta(path)
    for key in sorted(partitions):
        rel = f"v8_partitions/{key}.jsonl"
        artifacts[rel] = _artifact_meta(os.path.join(args.out, rel))
    manifest["artifacts"] = artifacts
    manifest["integrity"]["corpus_sha256"] = artifacts["v8_corpus.jsonl"]["sha256"]
    _write_json(os.path.join(args.out, "v8_manifest.json"), manifest)

    result = verify(args.out)
    _write_json(os.path.join(args.out, "v8_self_check.json"), result)
    if not result.get("ok"):
        try:
            os.remove(os.path.join(args.out, "v8_manifest.json"))
        except OSError:
            pass
        raise BuildError("post-write verification failed: " + "; ".join(result.get("errors") or []))
    manifest["self_check"] = {"ok": True, "n_checked": result.get("n_checked")}
    _write_json(os.path.join(args.out, "v8_manifest.json"), manifest)
    # The inventory is written last so its manifest hash covers the final file.
    inventory = {}
    for name in sorted(os.listdir(args.out)):
        path = os.path.join(args.out, name)
        if os.path.isfile(path):
            inventory[name] = _artifact_meta(path)
    _write_json(os.path.join(args.out, "v8_artifact_inventory.json"), {
        "schema_version": "v8",
        "note": "Includes the manifest and self-check. The manifest cannot include its own hash.",
        "artifacts": inventory,
    })
    return {"manifest": manifest, "examples": examples, "train": train, "val": val,
            "rejected": rejected, "report": result}


# ---------------------------------------------------------------------------
# independent verification
# ---------------------------------------------------------------------------

def _load_jsonl(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _prompt_boundaries_ok(ex: dict) -> tuple[bool, str]:
    pending: list[str] = []
    msgs = ex.get("prompt_messages") or []
    for m in msgs:
        if m.get("role") == "assistant":
            pending.extend(D.tool_name(c) for c in (m.get("tool_calls") or []))
        elif m.get("role") == "tool":
            if not pending:
                return False, "dangling_observation"
            pending.pop(0)
    if pending:
        return False, "dangling_call"
    target_calls = (ex.get("target_message") or {}).get("tool_calls") or []
    if len(target_calls) > 1:
        return False, "multi_call_target"
    if target_calls and D.tool_name(target_calls[0]) not in V7.TOOL_NAMES:
        return False, "unknown_target_tool"
    if not target_calls and not (ex.get("completion_text") or "").strip():
        return False, "empty_target"
    return True, ""


def verify(out_dir: str) -> dict:
    errors: list[str] = []
    checked: list[str] = []
    manifest_path = os.path.join(out_dir, "v8_manifest.json")
    if not os.path.isfile(manifest_path):
        return {"ok": False, "errors": [f"missing:{manifest_path}"], "n_checked": 0, "checked": []}
    with open(manifest_path, encoding="utf-8") as fh:
        manifest = json.load(fh)
    root = os.path.realpath(out_dir)
    for rel, meta in sorted((manifest.get("artifacts") or {}).items()):
        path = os.path.realpath(os.path.join(out_dir, rel))
        if os.path.commonpath([root, path]) != root:
            errors.append(f"path_escape:{rel}")
            continue
        if not os.path.isfile(path):
            errors.append(f"missing:{rel}")
            continue
        if os.path.getsize(path) != meta.get("bytes"):
            errors.append(f"size_mismatch:{rel}")
        if V7._sha256_file(path) != meta.get("sha256"):
            errors.append(f"sha256_mismatch:{rel}")
        if rel.endswith(".jsonl") and V7._count_jsonl_rows(path) != meta.get("rows"):
            errors.append(f"row_mismatch:{rel}")
        checked.append(rel)
    corpus_path = os.path.join(out_dir, "v8_corpus.jsonl")
    train_path = os.path.join(out_dir, "v8_train.jsonl")
    val_path = os.path.join(out_dir, "v8_val.jsonl")
    for path in (corpus_path, train_path, val_path):
        if not os.path.isfile(path):
            errors.append(f"missing:{os.path.basename(path)}")
    if errors:
        return {"ok": False, "errors": errors, "n_checked": len(checked), "checked": checked}
    rows = _load_jsonl(corpus_path)
    train = _load_jsonl(train_path)
    val = _load_jsonl(val_path)
    if len(rows) != manifest.get("n_examples"):
        errors.append("n_examples_mismatch")
    if len(train) != manifest.get("n_train") or len(val) != manifest.get("n_val"):
        errors.append("split_count_mismatch")
    if len(train) + len(val) != len(rows):
        errors.append("train_val_not_corpus")
    actual_by_source = Counter(e.get("dataset_id") for e in rows)
    expected_by_source = {k: int(v) for k, v in (manifest.get("by_source") or {}).items()}
    if dict(actual_by_source) != expected_by_source:
        errors.append(f"by_source_mismatch:{dict(actual_by_source)}!={expected_by_source}")
    for ex in rows:
        uid = ex.get("example_uid")
        if not uid:
            errors.append("missing_example_uid")
            break
        if V7.example_uid_v7(ex.get("record_uid") or "", int(ex.get("target_index") or 0),
                             ex.get("target_sha256") or "") != uid:
            errors.append(f"example_uid_mismatch:{uid}")
            break
        if V7._uid("v7r_", ex.get("dataset_id"), ex.get("revision"), ex.get("raw_id"),
                   "" if ex.get("source_line") is None else ex.get("source_line")) != ex.get("record_uid"):
            errors.append(f"record_uid_mismatch:{uid}")
            break
        if V7._uid("v7g_", ex.get("dataset_id"), ex.get("group_id")) != ex.get("group_uid"):
            errors.append(f"group_uid_mismatch:{uid}")
            break
        if V7._uid("v8s_", ex.get("split_group_id") or "") != ex.get("split_group_uid"):
            errors.append(f"split_group_uid_mismatch:{uid}")
            break
        if not ex.get("license") or not ex.get("license_decision"):
            errors.append(f"missing_license:{uid}")
            break
        if (ex.get("license_decision") or {}).get("status") not in LIC.APPROVING:
            errors.append(f"license_not_approving:{uid}")
            break
        if (ex.get("license_decision") or {}).get("fixture"):
            errors.append(f"fixture_license:{uid}")
            break
        if ex.get("dataset_id") in V7.QUARANTINED_DATASETS:
            errors.append(f"quarantined_source:{uid}")
            break
        if [D.tool_name(t) for t in ex.get("tools") or []] != V7.TOOL_NAMES:
            errors.append(f"tool_order:{uid}")
            break
        if int(ex.get("prompt_tokens") or 0) > V7.MAX_PROMPT_TOKENS:
            errors.append(f"prompt_too_long:{uid}")
            break
        if int(ex.get("completion_tokens") or 0) > V7.MAX_COMPLETION_TOKENS:
            errors.append(f"completion_too_long:{uid}")
            break
        if int(ex.get("total_tokens") or 0) > V7.MAX_TOTAL_TOKENS:
            errors.append(f"total_too_long:{uid}")
            break
        if not (ex.get("completion_text") or "").strip():
            errors.append(f"empty_completion:{uid}")
            break
        if (ex.get("target_message") or {}).get("content") != ex.get("completion_text"):
            errors.append(f"target_text_mismatch:{uid}")
            break
        ok, why = _prompt_boundaries_ok(ex)
        if not ok:
            errors.append(f"{why}:{uid}")
            break
        calls = (ex.get("target_message") or {}).get("tool_calls") or []
        if calls and D.validate_call(D.tools_by_name(V7.TOOLS), calls[0]):
            errors.append(f"invalid_target_call:{uid}")
            break
        if calls and D.tool_name(calls[0]) == "finish":
            if ex.get("target_transform") != "native_verified":
                errors.append(f"finish_transform:{uid}")
                break
            if not ex.get("verified_success"):
                errors.append(f"finish_not_verified:{uid}")
                break
        if ex.get("action_only") and not ex.get("terminal_observation_omitted"):
            # An action-only record may omit an observation only if the final
            # call had one; the flag is informational, not a gate.
            pass
        if ex.get("split") not in ("train", "val"):
            errors.append(f"bad_split:{uid}")
            break
    train_groups = {e.get("split_group_uid") for e in train}
    val_groups = {e.get("split_group_uid") for e in val}
    if not train_groups.isdisjoint(val_groups):
        errors.append("split_group_overlap")
    if {e.get("example_uid") for e in train} & {e.get("example_uid") for e in val}:
        errors.append("train_val_example_overlap")
    if {e.get("example_uid") for e in train} | {e.get("example_uid") for e in val} != {
            e.get("example_uid") for e in rows}:
        errors.append("split_not_partition")
    if not (manifest.get("contamination") or {}).get("ok"):
        errors.append("contamination_not_clear")
    if not (manifest.get("leakage") or {}).get("benchmark_fingerprint", {}).get("byte_identical"):
        errors.append("benchmark_fingerprint_not_clear")
    stored_floor = manifest.get("floors") or {}
    recomputed = V7.floor_report_v7(rows, (manifest.get("build_config") or {}).get("floors") or {})
    if stored_floor.get("floor_counts") != recomputed.get("floor_counts"):
        errors.append("floor_counts_mismatch")
    for name, st in (manifest.get("sources") or {}).items():
        raw = int(st.get("raw_units") or st.get("raw_rows") or 0)
        parts = (int(st.get("malformed") or 0) + int(st.get("filtered") or 0)
                 + int(st.get("rejected") or 0) + int(st.get("accepted_by_adapter") or 0))
        if raw != parts:
            errors.append(f"source_accounting:{name}")
        if int(st.get("accepted_by_adapter") or 0) != (
                int(st.get("accepted_in_corpus") or 0) + int(st.get("rejected_build") or 0)):
            errors.append(f"source_build_accounting:{name}")
        if int(st.get("examples") or 0) != int(actual_by_source.get(st.get("dataset_id"), 0)):
            errors.append(f"source_example_count:{name}")
        for inp in st.get("input_inventory") or []:
            if not inp.get("sha256"):
                errors.append(f"input_hash_missing:{name}")
            if inp.get("bytes") is None:
                errors.append(f"input_bytes_missing:{name}")
    return {"ok": not errors, "errors": errors, "n_checked": len(checked),
            "checked": checked, "n_examples": len(rows), "n_train": len(train),
            "n_val": len(val)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--offline", action="store_true", help="required")
    ap.add_argument("--sources", default=",".join(DEFAULT_SOURCES))
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--staging", default=DEFAULT_STAGING)
    ap.add_argument("--pi-thomas-dir", default=None)
    ap.add_argument("--tokenizer", default=DEFAULT_TOKENIZER)
    ap.add_argument("--bench-dir", default=DEFAULT_BENCH)
    ap.add_argument("--bench-snapshot", default=DEFAULT_BENCH_SNAPSHOT)
    ap.add_argument("--decisions", default=None)
    ap.add_argument("--catalog", default=None)
    ap.add_argument("--caps", default="")
    ap.add_argument("--floors", default="")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--val-ratio", type=float, default=0.06)
    ap.add_argument("--synthetic-cap", type=float, default=0.14)
    ap.add_argument("--open-swe-limit", type=int, default=0)
    ap.add_argument("--swe-hero-limit", type=int, default=0)
    ap.add_argument("--terminalbench-limit", type=int, default=0)
    ap.add_argument("--terminalbench-trials-per-task", type=int, default=2)
    ap.add_argument("--existing-corpus", default=None)
    ap.add_argument("--a11y-audit", action="store_true")
    ap.add_argument("--skip-input-hashes", action="store_true")
    args = ap.parse_args()
    if not args.offline:
        return _fatal("Pass --offline; this builder has no network fallback", 1)
    if not (0.0 <= args.synthetic_cap <= 0.15):
        return _fatal("--synthetic-cap must be in [0, 0.15]", 1)
    args.pi_thomas_dir = args.pi_thomas_dir or _default_pi_thomas_dir()
    if "pi_thomas" in [s.strip() for s in args.sources.split(",")] and not args.pi_thomas_dir:
        return _fatal("pi_thomas selected but no retained Pi session directory was found", 3)
    manifest_path = os.path.join(args.out, "v8_manifest.json")
    if os.path.isfile(manifest_path):
        return _fatal(f"refusing to overwrite existing Phase 12 corpus: {manifest_path}", 4)
    try:
        result = build(args)
    except LIC.QuarantineError as exc:
        return _fatal(f"quarantined source: {exc}", 2)
    except LIC.LicenseError as exc:
        return _fatal(f"licence gate: {exc}", 3)
    except (BuildError, V7.V7GateError, FileNotFoundError) as exc:
        return _fatal(str(exc), 5)
    except Exception as exc:
        return _fatal(f"build failed: {type(exc).__name__}: {exc}", 5)
    manifest = result["manifest"]
    print(f"OK: wrote {manifest['n_examples']} examples to {args.out}")
    print(f"    train={manifest['n_train']} val={manifest['n_val']} "
          f"rejected={manifest['n_rejected']}")
    print("    by_source: " + json.dumps(manifest["by_source"], sort_keys=True))
    print("    floors met: " + json.dumps(
        {k: v for k, v in (manifest["floors"].get("floor_counts") or {}).items()},
        sort_keys=True))
    print("    verification: " + json.dumps(result["report"], sort_keys=True)[:300])
    return 0


if __name__ == "__main__":
    sys.exit(main())
