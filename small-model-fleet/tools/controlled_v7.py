"""CLI for the V7 controlled-demo authoring and review workflow.

This tool never runs a demonstration and never authors one. It validates
scenario specs, submissions and reviews, records them immutably, and exports the
accepted set for the V7 builder.

Examples:

    python tools/controlled_v7.py init
    python tools/controlled_v7.py scenario-add --file spec.json
    python tools/controlled_v7.py submit --file demo.json --actor alice
    python tools/controlled_v7.py review-template --demo-id d1 \
        --content-sha <sha> --reviewer-id bob --reviewer-identity "Bob R" --out r.json
    python tools/controlled_v7.py review --file r.json
    python tools/controlled_v7.py accept --demo-id d1
    python tools/controlled_v7.py coverage
    python tools/controlled_v7.py export
    python tools/controlled_v7.py verify --strict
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

smf_paths.configure_local_env()

import smf_controlled_v7 as C  # noqa: E402

DEFAULT_ROOT = os.path.join(ROOT, "data", "controlled_v7")
DEFAULT_BENCH = os.path.join(ROOT, "bench")


def _load(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _emit(obj: dict) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True))


def _store(args) -> C.ControlledStore:
    return C.ControlledStore(args.root, bench_dir=args.bench_dir)


def _fail(exc: C.ControlledError) -> int:
    _emit({"ok": False, "errors": exc.errors})
    return 2


def cmd_init(args) -> int:
    store = _store(args)
    _emit({"ok": True, "root": store.root, "created": store.init()})
    return 0


def cmd_scenario_add(args) -> int:
    store = _store(args)
    result = store.scenario_add(_load(args.file), actor=args.actor, at=args.at)
    _emit({"ok": True, **result})
    return 0


def cmd_scenario_list(args) -> int:
    store = _store(args)
    rows = store.scenarios()
    _emit({
        "ok": True,
        "count": len(rows),
        "scenarios": [
            {
                "spec_id": row["spec"].get("spec_id"),
                "title": row["spec"].get("title"),
                "primary_behavior": row["spec"].get("primary_behavior"),
                "scenario_family": row["spec"].get("scenario_family"),
                "priority": row["spec"].get("priority"),
                "sha256": row["sha256"],
            }
            for row in rows
        ],
    })
    return 0


def cmd_submit(args) -> int:
    store = _store(args)
    envelope = store.submit(_load(args.file), actor=args.actor, at=args.at)
    _emit({"ok": True, "content_sha256": envelope["content_sha256"],
           "demo_id": envelope["demo_id"],
           "demo_revision": envelope["demo_revision"]})
    return 0


def cmd_review_template(args) -> int:
    template = {
        "review_id": args.review_id,
        "schema_version": C.REVIEW_SCHEMA_VERSION,
        "demo_id": args.demo_id,
        "content_sha256": args.content_sha,
        "reviewer_id": args.reviewer_id,
        "reviewer_identity": args.reviewer_identity,
        "reviewer_role": "human",
        "decision": "approve",
        "reviewed_at": args.at or "",
        "comments": "",
        "attestation": "",
        "checklist": {key: False for key in C.REVIEW_CHECKLIST},
        "evidence": [],
        "supersedes_review_id": None,
    }
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(template, fh, ensure_ascii=False, indent=1, sort_keys=True)
            fh.write("\n")
        _emit({"ok": True, "out": os.path.abspath(args.out)})
    else:
        _emit({"ok": True, "template": template})
    return 0


def cmd_review(args) -> int:
    store = _store(args)
    review = store.review_add(_load(args.file), at=args.at)
    _emit({"ok": True, "review_id": review["review_id"],
           "decision": review["decision"],
           "review_sha256": review["review_sha256"]})
    return 0


def cmd_accept(args) -> int:
    store = _store(args)
    envelope = store.accept(args.demo_id, actor=args.actor, at=args.at)
    _emit({"ok": True, "demo_id": envelope["demo_id"],
           "demo_revision": envelope["demo_revision"],
           "reviewers": envelope["reviewers"]})
    return 0


def cmd_reject(args) -> int:
    store = _store(args)
    envelope = store.reject(args.demo_id, args.reason, actor=args.actor, at=args.at)
    _emit({"ok": True, "demo_id": envelope["demo_id"],
           "content_sha256": envelope["content_sha256"],
           "reason": envelope["reason"]})
    return 0


def cmd_status(args) -> int:
    store = _store(args)
    _emit({"ok": True, **store.status()})
    return 0


def cmd_coverage(args) -> int:
    store = _store(args)
    _emit({"ok": True, **store.coverage(at=args.at)})
    return 0


def cmd_export(args) -> int:
    store = _store(args)
    manifest = store.export(out_dir=args.out, at=args.at)
    _emit({"ok": True, **manifest})
    return 0


def cmd_verify(args) -> int:
    store = _store(args)
    report = store.verify(strict=args.strict)
    _emit(report)
    return 0 if report["ok"] else 1


def cmd_audit(args) -> int:
    store = _store(args)
    if args.verify:
        report = store.audit_verify()
        _emit({"ok": report["ok"], **report})
        return 0 if report["ok"] else 1
    entries = store.audit_entries()
    _emit({"ok": True, "count": len(entries), "entries": entries})
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=DEFAULT_ROOT)
    ap.add_argument("--bench-dir", default=DEFAULT_BENCH)
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="create the authoring store")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("scenario-add", help="validate and store a scenario spec")
    p.add_argument("--file", required=True)
    p.add_argument("--actor", default="author")
    p.add_argument("--at", default=None)
    p.set_defaults(func=cmd_scenario_add)

    p = sub.add_parser("scenario-list", help="list scenario specs")
    p.set_defaults(func=cmd_scenario_list)

    p = sub.add_parser("submit", help="validate and store a human-authored demo")
    p.add_argument("--file", required=True)
    p.add_argument("--actor", default="author")
    p.add_argument("--at", default=None)
    p.set_defaults(func=cmd_submit)

    p = sub.add_parser("review-template", help="write an empty review record")
    p.add_argument("--demo-id", required=True)
    p.add_argument("--content-sha", required=True)
    p.add_argument("--review-id", required=True)
    p.add_argument("--reviewer-id", required=True)
    p.add_argument("--reviewer-identity", required=True)
    p.add_argument("--at", default=None)
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_review_template)

    p = sub.add_parser("review", help="validate and store a review record")
    p.add_argument("--file", required=True)
    p.add_argument("--at", default=None)
    p.set_defaults(func=cmd_review)

    p = sub.add_parser("accept", help="accept a demo with two independent approvals")
    p.add_argument("--demo-id", required=True)
    p.add_argument("--actor", default="system")
    p.add_argument("--at", default=None)
    p.set_defaults(func=cmd_accept)

    p = sub.add_parser("reject", help="preserve a rejection of the latest submission")
    p.add_argument("--demo-id", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument("--actor", default="system")
    p.add_argument("--at", default=None)
    p.set_defaults(func=cmd_reject)

    p = sub.add_parser("status", help="per-demo workflow state")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("coverage", help="pilot and V7 floor coverage")
    p.add_argument("--at", default=None)
    p.set_defaults(func=cmd_coverage)

    p = sub.add_parser("export", help="write builder input and reports")
    p.add_argument("--out", default=None)
    p.add_argument("--at", default=None)
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("verify", help="re-validate the whole store")
    p.add_argument("--strict", action="store_true")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("audit", help="list or verify the audit log")
    p.add_argument("--verify", action="store_true")
    p.set_defaults(func=cmd_audit)
    return ap


def main() -> int:
    args = build_parser().parse_args()
    try:
        return args.func(args)
    except C.ControlledError as exc:
        return _fail(exc)
    except FileNotFoundError as exc:
        _emit({"ok": False, "errors": [f"file_not_found:{exc.filename}"]})
        return 2


if __name__ == "__main__":
    sys.exit(main())
