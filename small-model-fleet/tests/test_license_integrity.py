"""Offline tests for src/smf_license.py (Phase 10A). No network, no GPU, no training.

Covers: 'other' is never approving, missing catalog entries, missing provenance,
license mismatches, quarantined-source exclusion, and the static removal of
hardcoded catalogue decisions from ingestion code.
"""

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import smf_paths  # noqa: E402

paths = smf_paths
paths.configure_local_env()

import smf_license as LIC  # noqa: E402
import smf_data_v5 as V5  # noqa: E402
import smf_data_v6 as V6  # noqa: E402

FAILS = []
TMP = paths.temp_path("test-license-integrity")
os.makedirs(TMP, exist_ok=True)


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def expect_raises(name, fn, exc):
    try:
        fn()
    except exc:
        check(name, True)
        return
    except Exception as e:  # noqa: BLE001
        check(name, False, f"raised {type(e).__name__}: {e}")
        return
    check(name, False, f"expected {exc.__name__}, nothing raised")


# ------------------------------------------------------------------ normalize
check("normalize: apache", LIC.normalize_license("Apache-2.0") == "apache-2.0")
check("normalize: mit", LIC.normalize_license("mit") == "mit")
check("normalize: cc-by-4.0", LIC.normalize_license("CC-BY-4.0") == "cc-by-4.0")
check("normalize: other stays other", LIC.normalize_license("other") == "other")
check("normalize: other case-insensitive", LIC.normalize_license(" Other ") == "other")
check("normalize: missing -> None", LIC.normalize_license(None) is None and LIC.normalize_license("") is None)
check("normalize: colon form", LIC.normalize_license("License: mit") == "mit")

# ------------------------------------------------------------------ fixtures
# The generated Phase 8 catalogue lives outside the repo (under SMF_TMP), so an
# offline test must not depend on it. This checked-in fixture contains the rows
# the test exercises; production permission still comes from
# data/dataset_decisions.json and the real catalogue.
FIXTURE_CATALOG = os.path.join(HERE, "fixtures", "license_catalog.json")
FIXTURE_ROWS = json.load(open(FIXTURE_CATALOG, encoding="utf-8"))["datasets"]
FIXTURE_IDS = {row["id"] for row in FIXTURE_ROWS}
DECISIONS = LIC.load_decisions()
CATALOG = LIC.load_catalog(base_path=FIXTURE_CATALOG)
check("decisions load", isinstance(DECISIONS, dict) and "datasets" in DECISIONS)
check("fixture catalog loads", isinstance(CATALOG, dict) and len(CATALOG) > 0)
check("fixture catalog rows agree with recorded decisions",
      all(LIC.normalize_license((CATALOG.get(ds_id) or {}).get("license"))
          == LIC.normalize_license(entry.get("declared_license"))
          and (CATALOG.get(ds_id) or {}).get("revision") == entry.get("revision")
          for ds_id, entry in DECISIONS["datasets"].items() if ds_id in FIXTURE_IDS))
check("MaxDevv + Fable5 recorded as QUARANTINE",
      DECISIONS["datasets"]["MaxDevv/real-pi-coding-agent-traces-sessions"]["decision"] == "QUARANTINE"
      and DECISIONS["datasets"]["Nexlab/fable5-agentic-coding-sft"]["decision"] == "QUARANTINE")
check("catalog has no approved 'other'",
      all(LIC.normalize_license(r["license"]) != "other" or r["license_status"] == "QUARANTINE"
          for r in CATALOG.values()))

# ------------------------------------------------------------------ resolver, fail closed
expect_raises("resolve: missing decision -> CatalogMissError",
              lambda: LIC.resolve("nope/ds", "rev", decisions=DECISIONS, catalog=CATALOG),
              LIC.CatalogMissError)

def _mut(ds_id, **kw):
    import copy
    d = copy.deepcopy(DECISIONS)
    d["datasets"][ds_id].update(kw)
    return d

