"""Run every lightweight offline test on the Windows host.

Usage:
    python tools/run_local_tests.py            # all tests
    python tools/run_local_tests.py data paths # substring filter

This is the only supported local test entrypoint. It redirects TEMP, TMP, pip,
Hugging Face and Python bytecode caches to ``D:\\tmp\\small-model-fleet``
before any test process starts, so a default temp directory on ``C:`` cannot be
created by accident.
"""

from __future__ import annotations

import argparse
import glob
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import smf_paths as paths  # noqa: E402


def main() -> int:
    sys.stdout.reconfigure(line_buffering=True)
    ap = argparse.ArgumentParser()
    ap.add_argument("filters", nargs="*", help="substring filters on the test filename")
    args = ap.parse_args()

    env = dict(os.environ)
    env.update(paths.configure_local_env())
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"

    tests = sorted(glob.glob(os.path.join(ROOT, "tests", "test_*.py")))
    if args.filters:
        tests = [t for t in tests if any(f in os.path.basename(t) for f in args.filters)]
    if not tests:
        print("no tests matched")
        return 1

    failed = []
    for path in tests:
        name = os.path.basename(path)
        print(f"\n===== {name} =====")
        proc = subprocess.run([sys.executable, path], cwd=ROOT, env=env)
        if proc.returncode != 0:
            failed.append(name)

    print(f"\n{len(tests) - len(failed)}/{len(tests)} test files passed")
    if failed:
        print("failed: " + ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
