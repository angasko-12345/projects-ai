"""Headless command line entry points. No PySide6 import on this path.

python -m token_tracker headroom            # short table
python -m token_tracker headroom --json     # schema documented in README
python -m token_tracker usage [--json]      # configured-account window usage
python -m token_tracker handoff --account NAME | --source TOOL
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import db as tracker_db
from . import handoff, limits

COMMANDS = ("headroom", "usage", "handoff")


def _positive_float(text: str) -> float:
    value = float(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be > 0")
    return value


def _positive_int(text: str) -> int:
    value = int(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be > 0")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m token_tracker")
    sub = parser.add_subparsers(dest="command", required=True)
    h = sub.add_parser(
        "headroom",
        help="remaining usage-limit headroom per provider, from local credential-free sources",
        description="Remaining usage-limit headroom per provider. Reads Codex rollout rate_limits, "
        "the opt-in Claude status line ledger, and OpenRouter /api/v1/key only when "
        "OPENROUTER_API_KEY is already set. Missing or old data is marked, never filled in.",
    )
    h.add_argument("--json", action="store_true", help="print the versioned JSON document")
    h.add_argument("--out", type=Path, help="also write the JSON document to this file (atomic)")
    h.add_argument("--offline", action="store_true", help="skip network sources (OpenRouter)")
    h.add_argument("--codex-dir", type=Path, help="Codex sessions dir (default: auto-detect)")
    h.add_argument(
        "--claude-file", type=Path, help="Claude status line ledger (default: see README)"
    )
    h.add_argument(
        "--stale-after",
        type=_positive_float,
        metavar="SECONDS",
        help="mark readings older than this stale (default: a quarter of the window, max 6h)",
    )
    h.add_argument(
        "--max-codex-files",
        type=_positive_int,
        default=None,
        metavar="N",
        help="newest rollout files to scan (default: 40)",
    )

    u = sub.add_parser(
        "usage",
        help="usage against configured account limits (accounts.toml)",
        description="Usage in the current window for each account in accounts.toml. "
        "Limits are the user's own estimates, never provider-official. "
        "Missing data is marked no-data, never shown as 0%.",
    )
    u.add_argument("--json", action="store_true", help="print the versioned JSON document")
    u.add_argument(
        "--accounts", type=Path, help="accounts.toml (default: see limits.default_accounts_path)"
    )
    u.add_argument("--db", type=Path, help="tracker database (default: configured location)")

    hf = sub.add_parser(
        "handoff",
        help="write a markdown handoff brief from the newest local session",
        description="Build a handoff brief for the newest session of an account's "
        "tool or a bare source, and write it to a markdown file.",
    )
    target_group = hf.add_mutually_exclusive_group(required=True)
    target_group.add_argument("--account", metavar="NAME", help="configured account name")
    target_group.add_argument(
        "--source", metavar="TOOL", help="source/tool name (see limits.known_sources)"
    )
    hf.add_argument("--path", type=Path, help="project path filter (only valid with --source)")
    hf.add_argument(
        "--session-dir", type=Path, help="session directory or file (default: auto-detect)"
    )
    hf.add_argument(
        "--accounts", type=Path, help="accounts.toml (default: see limits.default_accounts_path)"
    )
    hf.add_argument("--db", type=Path, help="tracker database (default: configured location)")
    hf.add_argument("--out", type=Path, help="output markdown file (default: ./handoff-<date>.md)")
    return parser


def _open_db(db_path: Path | str | None) -> sqlite3.Connection:
    """Open the tracker DB for a read-only report.

    An existing file goes through the db module's connect helper (schema
    init + migrations). A missing file opens an in-memory database with a
    fresh schema instead, so usage reports no-data rather than creating
    files on disk or crashing.
    """
    path = Path(db_path) if db_path is not None else tracker_db.default_db_path()
    if path.is_file():
        return tracker_db.connect(path)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(tracker_db.SCHEMA_SQL)
    conn.commit()
    return conn


def cmd_headroom(args: argparse.Namespace, stdout) -> int:
    from . import headroom

    kwargs = {}
    if args.max_codex_files:
        kwargs["max_codex_files"] = args.max_codex_files
    report = headroom.build_report(
        codex_root=args.codex_dir,
        claude_file=args.claude_file,
        offline=args.offline,
        stale_after=args.stale_after,
        **kwargs,
    )
    if args.out:
        headroom.write_json_atomic(report, args.out)
    if args.json:
        stdout.write(json.dumps(report, indent=2) + "\n")
    else:
        stdout.write(headroom.render_table(report))
    return 0


def cmd_usage(args: argparse.Namespace, stdout) -> int:
    try:
        accounts = limits.load_accounts(getattr(args, "accounts", None))
    except limits.LimitsConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    now = datetime.now(timezone.utc)
    conn = _open_db(getattr(args, "db", None))
    try:
        if getattr(args, "json", False):
            stdout.write(json.dumps(limits.usage_report(conn, accounts, now), indent=2) + "\n")
        else:
            usages = [limits.usage_in_window(conn, account, now) for account in accounts]
            stdout.write(limits.render_usage_table(usages))
    finally:
        conn.close()
    return 0


def cmd_handoff(args: argparse.Namespace, stdout) -> int:
    if getattr(args, "account", None) and getattr(args, "path", None):
        build_parser().error("--path is only valid with --source")
    try:
        accounts = limits.load_accounts(getattr(args, "accounts", None))
        target = handoff.resolve_target(
            accounts,
            account_name=getattr(args, "account", None),
            source=getattr(args, "source", None),
            match_path=str(args.path) if getattr(args, "path", None) else None,
            session_dir=str(args.session_dir) if getattr(args, "session_dir", None) else None,
        )
    except (limits.LimitsConfigError, handoff.HandoffError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    now = datetime.now(timezone.utc)
    conn = _open_db(getattr(args, "db", None))
    try:
        try:
            text = handoff.build_handoff_text(conn, target, now)
        except handoff.HandoffError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    finally:
        conn.close()
    out = getattr(args, "out", None) or Path.cwd() / handoff.default_handoff_filename(now)
    handoff.write_handoff_atomic(out, text)
    stdout.write(str(out) + "\n")
    return 0


def main(argv: list[str] | None = None, stdout=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "handoff" and getattr(args, "account", None) and getattr(args, "path", None):
        parser.error("--path is only valid with --source")
    out = stdout if stdout is not None else sys.stdout
    if args.command == "headroom":
        return cmd_headroom(args, out)
    if args.command == "usage":
        return cmd_usage(args, out)
    if args.command == "handoff":
        return cmd_handoff(args, out)
    return 2  # unreachable: argparse rejects unknown commands


if __name__ == "__main__":
    sys.exit(main())