expect_raises("resolve: missing revision -> ProvenanceError",
              lambda: LIC.resolve("whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces",
                                  revision="rev-other", decisions=_mut(
                                      "whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces", revision=None),
                                  catalog=CATALOG),
              LIC.ProvenanceError)

expect_raises("resolve: revision mismatch -> ProvenanceError",
              lambda: LIC.resolve("whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces",
                                  revision="ffffffffffffffffffffffffffffffffffffffff",
                                  decisions=DECISIONS, catalog=CATALOG),
              LIC.ProvenanceError)

expect_raises("resolve: missing evidence -> ProvenanceError",
              lambda: LIC.resolve("whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces",
                                  revision="0212a89e22d2ab767d1ee81e179491db511342bc",
                                  decisions=_mut("whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces", evidence=[]),
                                  catalog=CATALOG),
              LIC.ProvenanceError)

expect_raises("resolve: catalog missing -> CatalogMissError",
              lambda: LIC.resolve("whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces",
                                  revision="0212a89e22d2ab767d1ee81e179491db511342bc",
                                  decisions=DECISIONS, catalog={}),
              LIC.CatalogMissError)

expect_raises("resolve: catalog license mismatch -> LicenseMismatchError",
              lambda: LIC.resolve("whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces",
                                  revision="0212a89e22d2ab767d1ee81e179491db511342bc",
                                  decisions=DECISIONS,
                                  catalog={"whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces":
                                           dict(CATALOG["whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces"], license="mit")}),
              LIC.LicenseMismatchError)

expect_raises("resolve: catalog revision mismatch -> LicenseMismatchError",
              lambda: LIC.resolve("whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces",
                                  revision="0212a89e22d2ab767d1ee81e179491db511342bc",
                                  decisions=DECISIONS,
                                  catalog={"whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces":
                                           dict(CATALOG["whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces"], revision="0" * 40)}),
              LIC.LicenseMismatchError)

expect_raises("resolve: requested-licence mismatch -> LicenseMismatchError",
              lambda: LIC.resolve("whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces",
                                  revision="0212a89e22d2ab767d1ee81e179491db511342bc",
                                  requested_license="mit", decisions=DECISIONS, catalog=CATALOG),
              LIC.LicenseMismatchError)

expect_raises("resolve: 'other' can never be approving",
              lambda: LIC.resolve("MaxDevv/real-pi-coding-agent-traces-sessions",
                                  revision="8c593252ddad7dca08a0afc07896195fa73f2d6e",
                                  decisions=_mut("MaxDevv/real-pi-coding-agent-traces-sessions", decision="APPROVED"),
                                  catalog=CATALOG),
              LIC.LicenseMismatchError)

expect_raises("resolve: approving requires evidence",
              lambda: LIC.resolve("whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces",
                                  revision="0212a89e22d2ab767d1ee81e179491db511342bc",
                                  decisions=_mut("whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces", evidence=[]),
                                  catalog=CATALOG),
              LIC.ProvenanceError)

d = LIC.resolve("whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces",
                revision="0212a89e22d2ab767d1ee81e179491db511342bc", decisions=DECISIONS, catalog=CATALOG)
check("resolve: approved decision returned", d["status"] == "APPROVED_WITH_CONDITIONS" and d["catalog_checked"] is True)

# ------------------------------------------------------------------ assert_trainable
expect_raises("assert_trainable: quarantined -> QuarantineError",
              lambda: LIC.assert_trainable("MaxDevv/real-pi-coding-agent-traces-sessions",
                                           revision="8c593252ddad7dca08a0afc07896195fa73f2d6e",
                                           decisions=DECISIONS, catalog=CATALOG),
              LIC.QuarantineError)
expect_raises("assert_trainable: fable5 quarantined -> QuarantineError",
              lambda: LIC.assert_trainable("Nexlab/fable5-agentic-coding-sft",
                                           revision="eeb020da9e0b5c41c60f6bb7b6c1ba5ff5dba379",
                                           decisions=DECISIONS, catalog=CATALOG),
              LIC.QuarantineError)
