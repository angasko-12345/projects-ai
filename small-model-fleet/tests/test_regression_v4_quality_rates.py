"""Phase 0 reproducer: data_quality reports fabricated zero failure rates.

Finding (lane 10 F2 / lane 11 finding 5): ``src/smf_data_v4.py:193-195``
hardcodes ``duplicate_rate``, ``parse_failure_rate`` and ``schema_failure_rate``
to ``0.0`` even though ``rejected`` is a parameter and ``dedupe_v4`` records
duplicates as rejections with reason ``"duplicate"`` (``smf_data_v4.py:415``),
while adapters record ``"malformed_row"`` (parse) and ``"invalid_args"``
(schema) rejections.  A manifest consumer reads the zeros as measured quality.

EXPECTED TO FAIL until the product code is fixed: every check asserts the
intended behaviour, not the current one.

Standalone harness script (see tools/run_local_tests.py); no network, no GPU.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
import smf_paths as paths  # noqa: E402

paths.configure_local_env()
import smf_data_v4 as V4  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


record = {
    "schema_version": "v4", "source": "xlam",
    "messages": [{"role": "user", "content": "hi"},
                 {"role": "assistant", "content": "done"}],
}
rejected = [
    {"source": "xlam", "reason": "duplicate"},
    {"source": "xlam", "reason": "malformed_row"},
    {"source": "xlam", "reason": "invalid_args"},
]
quality = V4.data_quality([record], rejected, {})

check("rejections are visible in the report", quality["rejected"] == 3 and
      quality["rejection_reasons"] == {"duplicate": 1, "malformed_row": 1, "invalid_args": 1},
      quality["rejection_reasons"])
check("duplicate_rate reflects duplicate rejections",
      quality["duplicate_rate"] > 0, quality["duplicate_rate"])
check("parse_failure_rate reflects parse rejections",
      quality["parse_failure_rate"] > 0, quality["parse_failure_rate"])
check("schema_failure_rate reflects schema rejections",
      quality["schema_failure_rate"] > 0, quality["schema_failure_rate"])

# The rates must be a function of the input, not constants.
clean = V4.data_quality([record], [], {})
check("failure rates differ between clean and rejected input",
      (clean["duplicate_rate"], clean["parse_failure_rate"], clean["schema_failure_rate"])
      != (quality["duplicate_rate"], quality["parse_failure_rate"], quality["schema_failure_rate"]),
      {"clean": (clean["duplicate_rate"], clean["parse_failure_rate"], clean["schema_failure_rate"]),
       "rejected": (quality["duplicate_rate"], quality["parse_failure_rate"], quality["schema_failure_rate"])})

print(f"\nFAILURES: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
