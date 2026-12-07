"""Build SMF SFT Mix V1 from approved sources.

Sources and targets (targets are ceilings, not quotas; fewer are used when
insufficient, and no record is duplicated or fabricated):

  OpenHands            2450 / 245   from Phase 12 approved corpus
  WhiteCircle          1400 / 140   from Phase 12 approved corpus (successful traces)
  nvidia/Open-SWE-Traces 2450/245   resolved==1 only, approved revision, staged shards
  nvidia/SWE-Hero-...  700  / 70    non-empty model_patch, final obs not error, cap 10%

Output (new versioned directory; nothing existing is modified):

  SMF_SFT_Mix_V1/
    records_train.jsonl / records_val.jsonl   canonical V6/V8 records
    train.jsonl / val.jsonl                   tail_v1 windowed examples (2048/512, completion-only)
    manifest.json
    mix_stats.json
    dropped.json
    ...

Pi-thomas and Codex remain archived; no dedicated quota.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

import smf_paths  # noqa: E402

paths = smf_paths
paths.configure_local_env()

import smf_license as LIC  # noqa: E402
import smf_data_v6 as V6  # noqa: E402
import smf_data_v8 as V8  # noqa: E402
import smf_data_v7 as V7  # noqa: E402
from transformers import AutoTokenizer  # noqa: E402

PHASE12 = r"D:\tmp\small-model-fleet\phase-12-approved-corpus-2026-11-29\v6_corpus.jsonl"
STAGING = r"D:\tmp\small-model-fleet\dataset-staging-2026-11-28"
DEFAULT_TOKENIZER = r"D:\tmp\small-model-fleet\lfm3-model-files"

TARGETS = {
    "openhands": {"train": 2450, "val": 245, "share": 0.35},
    "whitecircle": {"train": 1400, "val": 140, "share": 0.20},
    "open_swe": {"train": 2450, "val": 245, "share": 0.35},
    "swe_hero": {"train": 700, "val": 70, "share": 0.10},
}
TOTAL_TRAIN = sum(t["train"] for t in TARGETS.values())
TOTAL_VAL = sum(t["val"] for t in TARGETS.values())

# canonical source strings in Phase 12
OH = V6.OPENHANDS_DS
WC = V6.WHITECIRCLE_DS
OPEN_SWE = V8.OPEN_SWE_DS
SWE_HERO = V8.SWE_HERO_DS


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _norm(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def _near_key(rec: dict) -> str:
    """Normalised near-duplicate key over the *full* trajectory.

    Case + whitespace normalised rendered messages; distinct trajectories with a
    shared first action are NOT collapsed (exact duplicates handled separately
    by V6.trajectory_key_v6)."""
    rendered = json.dumps(rec.get("messages"), sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(_norm(rendered).encode("utf-8")).hexdigest()


def _clean(rec: dict) -> list[str]:
    """Structural re-validation shared by every source."""
    problems = V7.validate_record_v7(rec, allow_action_only_terminal=False)
    hard = [p for p in problems if p != "multi_call_assistant"]
    return hard


def load_phase12(source: str) -> list[dict]:
    out = []
    with open(PHASE12, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec.get("source") == source:
                out.append(rec)
    return out


def adapt_parquet_sources(names: list[str], dataset_id: str, adapter, revision: str,
                          license_obj: dict, source_type: str, stats_out: dict,
                          derived_root: str) -> list[dict]:
    records = []
    os.makedirs(derived_root, exist_ok=True)
    for i, path in enumerate(names):
        stats: dict = {}
        recs, rejected = adapter([path], revision=revision, license=license_obj,
                                 source=dataset_id, source_type=source_type,
                                 stats=stats, derived_dir=derived_root)
        stats_out[f"shard_{i}"] = {
            "path": path, "sha256": _sha256_file(path), "bytes": os.path.getsize(path),
            "stats": {k: v for k, v in stats.items() if k not in ("input_inventory",)},
            "n_rejected": len(rejected),
        }
        records.extend(recs)
    return records


def log(msg: str) -> None:
    print(f"[mix-v1] {msg}", file=sys.stderr, flush=True)


def sample_to_target(records: list[dict], n_train: int, n_val: int, seed: int,
                     label: str) -> tuple[list[dict], list[dict], dict]:
    """Whole-group disjoint train/val; take up to targets; no duplication."""
    groups: dict[str, list[dict]] = {}
    for r in records:
        groups.setdefault(V6.group_key_v6(r), []).append(r)
    keys = sorted(groups)
    rng = random.Random(seed)
    rng.shuffle(keys)
    # interleave groups to fill train then val pools, whole groups at a time
    train_pool, val_pool = [], []
    for k in keys:
        # rough reservation for val: 1/(n_train+n_val) of total in this source
        groups[k].sort(key=lambda r: str((r.get("meta") or {}).get("raw_id")))
    # assign ~6% of groups to val pool, rest to train pool (disjoint)
    n_val_groups = max(1, int(0.08 * len(keys))) if keys else 0
    val_keys = set(keys[:n_val_groups])
    for k in keys:
        (val_pool if k in val_keys else train_pool).extend(groups[k])
    def _order(pool):
        pool = list(pool)
        pool.sort(key=lambda r: str((r.get("meta") or {}).get("raw_id")))
        return pool
    train_pool, val_pool = _order(train_pool), _order(val_pool)
    train = train_pool[:n_train]
    val = val_pool[:n_val]
    info = {
        "source_pool": len(records), "n_groups": len(keys),
        "train_available": len(train_pool), "val_available": len(val_pool),
        "train_selected": len(train), "val_selected": len(val),
        "train_target": n_train, "val_target": n_val, "label": label,
    }
    return train, val, info


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--tokenizer", default=DEFAULT_TOKENIZER)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--open-swe-shards", nargs="*", default=None)
    ap.add_argument("--swe-hero-shards", nargs="*", default=None)
    args = ap.parse_args()
    out_dir = args.out
    os.makedirs(out_dir, exist_ok=True)

    catalog = LIC.load_catalog()
    decisions = LIC.load_decisions()
    dropped: list[dict] = []
    source_inventory: dict = {}
    per_source_stats: dict = {}

    # ---- licence verification for every source -----------------------------
    for ds in (OH, WC, OPEN_SWE, SWE_HERO):
        d = LIC.assert_trainable(ds, catalog=catalog, decisions=decisions)
        source_inventory[ds] = {
            "decision": d.get("decision"), "revision": d.get("revision"),
            "license": d.get("license") or d.get("declared_license"),
            "dataset_id": ds,
        }

    # ---- gather per source --------------------------------------------------
    pools: dict[str, list[dict]] = {}

    # Phase 12 already guarantees V6 canonical validity; window_record_v7 re-validates.
    oh_clean = load_phase12(OH)
    pools["openhands"] = oh_clean

    wc_all = load_phase12(WC)
    # successful-trace; Phase 12 validated; window_record_v7 re-validates
    pools["whitecircle"] = wc_all

    # Open-SWE-Traces
    open_swe_rev = source_inventory[OPEN_SWE]["revision"]
    open_swe_lic = LIC.assert_trainable(OPEN_SWE, catalog=catalog, decisions=decisions)
    if args.open_swe_shards is not None:
        open_swe_shards = args.open_swe_shards
    else:
        retained = os.path.join(STAGING, "open-swe",
                                "openhands-minimax_swe-rebench-v2-00000-of-00018.parquet")
        extra = os.path.join(out_dir, "..", "raw", "open-swe-openhands-minimax",
                             "data", "openhands", "minimax_m25", "swe-rebench-v2",
                             "train-00001-of-00018.parquet")
        extra = os.path.normpath(extra)
        open_swe_shards = [retained] + ([extra] if os.path.exists(extra) else [])
    open_swe_shards = [p for p in open_swe_shards if os.path.exists(p)]
    osw_stats: dict = {}
    open_swe = adapt_parquet_sources(open_swe_shards, OPEN_SWE, V8.adapt_open_swe,
                                     open_swe_rev, open_swe_lic, "open_swe_openhands_v1",
                                     osw_stats, os.path.join(out_dir, "_derived", "open_swe"))
    pools["open_swe"] = open_swe
    per_source_stats["open_swe"] = {"shards": len(open_swe_shards), "shards_detail": osw_stats,
                                    "clean_records": len(open_swe),
                                    "frameworks": sorted({str((r.get("meta") or {}).get("hf_dataset_name")
                                                              or (r.get("meta") or {}).get("upstream_task_set")
                                                              or "openhands") for r in open_swe})}

    # SWE-Hero
    swe_rev = source_inventory[SWE_HERO]["revision"]
    swe_lic = LIC.assert_trainable(SWE_HERO, catalog=catalog, decisions=decisions)
    if args.swe_hero_shards is not None:
        swe_shards = args.swe_hero_shards
    else:
        swe_shards = [os.path.join(STAGING, "swe-hero", "train-00000-of-00014.parquet")]
    swe_shards = [p for p in swe_shards if os.path.exists(p)]
    swe_stats: dict = {}
    swe_hero = adapt_parquet_sources(swe_shards, SWE_HERO, V8.adapt_swe_hero, swe_rev,
                                     swe_lic, "swe_hero_openhands_synthetic_v1",
                                     swe_stats, os.path.join(out_dir, "_derived", "swe_hero"))
    pools["swe_hero"] = swe_hero
    per_source_stats["swe_hero"] = {"shards": len(swe_shards), "shards_detail": swe_stats,
                                    "clean_records": len(swe_hero),
                                    "synthetic": sum(1 for r in swe_hero
                                                     if (r.get("meta") or {}).get("synthetic")),
                                    "verified_success": sum(1 for r in swe_hero
                                                            if (r.get("meta") or {}).get("verified_success")),
                                    "note": "SWE-Hero teacher-instructed finish is NOT counted as independently verified success"}

    # ---- cross-source dedup (exact + near) ---------------------------------
    pre_dedup = {k: len(v) for k, v in pools.items()}
    # exact trajectory dedup per source then global; near-dedup keeps earlier source order
    source_priority = {"openhands": 0, "whitecircle": 1, "open_swe": 2, "swe_hero": 3}
    all_records = [r for name in sorted(pools, key=lambda n: source_priority.get(n, 9))
                   for r in pools[name]]
    seen_traj, seen_near, deduped = set(), set(), []
    for r in all_records:
        tk = V6.trajectory_key_v6(r)
        nk = _near_key(r)
        if tk in seen_traj:
            dropped.append({"source": r["source"], "raw_id": (r.get("meta") or {}).get("raw_id"),
                            "reason": "duplicate_trajectory"})
            continue
        if nk in seen_near:
            dropped.append({"source": r["source"], "raw_id": (r.get("meta") or {}).get("raw_id"),
                            "reason": "near_duplicate"})
            continue
        seen_traj.add(tk)
        seen_near.add(nk)
        deduped.append(r)
    pools_clean = {name: [] for name in pools}
    for r in deduped:
        if r["source"] == OH:
            pools_clean["openhands"].append(r)
        elif r["source"] == WC:
            pools_clean["whitecircle"].append(r)
        elif r["source"] == OPEN_SWE:
            pools_clean["open_swe"].append(r)
        elif r["source"] == SWE_HERO:
            pools_clean["swe_hero"].append(r)
    pools = pools_clean

    # ---- per-source sampling to targets ------------------------------------
    log("pools ready: " + json.dumps({k: len(v) for k, v in pools.items()}))
    train_records, val_records, sampling = [], [], {}
    for name, tgt in TARGETS.items():
        tr, va, info = sample_to_target(pools[name], tgt["train"], tgt["val"],
                                        args.seed, name)
        train_records.extend(tr)
        val_records.extend(va)
        sampling[name] = {**info, "pool_before_dedup": pre_dedup.get(name, 0),
                          "pool_after_dedup": len(pools[name])}

    # ---- final cross-source group disjointness + dedup ---------------------
    train_uids = {(r.get("meta") or {}).get("record_uid") for r in train_records}
    val_uids = {(r.get("meta") or {}).get("record_uid") for r in val_records}
    overlap = train_uids & val_uids
    if overlap:
        val_records = [r for r in val_records if (r.get("meta") or {}).get("record_uid") not in train_uids]
    train_groups = {V6.group_key_v6(r) for r in train_records}
    val_groups = {V6.group_key_v6(r) for r in val_records}
    leaked = train_groups & val_groups
    if leaked:
        val_records = [r for r in val_records if V6.group_key_v6(r) not in train_groups]
        val_groups = {V6.group_key_v6(r) for r in val_records}

    for r in train_records:
        r.setdefault("meta", {})["split"] = "train"
    for r in val_records:
        r.setdefault("meta", {})["split"] = "val"

    # ---- tokenizer ----------------------------------------------------------
    log(f"tokenizer loading; {len(train_records)} train + {len(val_records)} val records")
    tokenizer = AutoTokenizer.from_pretrained(args.tokenizer)
    tokenizer_info = {"path": args.tokenizer,
                      "class": type(tokenizer).__name__,
                      "vocab_size": tokenizer.vocab_size,
                      "has_chat_template": bool(getattr(tokenizer, "chat_template", None))}

    # ---- tail_v1 windowing + token stats -----------------------------------
    windowed_train, windowed_val, window_rejections = [], [], []
    token_lengths = {"prompt": [], "completion": [], "total": []}
    tool_counter = collections.Counter()
    per_source_window = collections.defaultdict(lambda: collections.Counter())

    def _window(records: list[dict], sink: list[dict], split: str):
        for rec in records:
            try:
                examples, rejections = V7.window_record_v7(
                    rec, tokenizer, max_prompt=2048, max_completion=512, max_total=2560,
                    finish_policy="native_sft")
            except Exception as exc:  # record-level windowing failure
                window_rejections.append({"source": rec["source"],
                                          "raw_id": (rec.get("meta") or {}).get("raw_id"),
                                          "reason": f"window_error:{type(exc).__name__}"})
                continue
            for rej in rejections:
                window_rejections.append({**rej, "split": split})
            for ex in examples:
                sink.append(ex)
                pt = ex.get("n_prompt_tokens")
                ct = ex.get("n_completion_tokens")
                if isinstance(pt, int):
                    token_lengths["prompt"].append(pt)
                if isinstance(ct, int):
                    token_lengths["completion"].append(ct)
                if isinstance(pt, int) and isinstance(ct, int):
                    token_lengths["total"].append(pt + ct)
                for m in ex.get("messages") or []:
                    for c in m.get("tool_calls") or []:
                        nm = c.get("name") or c.get("function", {}).get("name")
                        if nm:
                            tool_counter[nm] += 1
                per_source_window[rec["source"]][split] += 1

    _window(train_records, windowed_train, "train")
    log(f"windowed train: {len(windowed_train)}")
    _window(val_records, windowed_val, "val")
    log(f"windowed val: {len(windowed_val)}")

    # cap per source/example, then a global cap guard; examples are never padded
    windowed_train, cap_rej_train = V7.apply_example_caps_v7(windowed_train, {})
    windowed_val, cap_rej_val = V7.apply_example_caps_v7(windowed_val, {})
    for rej in cap_rej_train + cap_rej_val:
        window_rejections.append(rej)

    def _stats(vals: list[int]) -> dict:
        if not vals:
            return {"n": 0}
        s = sorted(vals)
        return {"n": len(s), "min": s[0], "max": s[-1],
                "mean": round(sum(s) / len(s), 2), "p50": s[len(s) // 2],
                "p95": s[min(len(s) - 1, int(0.95 * len(s)))],
                "over_limit": sum(1 for v in s if v > (2048 if vals is token_lengths["prompt"]
                                                       else 512 if vals is token_lengths["completion"]
                                                       else 2560))}

    token_stats = {k: _stats(v) for k, v in token_lengths.items()}

    # ---- write artifacts ----------------------------------------------------
    def write_jsonl(path, rows):
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
        return path

    files = {}
    files["records_train.jsonl"] = write_jsonl(os.path.join(out_dir, "records_train.jsonl"), train_records)
    files["records_val.jsonl"] = write_jsonl(os.path.join(out_dir, "records_val.jsonl"), val_records)
    files["train.jsonl"] = write_jsonl(os.path.join(out_dir, "train.jsonl"), windowed_train)
    files["val.jsonl"] = write_jsonl(os.path.join(out_dir, "val.jsonl"), windowed_val)
    with open(os.path.join(out_dir, "dropped.json"), "w", encoding="utf-8") as fh:
        json.dump({"dropped": dropped, "window_rejections": window_rejections}, fh,
                  indent=2, ensure_ascii=False, default=str)

    by_source_train = collections.Counter(r["source"] for r in train_records)
    by_source_val = collections.Counter(r["source"] for r in val_records)
    mix = {
        "name": "SMF SFT Mix V1",
        "version": "1",
        "seed": args.seed,
        "targets": TARGETS,
        "target_total": {"train": TOTAL_TRAIN, "val": TOTAL_VAL},
        "actual_records": {"train": len(train_records), "val": len(val_records),
                           "total": len(train_records) + len(val_records)},
        "actual_windowed_examples": {"train": len(windowed_train), "val": len(windowed_val)},
        "by_source_train": dict(by_source_train),
        "by_source_val": dict(by_source_val),
        "share_train": {k: round(v / max(1, len(train_records)), 4)
                        for k, v in by_source_train.items()},
        "sampling": sampling,
        "per_source_extra": per_source_stats,
        "source_inventory": source_inventory,
        "group_split": {"train_groups": len(train_groups), "val_groups": len(val_groups),
                        "leaked_groups_removed": len(leaked),
                        "uid_overlap_removed": len(overlap),
                        "disjoint": not (train_groups & val_groups)},
        "dedup": {"exact_duplicates_removed": sum(1 for d in dropped
                                                  if d.get("reason") == "duplicate_trajectory"),
                  "near_duplicates_removed": sum(1 for d in dropped
                                                 if d.get("reason") == "near_duplicate")},
        "tokenizer": tokenizer_info,
        "token_stats": token_stats,
        "windowing": {"mode": "tail_v1", "max_prompt_tokens": 2048,
                      "max_completion_tokens": 512, "max_total_tokens": 2560,
                      "loss": "completion_only", "finish_policy": "native_sft"},
        "tool_usage_in_windowed": {n: tool_counter.get(n, 0) for n in V6.canonical_tool_names()},
        "windowed_by_source": {k: dict(v) for k, v in per_source_window.items()},
        "n_window_rejections": len(window_rejections),
        "excluded_sources": ["MaxDevv/real-pi-coding-agent-traces-sessions",
                             "Nexlab/fable5-agentic-coding-sft",
                             "Lego-X/Terminal-Lego-15k", "berkeley-hci/Reduced-A11y-CUA",
                             "yoonholee/terminalbench-trajectories",
                             "atmike", "markov-ai", "Terminal-Bench"],
        "notes": ["SWE-Hero capped at 10%; its teacher-instructed finish is not independently verified",
                  "Pi-thomas and Codex remain archived; no dedicated quota",
                  "No synthetic/fabricated examples; no duplication to reach targets",
                  "SWE-Hero meta.synthetic preserved; not counted as verified success"],
    }
    mix_path = os.path.join(out_dir, "mix_stats.json")
    with open(mix_path, "w", encoding="utf-8") as fh:
        json.dump(mix, fh, indent=2, ensure_ascii=False, default=str)

    artifacts = {}
    for name, path in list(files.items()) + [("dropped.json", os.path.join(out_dir, "dropped.json")),
                                             ("mix_stats.json", mix_path)]:
        artifacts[name] = {"bytes": os.path.getsize(path), "sha256": _sha256_file(path)}
    manifest = {
        "name": "SMF SFT Mix V1", "schema": "smf-mix-v1", "version": 1, "seed": args.seed,
        "generated_utc": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        "sources": source_inventory,
        "canonical_tools": V6.canonical_tool_names(),
        "targets": TARGETS,
        "actual": mix["actual_records"], "actual_windowed": mix["actual_windowed_examples"],
        "by_source_train": dict(by_source_train), "by_source_val": dict(by_source_val),
        "group_split": mix["group_split"], "dedup": mix["dedup"], "token_stats": token_stats,
        "windowing": mix["windowing"], "artifacts": artifacts,
    }
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False, default=str)

    print(json.dumps({k: mix[k] for k in ("actual_records", "actual_windowed_examples",
                                          "by_source_train", "by_source_val", "group_split",
                                          "dedup", "token_stats", "n_window_rejections")},
                     indent=2, default=str))
    print("wrote", out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())

