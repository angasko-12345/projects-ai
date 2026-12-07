"""Offline tests for src/hf_discovery.py. No network, no GPU, no training.

Covers license classification, size hints, trajectory hints (incl. defective
shapes), catalog_row output shape, discover() with a mocked hf_get, write_catalog.
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import smf_paths  # noqa: E402

paths = smf_paths
paths.configure_local_env()

import hf_discovery as H  # noqa: E402

FAILS = []
TMP = paths.temp_path("test-hf-discovery")
os.makedirs(TMP, exist_ok=True)

def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)

# ------------------------------------------------------------------ licenses
row_ap = {"id": "x/y", "tags": ["license:apache-2.0"], "cardData": {"license": "apache-2.0"}}
row_by = {"id": "x/y", "tags": ["license:other"], "cardData": {"licenses": ["MIT"]}}
row_none = {"id": "x/y"}
row_other = {"id": "x/y", "tags": ["license:other"]}
check("license: apache-2.0", H.classify_license(row_ap, "", {})["status"] == "APPROVED",
      H.classify_license(row_ap, "", {})["status"])
check("license: 'other' is QUARANTINE and README cannot approve it",
      H.classify_license(row_by, "License: mit\nfoo", {})["status"] == "QUARANTINE"
      and H.classify_license(row_by, "License: mit\nfoo", {})["name"] == "other",
      str(H.classify_license(row_by, "License: mit\nfoo", {})))
check("license: 'other'-only is QUARANTINE", H.classify_license(row_other, "", {})["status"] == "QUARANTINE")
check("license: unknown", H.classify_license(row_none, "", {})["status"] == "UNKNOWN")
check("license: evidence recorded", "evidence" in H.classify_license(row_ap, "", {}))

# ------------------------------------------------------------------ sizes
check("size: unknown for non-matching", H.size_hint({"cardData": {"size_categories": ["<1KiB"]}}) == "unknown",
      H.size_hint({"cardData": {"size_categories": ["<1KiB"]}}))
check("size: tiny", H.size_hint({"cardData": {"size_categories": ["tiny"]}}) == "tiny")
check("size: small", H.size_hint({"cardData": {"size_categories": ["small"]}}) == "small")
check("size: medium", H.size_hint({"cardData": {"size_categories": ["medium"]}}) == "medium")
check("size: unknown", H.size_hint({}) == "unknown")

# ------------------------------------------------------------------ trajectory hints
hints = H.trajectory_hints([
    {"messages": [
        {"role": "user", "content": "do x"},
        {"role": "assistant", "tool_calls": [{"name": "shell_run", "arguments": {}}]},
        {"role": "tool", "content": "ok"},
        {"role": "assistant", "content": "done"},
    ]}
])
check("hints: has_obs True", hints["has_obs"] is True, str(hints))
check("hints: roles set", set(hints["roles"]) == {"assistant", "tool", "user"}, str(hints["roles"]))
check("hints: ends_with_tool False", hints["ends_with_tool"] is False)
hints_tool_end = H.trajectory_hints([{"messages": [{"role": "user", "content": "x"},
                                                   {"role": "assistant", "tool_calls": []},
                                                   {"role": "tool", "content": "err"}]}])
check("hints: ends_with_tool True (defect shape, no crash)", hints_tool_end["ends_with_tool"] is True)
hints_empty = H.trajectory_hints([])
check("hints: empty input -> zero counts", hints_empty["n_users"] == 0 and hints_empty["n_tool_names"] == 0)

# ------------------------------------------------------------------ catalog_row
meta_row = {"_id": "abc", "id": "a/b", "sha": "rev123", "downloads": 100, "likes": 5}
cr = H.catalog_row("a/b", meta_row, first_rows=1)
check("catalog_row: fields", {"id", "revision", "license_status", "trajectory_hints", "source_type_guess", "rank_score"} <= set(cr.keys()))
check("catalog_row: revision", cr["revision"] == "rev123")
check("catalog_row: approved set has positive rank_score", cr["rank_score"] > 0 or cr["license_status"] != "APPROVED")

# ------------------------------------------------------------------ discover with mock
calls = []

def fake_hf_get(url, timeout=30):
    calls.append(url)
    if "/api/datasets?search=" in url:
        q = url.split("search=")[1].split("&")[0]
        return [{"_id": f"m/{q.replace(' ', '_')}", "id": f"mock/{q.replace(' ', '_')}",
                 "sha": "rev", "tags": ["license:mit"], "downloads": 1, "likes": 1}]
    if "/api/datasets/" in url:
        return {"_id": "x", "id": url.split("/api/datasets/")[-1], "sha": "rev-api", "tags": ["license:mit"]}
    return None

H.hf_get = fake_hf_get
rows = H.discover(per_category=3, extra_ids=[])
check("discover: catalog built", len(rows) >= 3, str(len(rows)))
check("discover: search happened for categories", any("search=" in u for u in calls))
approved = [r for r in rows if r["license_status"] == "APPROVED"]
check("discover: mock approved entries present", len(approved) >= 1, str(len(approved)))

# ------------------------------------------------------------------ write_catalog
out_dir = os.path.join(TMP, "out")
H.write_catalog(rows, out_dir)
check("write_catalog: DATASET_CATALOG.json written", os.path.exists(os.path.join(out_dir, "DATASET_CATALOG.json")))
check("write_catalog: DATASET_DISCOVERY.md written", os.path.exists(os.path.join(out_dir, "DATASET_DISCOVERY.md")))
cat = json.load(open(os.path.join(out_dir, "DATASET_CATALOG.json"), encoding="utf-8"))
check("write_catalog: catalog JSON loads and has rows", isinstance(cat, list) and len(cat) == len(rows))

print(f"\nFAILURES: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
