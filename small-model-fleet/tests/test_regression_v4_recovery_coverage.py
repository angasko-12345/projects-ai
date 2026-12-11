"""Phase 0 reproducer: recovery_coverage is dead code and always reports 0.

Finding (lane 10 F3 / lane 11 finding 5): ``src/smf_data_v4.py:182-185``
builds ``rec`` with a comprehension over ``for t in []``, so it is always
empty and ``recovery_records`` is always ``0``.  A record that clearly recovers
from a failed tool call (error observation, then a corrected retry) is still
reported as zero even though ``error_observations`` and ``has_retry_patterns``
are non-zero for the same input.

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
import smf_data as D  # noqa: E402
import smf_data_v4 as V4  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def assistant_call(name, **args):
    call = {"name": name, "arguments": args}
    return {"role": "assistant", "content": D.render_tool_calls([call]), "tool_calls": [call]}


recovery = {"source": "xlam", "messages": [
    {"role": "user", "content": "read the file"},
    assistant_call("fs_read", path="missing.txt"),
    {"role": "tool", "content": "Error: file not found"},
    assistant_call("fs_read", path="real.txt"),
    {"role": "tool", "content": "contents"},
    {"role": "assistant", "content": "done"},
]}
plain = {"source": "xlam", "messages": [
    {"role": "user", "content": "hello"},
    {"role": "assistant", "content": "hi"},
]}

cov = V4.recovery_coverage([recovery])
check("the input really contains an error observation",
      V4.error_observation_count([recovery]) > 0, V4.error_observation_count([recovery]))
check("the input really contains retry patterns", cov["has_retry_patterns"], cov)
check("a failed-then-retried record counts as a recovery record",
      cov["recovery_records"] >= 1, cov)
check("a plain record is not counted as a recovery record",
      V4.recovery_coverage([plain])["recovery_records"] == 0,
      V4.recovery_coverage([plain]))

error_only = {"source": "xlam", "messages": [
    {"role": "user", "content": "read the file"},
    assistant_call("fs_read", path="missing.txt"),
    {"role": "tool", "content": "Error: file not found"},
    {"role": "assistant", "content": "I could not read it."},
]}
check("an error without a retry is not a recovery record",
      V4.recovery_coverage([error_only])["recovery_records"] == 0,
      V4.recovery_coverage([error_only]))

print(f"\nFAILURES: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
