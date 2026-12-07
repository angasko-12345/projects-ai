"""Offline checks for the local storage policy and its two destructive callers.

No network, no model, no files outside ``D:\\tmp\\small-model-fleet`` are
created. Rejected paths are only ever normalised as strings; they are never
stat-ed.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import smf_paths as paths  # noqa: E402

paths.configure_local_env()

import pack_bench  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def raises(fn, exc=paths.StorageViolation):
    try:
        fn()
    except exc:
        return True
    except Exception as e:  # noqa: BLE001
        print(f"       unexpected {type(e).__name__}: {e}")
        return False
    return False


print("== approved roots ==")
inside = paths.temp_path("policy", "child")
check("path inside the root is accepted", paths.is_approved(inside), inside)
check("root itself is accepted", paths.is_approved(paths.require_temp_root()))

print("== prefix and traversal tricks ==")
check("sibling with the root as a prefix is rejected", raises(lambda: paths.assert_under(r"D:\tmp\small-model-fleet-evil")))
check("parent traversal is rejected", raises(lambda: paths.assert_under(r"D:\tmp\small-model-fleet\..\other")))
check("another D: directory is rejected", raises(lambda: paths.assert_under(r"D:\admin\code\other")))

print("== foreign drive ==")
check("C: path is rejected without being touched", raises(lambda: paths.assert_under(r"C:\Windows\Temp")))
check("C: is not approved", not paths.is_approved(r"C:\Users\admin\AppData\Local\Temp"))
check("UNC path is rejected", raises(lambda: paths.assert_under(r"\\server\share\tmp")))

print("== deletion guard ==")
check("deleting the temp root itself is rejected", raises(lambda: paths.safe_rmtree(paths.require_temp_root())))
check("deleting a C: path is rejected", raises(lambda: paths.safe_rmtree(r"C:\Windows\Temp")))
check("deleting a sibling prefix is rejected", raises(lambda: paths.safe_rmtree(r"D:\tmp\small-model-fleet-evil")))
victim = paths.temp_path("policy", "delete-me")
os.makedirs(victim, exist_ok=True)
paths.safe_rmtree(victim)
check("deleting an approved child works", not os.path.exists(victim))

print("== pack_bench guard ==")
old_argv = sys.argv
try:
    sys.argv = ["pack_bench.py", "--version", "test", "--stage", r"C:\tmp\smf-stage"]
    check("pack_bench rejects a C: stage", raises(pack_bench.main))
    sys.argv = ["pack_bench.py", "--version", "test", "--stage", r"D:\elsewhere\stage"]
    check("pack_bench rejects a D: stage outside the temp root", raises(pack_bench.main))
finally:
    sys.argv = old_argv

print("== environment configuration ==")
check("configuring an off-root base is rejected", raises(lambda: paths.configure_local_env(r"D:\elsewhere")))
env = paths.configure_local_env()
for name in paths.ENV_VARS:
    check(f"{name} points inside the root", paths.is_approved(env[name]), env[name])

old_temp = os.environ.get("TEMP")
try:
    os.environ["TEMP"] = r"C:\Users\admin\AppData\Local\Temp"
    check("check_environment rejects a C: TEMP", raises(paths.check_environment))
finally:
    if old_temp is None:
        os.environ.pop("TEMP", None)
    else:
        os.environ["TEMP"] = old_temp

print("== cache helper ==")
cache = paths.cache_dir("smf-data-test")
check("cache_dir is under the approved root", paths.is_approved(cache), cache)

print(f"\nFAILURES: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
