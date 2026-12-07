"""Every attribute a kernel calls on smf_kaggle must exist.

Run 3 v2 failed at runtime with `AttributeError: module 'smf_kaggle' has no
attribute 'Generator'`, after the 4B model had already loaded and consumed GPU
quota. The generator lives in smf_bench. This parses the kernel sources and
checks the driver's public surface before anything is pushed.
"""

import ast
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

import smf_kaggle as K  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def references(path):
    tree = ast.parse(open(path, encoding="utf-8").read())
    direct, nested = set(), set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        if isinstance(node.value, ast.Name) and node.value.id == "K":
            direct.add(node.attr)
        elif isinstance(node.value, ast.Attribute):
            inner = node.value
            if isinstance(inner.value, ast.Name) and inner.value.id == "K":
                nested.add((inner.attr, node.attr))
    return direct, nested


def config_of(path):
    """Read the literal CONFIG dict without importing the kernel (no torch)."""
    tree = ast.parse(open(path, encoding="utf-8").read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "CONFIG" for t in node.targets
        ):
            return ast.literal_eval(node.value)
    return {}


def slugify(text):
    """Kaggle's kernel slug: lowercase, every non-alphanumeric run becomes one hyphen.

    This is the rule that turned the title "SMF LFM3 1.7B SFT v1" into
    `smf-lfm3-1-7b-sft-v1` even though the metadata id said `1p7b`. When the
    title does not resolve to the id, Kaggle creates the kernel under the title
    slug and every later CLI call against the declared id fails.
    """
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


kernels = sorted(glob.glob(os.path.join(ROOT, "experiments", "**", "kernel", "run.py"), recursive=True))
# 8 = 6 branch kernels (lfm3-1p7b x4, planner x2) + 2 preserved main
# baselines (lfm3-17b x2, updated to the K.sb.Generator contract above).
check("all experiment kernels were found", len(kernels) == 8, [os.path.relpath(p, ROOT) for p in kernels])

for path in kernels:
    name = "/".join(os.path.relpath(path, ROOT).split(os.sep)[-3:-1])
    direct, nested = references(path)
    missing = sorted(a for a in direct if not hasattr(K, a))
    check(f"{name}: every K.<attr> exists", not missing, missing)
    broken = sorted(f"K.{m}.{a}" for m, a in nested if not (hasattr(K, m) and hasattr(getattr(K, m), a)))
    check(f"{name}: every K.<module>.<attr> exists", not broken, broken)
    check(f"{name}: references the shared generator", "Generator" in {a for _, a in nested})

    meta_path = os.path.join(os.path.dirname(path), "kernel-metadata.json")
    meta = json.load(open(meta_path, encoding="utf-8"))
    cfg = config_of(path)
    check(f"{name}: metadata id matches CONFIG kernel_id", meta.get("id") == cfg.get("kernel_id"),
          f"{meta.get('id')} != {cfg.get('kernel_id')}")
    check(f"{name}: id resolves to the title slug",
          meta.get("id", "").split("/")[-1] == slugify(meta.get("title", "")),
          f"{meta.get('id', '').split('/')[-1]} != {slugify(meta.get('title', ''))}")
    if "lfm3-1p7b-sft-v3" in name:
        src_text = open(path, encoding="utf-8").read()
        check(f"{name}: uses corrected v3 transformation",
              "smf_data_v3" in src_text and "build_dataset_v3" in src_text
              and "validate_conversation_v3" in src_text and "to_prompt_completion_v3" in src_text)
        check(f"{name}: does not retain the old Hermes finish-after-observation transform",
              "render_tool_call(\"finish\"" not in src_text, "old Hermes finish transform found")
    if "lfm3-1p7b-sft-v4" in name:
        src_text = open(path, encoding="utf-8").read()
        check(f"{name}: uses v4 transformation",
              "smf_data_v4" in src_text and "build_v4" in src_text
              and "validate_final_target_v4" in src_text and "to_prompt_completion_v4" in src_text)
        check(f"{name}: does not retain the old Hermes finish-after-observation transform",
              "render_tool_call(\"finish\"" not in src_text, "old Hermes finish transform found")
    if "lfm3-1p7b-sft-v1" in name:
        src_text = open(path, encoding="utf-8").read()
        src_lines = src_text.splitlines()
        pin = [i for i, line in enumerate(src_lines) if 'os.environ["CUDA_VISIBLE_DEVICES"] = "0"' in line]
        first_smf = [i for i, line in enumerate(src_lines)
                     if line.startswith("import smf_") or line.startswith("from smf_")]
        load_idx = next((i for i, line in enumerate(src_lines) if "K.load_model(" in line), None)
        check(f"{name}: visibility pinned before any smf import",
              bool(pin and first_smf) and min(pin) < min(first_smf),
              f"pin={min(pin) if pin else None} first_smf_import={min(first_smf) if first_smf else None}")
        check(f"{name}: refuses non-single GPU before loading the model",
              "expected 1 visible GPU" in src_text and "torch.cuda.device_count()" in src_text
              and load_idx is not None and src_text.find("expected 1 visible GPU") < src_text.find("K.load_model(")
              and 'os.environ["CUDA_VISIBLE_DEVICES"] = "0"' in src_text)
        check(f"{name}: pilot gate carries a real reason",
              "if pilot_log[\"failed\"]:" in src_text
              and "pilot_gate[\"reason\"] = \"pilot run failed: \"" in src_text)
    check(f"{name}: code_file exists", os.path.isfile(os.path.join(os.path.dirname(path), meta.get("code_file", ""))))
    if meta.get("enable_gpu"):
        check(f"{name}: GPU kernel mounts the frozen bench", "wataeshi/smf-bench" in meta.get("dataset_sources", []))

check("the generator is reachable where the kernels expect it", hasattr(K.sb, "Generator"))
check("the driver still exposes provenance", hasattr(K, "provenance") and hasattr(K, "RESULT_SCHEMA_VERSION"))

print(f"\nFAILURES: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
