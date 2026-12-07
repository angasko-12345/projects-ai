"""Render a human-readable per-source filtering/rejection report for a V6 build.

Reads ``v6_manifest.json`` (the authority for counts and input hashes) and
``v6_stats.json`` and writes ``SOURCE_FILTERING_REPORT.md`` next to them.

Usage:
    py -3.12 tools/report_phase12_sources.py --out DIR
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

import smf_paths  # noqa: E402

paths = smf_paths
paths.configure_local_env()


def _table(rows: list[list[str]], head: list[str]) -> list[str]:
    out = ["| " + " | ".join(head) + " |",
           "|" + "|".join("---" for _ in head) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return out


def _reasons(counts: dict | None) -> str:
    if not counts:
        return "—"
    return ", ".join(f"`{k}` {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1]))


def render(out_dir: str) -> str:
    manifest = json.load(open(os.path.join(out_dir, "v6_manifest.json"), encoding="utf-8"))
    stats = manifest.get("source_stats") or {}
    lines: list[str] = []
    lines.append("# Source-level filtering and rejection report")
    lines.append("")
    lines.append(f"- corpus: `{manifest.get('corpus_version')}` "
                 f"(schema `{manifest.get('schema_version')}`)")
    lines.append(f"- generated: `{manifest.get('generated_utc')}`")
    lines.append(f"- records: **{manifest.get('n_records')}** "
                 f"(train {manifest.get('n_train')} / val {manifest.get('n_val')})")
    lines.append(f"- rejected entries: {manifest.get('n_rejected')}")
    lines.append("")
    lines.append("Each source closes the identity")
    lines.append("`raw_units = malformed + filtered + rejected_total + accepted_in_corpus`.")
    lines.append("`rejected_total = rejected_adapter + rejected_build`; build-stage rejections")
    lines.append("(duplicate trajectory, duplicate provenance uid, lifecycle failure) are")
    lines.append("attributed back to the source that produced the record.")
    lines.append("")

    rows = []
    for name, st in stats.items():
        rows.append([
            name,
            st.get("accounting_basis", ""),
            st.get("raw_rows", ""),
            st.get("raw_units", ""),
            st.get("malformed", 0),
            st.get("filtered", 0),
            st.get("rejected_adapter", 0),
            st.get("rejected_build", 0),
            st.get("accepted_in_corpus", 0),
        ])
    lines.extend(_table(rows, ["source", "unit", "raw rows", "raw units", "malformed",
                               "filtered", "rejected (adapter)", "rejected (build)",
                               "accepted in corpus"]))
    lines.append("")

    for name, st in stats.items():
        lines.append(f"## {name}")
        lines.append("")
        lines.append(f"- dataset: `{st.get('dataset_id')}`")
        lines.append(f"- revision: `{st.get('revision')}`")
        lines.append(f"- licence: `{st.get('license')}` "
                     f"(decision `{st.get('license_status')}`)")
        lines.append(f"- adapter: `{st.get('adapter')}` → source type "
                     f"`{st.get('source_type')}`")
        lines.append(f"- input schema: {st.get('input_schema') or '—'}")
        lines.append(f"- accounting basis: {st.get('accounting_basis')} — "
                     f"{st.get('accounting_note') or ''}")
        lines.append("")
        lines.append("Inputs:")
        lines.append("")
        inp_rows = []
        for inp in st.get("inputs") or []:
            inp_rows.append([f"`{inp.get('path')}`",
                             inp.get("bytes") if inp.get("bytes") is not None else "—",
                             inp.get("rows") if inp.get("rows") is not None else "—",
                             f"`{(inp.get('sha256') or '—')[:16]}…`"
                             if inp.get("sha256") else "missing"])
        lines.extend(_table(inp_rows, ["file", "bytes", "rows", "sha256 (prefix)"]))
        lines.append("")
        lines.append(f"- raw rows / units: {st.get('raw_rows')} / {st.get('raw_units')}")
        if st.get("raw_user_turns") is not None:
            lines.append(f"- user turns: {st.get('raw_user_turns')}")
        lines.append(f"- malformed units / lines: {st.get('malformed')} / "
                     f"{st.get('malformed_lines')}")
        lines.append(f"- filtered units: {st.get('filtered')}"
                     + (f" — {_reasons(st.get('filter_reasons'))}"
                        if st.get("filter_reasons") else ""))
        lines.append(f"- rejected units (adapter): {st.get('rejected_adapter')}"
                     + (f" — {_reasons(st.get('reject_reasons'))}"
                        if st.get("reject_reasons") else ""))
        lines.append(f"- rejected units (build): {st.get('rejected_build')}")
        lines.append(f"- accepted by adapter / in corpus: "
                     f"{st.get('accepted_by_adapter')} / {st.get('accepted_in_corpus')}")
        if st.get("event_rejections"):
            lines.append(f"- event-level rejections (not units): "
                         f"{st.get('event_rejections')} — "
                         f"{_reasons(st.get('event_reject_reasons'))}")
        if st.get("duplicate_rejections_suppressed"):
            lines.append(f"- duplicate rejections suppressed: "
                         f"{st.get('duplicate_rejections_suppressed')} "
                         f"(V5 emits a record and a same-raw_id rejection for one segment)")
        lines.append("")
        lines.append("Filtering rules:")
        lines.append("")
        for rule in st.get("filtering_rules") or []:
            lines.append(f"- {rule}")
        lines.append("")

    lines.append("## Source totals vs corpus counter")
    lines.append("")
    lines.extend(_table([[k, v] for k, v in sorted((manifest.get("by_source") or {}).items())],
                        ["corpus `source` value", "records"]))
    lines.append("")
    lines.append(f"Sum: **{sum((manifest.get('by_source') or {}).values())}** "
                 f"(manifest `n_records` = {manifest.get('n_records')}).")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="build directory containing v6_manifest.json")
    args = ap.parse_args()
    text = render(args.out)
    path = os.path.join(args.out, "SOURCE_FILTERING_REPORT.md")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text + "\n")
    print(f"wrote {path} ({len(text)} chars)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
