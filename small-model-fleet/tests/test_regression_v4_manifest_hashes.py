"""Phase 0 reproducer: manifest_v4 claims hashes it does not record.

Finding (lane 11 finding 5 / lane 10 F1 context): ``src/smf_data_v4.py:508-531``
lists "record per-file sha256 and split hashes" in ``transformations`` but the
manifest records no per-file hash and no split hash.  Two corpora with the same
record counts but different content produce byte-identical manifests apart from
``generated_utc``, so a manifest cannot tell which data it describes.
``smf_data.manifest`` (used by v1/v3) does record split hashes.

EXPECTED TO FAIL until the product code is fixed: every check asserts the
intended behaviour, not the current one.

Standalone harness script (see tools/run_local_tests.py); no network, no GPU.
"""

import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
import smf_paths as paths  # noqa: E402

paths.configure_local_env()
import smf_data_v4 as V4  # noqa: E402

FAILS = []
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def sha256_values(obj):
    """Every 64-hex string anywhere in a nested manifest structure."""
    if isinstance(obj, str):
        return [obj] if _SHA256.match(obj) else []
    if isinstance(obj, dict):
        return [v for value in obj.values() for v in sha256_values(value)]
    if isinstance(obj, (list, tuple)):
        return [v for item in obj for v in sha256_values(item)]
    return []


def corpus(answer):
    return [{"source": "xlam", "messages": [
        {"role": "user", "content": "same prompt"},
        {"role": "assistant", "content": answer},
    ]}]


manifest_a = V4.manifest_v4(corpus("answer one"), [], {}, {})
manifest_b = V4.manifest_v4(corpus("answer two"), [], {}, {})
without_time = lambda m: {k: v for k, v in m.items() if k != "generated_utc"}

check("the manifest still claims per-file sha256 and split hashes",
      any("sha256" in t and "split hashes" in t for t in manifest_a["transformations"]),
      manifest_a["transformations"])
check("the manifest records at least one sha256 hash",
      bool(sha256_values(manifest_a)), sorted(manifest_a))
check("manifests of same-length different-content corpora differ",
      without_time(manifest_a) != without_time(manifest_b),
      "manifests are identical apart from generated_utc")
check("the same corpus produces the same split hashes",
      V4.manifest_v4(corpus("answer one"), [], {}, {})["split_hashes"] == manifest_a["split_hashes"],
      manifest_a["split_hashes"])
check("a different val corpus changes the val split hash",
      V4.manifest_v4(corpus("same"), corpus("val one"), {}, {})["split_hashes"]["val"]
      != V4.manifest_v4(corpus("same"), corpus("val two"), {}, {})["split_hashes"]["val"])

print(f"\nFAILURES: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
