"""Regenerate the phase-8 artifact manifest: D:\\tmp\\small-model-fleet\\phase-8-v4-distillation\\doc\\MANIFEST.sha256

Writes sha256 hashes of the deliverable files (engine, corpus, docs) relative to
the phase-8 dir. Excludes `discovery/hf_cache` (cache, not artifact) and __pycache__.
"""
import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import smf_paths  # noqa: E402

phases_root = smf_paths.temp_path("phase-8-v4-distillation")
doc_dir = os.path.join(phases_root, "doc")

SKIP_DIRS = {"__pycache__", "discovery", "hf_cache", ".git"}
SKIP_NAMES = {"MANIFEST.sha256", "recovery_manifest.json"}


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    files = []
    for dirpath, dirnames, filenames in os.walk(phases_root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for f in filenames:
            if f in SKIP_NAMES:
                continue
            if f.endswith((".pyc", ".pyo")):
                continue
            files.append(os.path.relpath(os.path.join(dirpath, f), phases_root))
    lines = ["# Phase 8 artifact manifest - sha256 of deliverable files (re-run this tool to refresh)",
             "# phases_root: " + phases_root,
             ""]
    for rel in sorted(files):
        p = os.path.join(phases_root, rel)
        lines.append(f"{sha256_file(p)}  {rel}")
    out = os.path.join(doc_dir, "MANIFEST.sha256")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"manifest: {len(files)} files -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