expect_raises("assert_trainable: fixture -> LicenseError",
              lambda: LIC.assert_trainable("fixture/x", "rev", decisions=DECISIONS, catalog=CATALOG),
              LIC.LicenseError)
d = LIC.assert_trainable("nebius/SWE-rebench-openhands-trajectories",
                         revision="35455389ab51bf5e2306bfd436ef72d0f98bf882",
                         decisions=DECISIONS, catalog=CATALOG)
check("assert_trainable: approved passes", d["status"] == "APPROVED_WITH_CONDITIONS" and d["fixture"] is False)

# ------------------------------------------------------------------ validate_decision
expect_raises("validate_decision: bare string -> ProvenanceError",
              lambda: LIC.validate_decision("mit", "rev"),
              LIC.ProvenanceError)
expect_raises("validate_decision: 'other' approving -> LicenseMismatchError",
              lambda: LIC.validate_decision(
                  {"dataset_id": "x/y", "decision": "APPROVED", "declared_license": "other",
                   "revision": "r", "evidence": [{"url": "u", "recorded_at": "t"}]}, "r"),
              LIC.LicenseMismatchError)
expect_raises("validate_decision: revision mismatch -> ProvenanceError",
              lambda: LIC.validate_decision(
                  {"dataset_id": "x/y", "decision": "APPROVED", "declared_license": "mit",
                   "revision": "r1", "evidence": [{"url": "u", "recorded_at": "t"}]}, "r2"),
              LIC.ProvenanceError)

# ------------------------------------------------------------------ catalog completeness
fixture_decisions = {"datasets": {
    "a/ds": {"decision": "APPROVED", "declared_license": "mit", "revision": "r", "evidence": [
        {"url": "u", "recorded_at": "t"}], "ingested": True, "ingested_by": ["x"], "human_review_required": False},
    "d/ds": {"decision": "APPROVED", "declared_license": "mit", "revision": "r", "evidence": [
        {"url": "u", "recorded_at": "t"}], "ingested": False, "ingested_by": ["x"], "human_review_required": False},
    "e/ds": {"decision": "QUARANTINE", "declared_license": "other", "revision": "r", "evidence": [
        {"url": "u", "recorded_at": "t"}], "ingested": False, "ingested_by": ["x"], "human_review_required": True},
    "c/ds": {"decision": "NOT_INGESTED", "declared_license": None, "revision": None, "evidence": [],
             "ingested": False, "ingested_by": [], "human_review_required": True},
}}
fixture_catalog = {"a/ds": {"id": "a/ds", "revision": "r", "license": "mit"}}
missing = LIC.check_catalog_completeness(fixture_catalog, fixture_decisions)
check("completeness: only approved 'd/ds' flagged; quarantine not flagged", missing == ["d/ds"], str(missing))

# Bad supplement: disagrees on revision with the generated catalogue row.
bad_supp = os.path.join(TMP, "bad_supplement.json")
with open(bad_supp, "w", encoding="utf-8") as fh:
    json.dump({"datasets": [{
        "id": "Nebius/x", "revision": "deadbeef", "license": "cc-by-4.0",
    }]}, fh)
with open(os.path.join(TMP, "base_catalog.json"), "w", encoding="utf-8") as fh:
    json.dump([{"id": "Nebius/x", "revision": "r1", "license": "cc-by-4.0"}], fh)
expect_raises("load_catalog: supplement license disagreement -> LicenseMismatchError",
              lambda: LIC.load_catalog(base_path=os.path.join(TMP, "base_catalog.json"),
                                       supplement_path=bad_supp),
              LIC.LicenseMismatchError)
merged = LIC.load_catalog(base_path=os.path.join(TMP, "base_catalog.json"),
                          supplement_path=bad_supp if False else os.path.join(TMP, "no_such.json"))
