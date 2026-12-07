"""Deterministically sample 100 accepted + 100 rejected from Phase 12 for inspection.

Writes SMF_PHASE12_INSPECTION_SAMPLE.json (relative to repo docs/). Read-only.
"""
from __future__ import annotations
import collections
import json
import os
import random
import sys

P12 = r"D:\tmp\small-model-fleet\phase-12-approved-corpus-2026-11-29"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs",
                   "SMF_PHASE12_INSPECTION_SAMPLE.json")


def main() -> int:
    seed = 7
    corpus = []
    with open(os.path.join(P12, "v6_corpus.jsonl"), encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                corpus.append(json.loads(line))
    rejected = json.load(open(os.path.join(P12, "v6_rejected.json"), encoding="utf-8"))["rejected"]

    # accepted: stratify across sources
    by_src = collections.defaultdict(list)
    for r in corpus:
        by_src[r["source"]].append(r)
    rng = random.Random(seed)
    accepted_sample = []
    per_source = max(1, 100 // max(1, len(by_src)))
    for _src, recs in sorted(by_src.items()):
        recs = sorted(recs, key=lambda r: str((r.get("meta") or {}).get("raw_id")))
        pool = list(recs)
        rng.shuffle(pool)
        accepted_sample.extend(pool[:per_source])
    accepted_sample = accepted_sample[:100]
    if len(accepted_sample) < 100:
        have = {id(r) for r in accepted_sample}
        rest = [r for r in corpus if id(r) not in have]
        rest.sort(key=lambda r: str((r.get("meta") or {}).get("raw_id")))
        rng.shuffle(rest)
        accepted_sample.extend(rest[: 100 - len(accepted_sample)])
    accepted_sample = accepted_sample[:100]

    # rejected: stratify across sources + reasons, deterministic
    rb = collections.defaultdict(list)
    for r in rejected:
        rb[(r.get("source"), r.get("reason"))].append(r)
    keys = sorted(rb, key=lambda k: (str(k[0]), str(k[1])))
    rejected_sample = []
    # round-robin across (source,reason)
    idx = 0
    while len(rejected_sample) < 100 and keys:
        k = keys[idx % len(keys)]
        if rb[k]:
            r = rb[k].pop()
            rejected_sample.append(r)
        idx += 1
        if all(not v for v in rb.values()):
            break

    sample = {
        "seed": seed, "n_accepted_total": len(corpus), "n_rejected_total": len(rejected),
        "accepted_n": len(accepted_sample), "rejected_n": len(rejected_sample),
        "accepted_by_source": dict(collections.Counter(r["source"] for r in accepted_sample)),
        "rejected_by_source": dict(collections.Counter(str(r.get("source")) for r in rejected_sample)),
        "rejected_by_reason": dict(collections.Counter(str(r.get("reason")) for r in rejected_sample)),
        "accepted": accepted_sample,
        "rejected": rejected_sample,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(sample, fh, indent=1, ensure_ascii=False, default=str)
    print("wrote", OUT, len(accepted_sample), len(rejected_sample))
    print("rejected_by_reason", json.dumps(sample["rejected_by_reason"], indent=0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