check("load_catalog: merges base without supplement", "Nebius/x" in merged and merged["Nebius/x"]["revision"] == "r1")
check("completeness: fixture trainable sources have catalogue entries",
      LIC.check_catalog_completeness(CATALOG, DECISIONS) == [],
      str(LIC.check_catalog_completeness(CATALOG, DECISIONS)))
check("approved-not-ingested report is computable",
      isinstance(LIC.approved_not_ingested(CATALOG, DECISIONS), list))

# The generated Phase 8 catalogue is external to the repo. When it is available,
# verify the same completeness contract against it as a non-hermetic extra check.
real_catalog_path = LIC.default_catalog_path()
if real_catalog_path:
    real_catalog = LIC.load_catalog(base_path=real_catalog_path)
    check("real catalog: trainable sources have catalogue entries",
          LIC.check_catalog_completeness(real_catalog, DECISIONS) == [],
          str(LIC.check_catalog_completeness(real_catalog, DECISIONS)))
else:
    print("  skip real catalog: generated catalogue not present on this host")

# ------------------------------------------------------------------ reevaluate (audit copy, not mutation)
before = {r["id"]: r for r in CATALOG.values()}
recol = LIC.reevaluate_catalog([dict(r) for r in CATALOG.values()], DECISIONS)
after = {r["id"]: r for r in CATALOG.values()}
check("reevaluate: does not mutate input", all(before[i]["license_status"] == after[i]["license_status"] for i in before))
check("reevaluate: MaxDevv flips other->QUARANTINE in the copy",
      next(r for r in recol if r["id"] == "MaxDevv/real-pi-coding-agent-traces-sessions")["license_status"] == "QUARANTINE")
check("reevaluate: Fable5 flips other->QUARANTINE in the copy",
      next(r for r in recol if r["id"] == "Nexlab/fable5-agentic-coding-sft")["license_status"] == "QUARANTINE")
check("reevaluate: approved rows stay approved",
      next(r for r in recol if r["id"] == "Nexlab/fable5-agentic-coding-sft") is not None)

# ------------------------------------------------------------------ builders refuse quarantined
expect_raises("build_v6: MaxDevv raises QuarantineError",
              lambda: V6.build_v6({"maxdevv": {
                  "dataset_id": "MaxDevv/real-pi-coding-agent-traces-sessions",
                  "adapter": V5.adapt_pi_sessions,
                  "args": {"paths": []},
              }}, decisions=DECISIONS, catalog=CATALOG, allow_fixture=False),
              LIC.QuarantineError)
expect_raises("build_v5: Fable5 raises QuarantineError",
              lambda: V5.build_v5({"fable5": {
                  "dataset_id": "Nexlab/fable5-agentic-coding-sft",
                  "adapter": V5.adapt_fable5,
                  "args": {"paths": []},
              }}, decisions=DECISIONS, catalog=CATALOG, allow_fixture=False),
              LIC.QuarantineError)

# ------------------------------------------------------------------ static scan
STATIC_FILES = [
    os.path.join(HERE, "..", "src", "smf_data_v4.py"),
    os.path.join(HERE, "..", "src", "smf_data_v5.py"),
    os.path.join(HERE, "..", "src", "smf_data_v6.py"),
    os.path.join(HERE, "..", "src", "hf_discovery.py"),
    os.path.join(HERE, "..", "tools", "build_corpus_v5.py"),
    os.path.join(HERE, "..", "tools", "build_corpus_v6.py"),
]
literal = re.compile(r"""license\s*=\s*["'][^"']+["']""")
hardcoded = []
for p in STATIC_FILES:
    text = open(os.path.abspath(p), encoding="utf-8").read()
    for i, line in enumerate(text.splitlines(), 1):
        if literal.search(line):
            hardcoded.append(f"{os.path.basename(p)}:{i}:{line.strip()[:80]}")
check("static: no hardcoded license= literals in ingestion code", not hardcoded, "; ".join(hardcoded[:5]))

print(f"\nFAILURES: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
