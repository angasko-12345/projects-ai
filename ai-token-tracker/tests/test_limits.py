"""Per-account rolling/fixed limit windows (limits.py).

Synthetic fixtures only: events are built with model.normalize_event and
stored through db.insert_events in a temp-dir database (mirroring
tests/test_db.py). No real HOME, no network, frozen clocks. Timestamps in
the DB are canonical UTC ISO strings (model.py format); window timestamps
are compared after normalising datetime/str/float forms to that format.
"""

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from token_tracker import db, limits
from token_tracker.model import normalize_event

UTC = timezone.utc
NOW = datetime(2027, 1, 15, 8, 0, tzinfo=UTC)
BASE = datetime(2027, 1, 15, 8, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def norm_ts(value) -> str | None:
    """Normalise a datetime / ISO string / epoch value to canonical '...Z'."""
    if value is None:
        return None
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float)):
        dt = datetime.fromtimestamp(value, tz=UTC)
    elif isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=UTC)
    elif isinstance(value, str):
        text = value.strip()
        dt = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
    else:  # pragma: no cover - defensive for exotic timestamp types
        return str(value)
    return iso(dt.astimezone(UTC))


def getf(obj, name, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def collect_numbers(value, out=None):
    if out is None:
        out = set()
    if isinstance(value, bool):
        return out
    if isinstance(value, (int, float)):
        out.add(value)
    elif isinstance(value, dict):
        for item in value.values():
            collect_numbers(item, out)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            collect_numbers(item, out)
    else:
        try:
            collect_numbers(vars(value), out)
        except TypeError:
            pass
    return out


def run_due(usages, notified):
    """Call due_notifications and thread whatever state it returns/mutates."""
    result = limits.due_notifications(usages, notified)
    alerts, state = result, notified
    if (
        isinstance(result, tuple)
        and len(result) == 2
        and isinstance(result[1], (set, frozenset, dict, list))
    ):
        alerts, state = result
    elif isinstance(result, dict):
        for key in ("notifications", "alerts", "due"):
            if key in result:
                alerts = result[key]
                state = result.get("notified", notified)
                break
        else:
            alerts = [result]
    if alerts is None:
        alerts = []
    elif isinstance(alerts, dict):
        alerts = [alerts]
    elif isinstance(alerts, (str, bytes)):
        alerts = [alerts]
    else:
        alerts = list(alerts)
    return alerts, state


def make_anchor(kind="first_message", **over):
    fields = {"kind": kind, "weekday": 0, "day": 1, "hour": 0, "minute": 0}
    fields.update(over)
    return limits.Anchor(**fields)


def make_account(**over):
    fields = {
        "name": "work",
        "tool": "claude",
        "window": "5h",
        "match_path": None,
        "session_dir": None,
        "limit_tokens": 1000,
        "limit_messages": 10,
        "warn_percent": 80,
        "critical_percent": 95,
        "anchor": make_anchor(),
    }
    fields.update(over)
    return limits.Account(**fields)


class TempCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.conn = db.connect(self.root / "test.db")
        self.addCleanup(self.conn.close)
        self._seq = 0

    def new_conn(self, name):
        conn = db.connect(self.root / name)
        self.addCleanup(conn.close)
        return conn

    def add_event(
        self,
        conn,
        when,
        tokens=100,
        *,
        project="/work/projects/alpha",
        source="claude",
        requests=None,
        provider=None,
        model=None,
    ):
        self._seq += 1
        if provider is None:
            provider = "anthropic" if source == "claude" else "openai"
        if model is None:
            model = "claude-sonnet-4-5" if source == "claude" else "gpt-5-codex"
        raw = {} if requests is None else {"requests": requests}
        event = normalize_event(
            timestamp=iso(when),
            provider=provider,
            source=source,
            tool=source,
            model=model,
            project=project,
            input_tokens=tokens,
            exact=True,
            request_id=f"req-{self._seq}",
            raw_metadata=raw,
        )
        db.insert_events(conn, [event])
        return event


# ------------------------------------------------------------ rolling 5h


class RollingWindowTest(TempCase):
    def test_window_starts_at_first_event_and_resets_five_hours_later(self):
        self.add_event(self.conn, BASE, tokens=100)
        self.add_event(self.conn, BASE + HOUR, tokens=50)
        usage = limits.usage_in_window(self.conn, make_account(limit_messages=0), BASE + 2 * HOUR)
        self.assertEqual(norm_ts(usage.window_start), iso(BASE))
        self.assertEqual(norm_ts(usage.resets_at), iso(BASE + 5 * HOUR))
        self.assertEqual(usage.used_tokens, 150)
        self.assertEqual(usage.used_messages, 2)
        self.assertEqual(usage.events_total, 2)
        self.assertEqual(usage.state, "ok")
        self.assertAlmostEqual(usage.pct, 15.0)

    def test_event_exactly_at_window_end_belongs_to_next_window(self):
        self.add_event(self.conn, BASE, tokens=100)
        self.add_event(self.conn, BASE + 5 * HOUR, tokens=200)
        self.add_event(self.conn, BASE + 5 * HOUR + timedelta(minutes=30), tokens=50)
        usage = limits.usage_in_window(self.conn, make_account(), BASE + 6 * HOUR)
        self.assertEqual(norm_ts(usage.window_start), iso(BASE + 5 * HOUR))
        self.assertEqual(norm_ts(usage.resets_at), iso(BASE + 10 * HOUR))
        self.assertEqual(usage.used_tokens, 250)
        self.assertEqual(usage.events_total, 2)

    def test_gap_over_five_hours_starts_fresh_window(self):
        self.add_event(self.conn, BASE, tokens=100)
        self.add_event(self.conn, BASE + HOUR, tokens=100)
        self.add_event(self.conn, BASE + 8 * HOUR, tokens=300)
        usage = limits.usage_in_window(self.conn, make_account(), BASE + 9 * HOUR)
        self.assertEqual(norm_ts(usage.window_start), iso(BASE + 8 * HOUR))
        self.assertEqual(norm_ts(usage.resets_at), iso(BASE + 13 * HOUR))
        self.assertEqual(usage.used_tokens, 300)
        self.assertEqual(usage.events_total, 1)

    def test_now_beyond_last_window_end_is_idle(self):
        self.add_event(self.conn, BASE, tokens=100)
        self.add_event(self.conn, BASE + HOUR, tokens=100)
        usage = limits.usage_in_window(self.conn, make_account(), BASE + 7 * HOUR)
        self.assertEqual(usage.state, "idle")
        self.assertEqual(usage.used_tokens, 0)
        self.assertEqual(usage.used_messages, 0)
        self.assertEqual(usage.events_total, 0)
        self.assertIsNone(usage.resets_at)
        self.assertEqual(norm_ts(usage.window_start), iso(BASE + 5 * HOUR))
        self.assertIn(usage.pct, (None, 0, 0.0))

    def test_no_events_ever_is_no_data(self):
        usage = limits.usage_in_window(self.conn, make_account(), BASE)
        self.assertEqual(usage.state, "no-data")
        self.assertIsNone(usage.pct)
        self.assertIsNone(usage.token_pct)
        self.assertIsNone(usage.message_pct)
        self.assertEqual(usage.used_tokens, 0)
        self.assertEqual(usage.events_total, 0)
        self.assertIsNone(usage.window_start)
        self.assertIsNone(usage.resets_at)
        self.assertTrue(usage.limit_is_estimate)

    def test_active_window_without_limits_is_no_limit_with_real_usage(self):
        self.add_event(self.conn, BASE, tokens=123, requests=3)
        account = make_account(limit_tokens=0, limit_messages=0)
        usage = limits.usage_in_window(self.conn, account, BASE + HOUR)
        self.assertEqual(usage.state, "no-limit")
        self.assertEqual(usage.used_tokens, 123)
        self.assertEqual(usage.used_messages, 3)
        self.assertEqual(usage.events_total, 1)
        self.assertIsNone(usage.pct)
        self.assertEqual(norm_ts(usage.window_start), iso(BASE))
        self.assertEqual(norm_ts(usage.resets_at), iso(BASE + 5 * HOUR))

    def test_pct_at_limit_is_exhausted(self):
        self.add_event(self.conn, BASE, tokens=1000)
        usage = limits.usage_in_window(self.conn, make_account(), BASE + HOUR)
        self.assertAlmostEqual(usage.pct, 100.0)
        self.assertEqual(usage.state, "exhausted")

    def test_future_events_are_excluded_from_chain_and_sums(self):
        self.add_event(self.conn, BASE, tokens=100)
        self.add_event(self.conn, BASE + HOUR, tokens=100)
        self.add_event(self.conn, BASE + 10 * HOUR, tokens=99999, requests=99)
        usage = limits.usage_in_window(self.conn, make_account(), BASE + 2 * HOUR)
        self.assertEqual(norm_ts(usage.window_start), iso(BASE))
        self.assertEqual(norm_ts(usage.resets_at), iso(BASE + 5 * HOUR))
        self.assertEqual(usage.used_tokens, 200)
        self.assertEqual(usage.used_messages, 2)
        self.assertEqual(usage.events_total, 2)


# ------------------------------------------------------------ fixed windows


class FixedWindowTest(TempCase):
    def weekly_account(self):
        return make_account(
            window="weekly",
            limit_tokens=100000,
            limit_messages=100,
            anchor=make_anchor("fixed", weekday=0, day=1, hour=9, minute=0),
        )

    def test_weekly_anchor_monday_window_excludes_before_anchor(self):
        # 2024-01-01 is a Monday; anchor Mon 09:00 UTC, now is Wednesday.
        anchor = datetime(2024, 1, 1, 9, 0, tzinfo=UTC)
        self.add_event(self.conn, anchor - 2 * HOUR, tokens=999)
        self.add_event(self.conn, anchor - HOUR, tokens=999)
        self.add_event(self.conn, datetime(2024, 1, 2, 10, 0, tzinfo=UTC), tokens=100)
        self.add_event(self.conn, datetime(2024, 1, 3, 9, 0, tzinfo=UTC), tokens=50)
        now = datetime(2024, 1, 3, 12, 0, tzinfo=UTC)
        usage = limits.usage_in_window(self.conn, self.weekly_account(), now)
        self.assertEqual(norm_ts(usage.window_start), iso(anchor))
        self.assertEqual(norm_ts(usage.resets_at), iso(anchor + 7 * timedelta(days=1)))
        self.assertEqual(usage.used_tokens, 150)
        self.assertEqual(usage.events_total, 2)

    def test_weekly_now_exactly_at_anchor_starts_new_window(self):
        anchor = datetime(2024, 1, 1, 9, 0, tzinfo=UTC)
        nxt = anchor + 7 * timedelta(days=1)
        self.add_event(self.conn, anchor + HOUR, tokens=111)
        self.add_event(self.conn, nxt, tokens=222)
        usage = limits.usage_in_window(self.conn, self.weekly_account(), nxt)
        self.assertEqual(norm_ts(usage.window_start), iso(nxt))
        self.assertEqual(norm_ts(usage.resets_at), iso(nxt + 7 * timedelta(days=1)))
        self.assertEqual(usage.used_tokens, 222)
        self.assertEqual(usage.events_total, 1)

    def test_monthly_anchor_day_one(self):
        account = make_account(
            window="monthly",
            limit_tokens=100000,
            limit_messages=100,
            anchor=make_anchor("fixed", weekday=0, day=1, hour=9, minute=0),
        )
        self.add_event(self.conn, datetime(2024, 2, 15, 10, 0, tzinfo=UTC), tokens=999)
        self.add_event(self.conn, datetime(2024, 3, 1, 8, 0, tzinfo=UTC), tokens=999)
        self.add_event(self.conn, datetime(2024, 3, 2, 10, 0, tzinfo=UTC), tokens=100)
        self.add_event(self.conn, datetime(2024, 3, 15, 9, 0, tzinfo=UTC), tokens=50)
        now = datetime(2024, 3, 15, 12, 0, tzinfo=UTC)
        usage = limits.usage_in_window(self.conn, account, now)
        self.assertEqual(norm_ts(usage.window_start), iso(datetime(2024, 3, 1, 9, 0, tzinfo=UTC)))
        self.assertEqual(norm_ts(usage.resets_at), iso(datetime(2024, 4, 1, 9, 0, tzinfo=UTC)))
        self.assertEqual(usage.used_tokens, 150)
        self.assertEqual(usage.events_total, 2)

    def test_monthly_anchor_day_31_clamps_to_month_end(self):
        account = make_account(
            window="monthly",
            limit_tokens=100000,
            limit_messages=100,
            anchor=make_anchor("fixed", weekday=0, day=31, hour=9, minute=0),
        )
        self.add_event(self.conn, datetime(2024, 1, 30, 10, 0, tzinfo=UTC), tokens=999)
        self.add_event(self.conn, datetime(2024, 2, 1, 10, 0, tzinfo=UTC), tokens=100)
        self.add_event(self.conn, datetime(2024, 3, 1, 10, 0, tzinfo=UTC), tokens=25)
        # Mid-Feb: the Jan 31 window resets on the clamped Feb 29 (leap year).
        feb = limits.usage_in_window(self.conn, account, datetime(2024, 2, 15, 12, 0, tzinfo=UTC))
        self.assertEqual(norm_ts(feb.window_start), iso(datetime(2024, 1, 31, 9, 0, tzinfo=UTC)))
        self.assertEqual(norm_ts(feb.resets_at), iso(datetime(2024, 2, 29, 9, 0, tzinfo=UTC)))
        self.assertEqual(feb.used_tokens, 100)
        # Mid-March: the clamped Feb 29 start, resetting Mar 31 (unclamped).
        mar = limits.usage_in_window(self.conn, account, datetime(2024, 3, 15, 12, 0, tzinfo=UTC))
        self.assertEqual(norm_ts(mar.window_start), iso(datetime(2024, 2, 29, 9, 0, tzinfo=UTC)))
        self.assertEqual(norm_ts(mar.resets_at), iso(datetime(2024, 3, 31, 9, 0, tzinfo=UTC)))
        self.assertEqual(mar.used_tokens, 25)


# ------------------------------------------------- percentages and counting


class PercentAndCountingTest(TempCase):
    def test_combined_pct_takes_max_and_warns(self):
        account = make_account(limit_tokens=1000, limit_messages=10)
        self.add_event(self.conn, BASE, tokens=500, requests=9)
        usage = limits.usage_in_window(self.conn, account, BASE + HOUR)
        self.assertAlmostEqual(usage.token_pct, 50.0)
        self.assertAlmostEqual(usage.message_pct, 90.0)
        self.assertAlmostEqual(usage.pct, 90.0)
        self.assertEqual(usage.state, "warning")

    def test_messages_only_limit_ignores_tokens_for_pct(self):
        account = make_account(limit_tokens=0, limit_messages=10)
        self.add_event(self.conn, BASE, tokens=99999, requests=5)
        usage = limits.usage_in_window(self.conn, account, BASE + HOUR)
        self.assertIsNone(usage.token_pct)
        self.assertAlmostEqual(usage.message_pct, 50.0)
        self.assertAlmostEqual(usage.pct, 50.0)
        self.assertEqual(usage.state, "ok")
        self.assertEqual(usage.used_tokens, 99999)

    def test_tokens_only_limit_ignores_messages_for_pct(self):
        account = make_account(limit_tokens=1000, limit_messages=0)
        self.add_event(self.conn, BASE, tokens=250, requests=99)
        usage = limits.usage_in_window(self.conn, account, BASE + HOUR)
        self.assertAlmostEqual(usage.token_pct, 25.0)
        self.assertIsNone(usage.message_pct)
        self.assertAlmostEqual(usage.pct, 25.0)
        self.assertEqual(usage.state, "ok")
        self.assertEqual(usage.used_messages, 99)

    def test_message_count_uses_requests_and_excludes_outside_window(self):
        account = make_account(limit_tokens=100000, limit_messages=100)
        self.add_event(self.conn, BASE - 6 * HOUR, tokens=999, requests=40)
        self.add_event(self.conn, BASE, tokens=70, requests=7)
        self.add_event(self.conn, BASE + HOUR, tokens=10)
        usage = limits.usage_in_window(self.conn, account, BASE + 2 * HOUR)
        self.assertEqual(norm_ts(usage.window_start), iso(BASE))
        self.assertEqual(usage.used_tokens, 80)
        self.assertEqual(usage.used_messages, 8)  # 7 from requests + 1 plain event
        self.assertEqual(usage.events_total, 2)

    def test_corrupt_metadata_outside_window_is_never_parsed(self):
        account = make_account(limit_tokens=100000, limit_messages=100)
        corrupt = self.add_event(self.conn, BASE - 10 * HOUR, tokens=555, requests=50)
        self.conn.execute(
            "UPDATE events SET raw_metadata = ? WHERE id = ?", ("{not json", corrupt.id)
        )
        self.conn.commit()
        self.add_event(self.conn, BASE, tokens=100)
        self.add_event(self.conn, BASE + HOUR, tokens=50, requests=7)
        usage = limits.usage_in_window(self.conn, account, BASE + 2 * HOUR)
        self.assertEqual(usage.used_tokens, 150)
        self.assertEqual(usage.used_messages, 8)
        self.assertEqual(usage.events_total, 2)


# ---------------------------------------------------------------- path match


class PathMatchTest(TempCase):
    def test_path_matches_boundaries(self):
        match = "/home/u/work/projects"
        self.assertTrue(limits.path_matches("/home/u/work/projects/sub", match))
        self.assertTrue(limits.path_matches("/home/u/work/projects", match))
        self.assertTrue(limits.path_matches("/home/u/work/projects/", match + "/"))
        self.assertFalse(limits.path_matches("/home/u/work/projects-old/x", match))
        self.assertFalse(limits.path_matches("/home/u/work/projects", match + "/sub"))
        self.assertFalse(limits.path_matches("/home/u/work/project", match))

    def test_path_matches_windows_separators_and_case(self):
        self.assertTrue(limits.path_matches(r"C:\dev\proj", "c:/dev/proj"))
        self.assertTrue(limits.path_matches(r"c:\dev\proj\sub", "C:/dev/proj"))
        self.assertTrue(limits.path_matches("C:/dev/proj/sub", r"C:\dev\proj"))
        self.assertFalse(limits.path_matches(r"C:\dev\proj-old\x", "c:/dev/proj"))

    def test_path_matches_none_handling(self):
        self.assertFalse(limits.path_matches(None, "/work/projects"))
        self.assertFalse(limits.path_matches("", "/work/projects"))
        self.assertTrue(limits.path_matches("/anything", None))
        self.assertTrue(limits.path_matches(None, None))
        self.assertTrue(limits.path_matches("", None))

    def test_usage_in_window_honours_match_path(self):
        account = make_account(match_path="/work/projects", limit_tokens=100000)
        self.add_event(self.conn, BASE, tokens=900, project="/work/projects-old/a")
        self.add_event(
            self.conn, BASE + timedelta(minutes=10), tokens=100, project="/work/projects/alpha"
        )
        self.add_event(self.conn, BASE + timedelta(minutes=20), tokens=900, project="/elsewhere/b")
        self.add_event(
            self.conn, BASE + timedelta(minutes=30), tokens=100, project="/work/projects"
        )
        usage = limits.usage_in_window(self.conn, account, BASE + HOUR)
        self.assertEqual(norm_ts(usage.window_start), iso(BASE + timedelta(minutes=10)))
        self.assertEqual(usage.used_tokens, 200)
        self.assertEqual(usage.events_total, 2)


# ------------------------------------------------------------------- loading


def account_toml(
    name="acct",
    tool="claude",
    window="5h",
    limit_tokens=1000,
    limit_messages=10,
    warn=80,
    critical=95,
    extra="",
):
    return (
        "[[account]]\n"
        f'name = "{name}"\n'
        f'tool = "{tool}"\n'
        f'window = "{window}"\n'
        f"limit_tokens = {limit_tokens}\n"
        f"limit_messages = {limit_messages}\n"
        f"warn_percent = {warn}\n"
        f"critical_percent = {critical}\n"
        'match = { path = "/work/projects" }\n'
        'reset_anchor = "first_message"\n'
        f"{extra}"
    )


class LoadAccountsTest(TempCase):
    def write_accounts(self, text, name="accounts.toml"):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_missing_file_returns_empty_list(self):
        self.assertEqual(limits.load_accounts(self.root / "nope.toml"), [])

    def test_valid_toml_round_trips_all_fields(self):
        text = (
            "[[account]]\n"
            'name = "work-claude"\n'
            'tool = "claude"\n'
            'window = "5h"\n'
            "limit_tokens = 100000\n"
            "limit_messages = 100\n"
            "warn_percent = 80\n"
            "critical_percent = 95\n"
            'match = { path = "/work/projects", session_dir = "/srv/sessions/claude" }\n'
            'reset_anchor = "first_message"\n'
            "\n"
            "[[account]]\n"
            'name = "work-codex-weekly"\n'
            'tool = "codex"\n'
            'window = "weekly"\n'
            "limit_tokens = 500000\n"
            "limit_messages = 200\n"
            "warn_percent = 75\n"
            "critical_percent = 90\n"
            'match = { path = "/work/codex-projects", session_dir = "/srv/sessions/codex" }\n'
            'reset_anchor = { weekday = 0, time = "09:30" }\n'
        )
        accounts = limits.load_accounts(self.write_accounts(text))
        self.assertEqual(len(accounts), 2)
        by_name = {a.name: a for a in accounts}
        self.assertEqual(set(by_name), {"work-claude", "work-codex-weekly"})

        claude = by_name["work-claude"]
        self.assertIn("claude", str(claude.tool).lower())
        self.assertEqual(str(claude.window), "5h")
        self.assertEqual(claude.limit_tokens, 100000)
        self.assertEqual(claude.limit_messages, 100)
        self.assertEqual(claude.warn_percent, 80)
        self.assertEqual(claude.critical_percent, 95)
        self.assertEqual(str(claude.session_dir).replace("\\", "/"), "/srv/sessions/claude")
        self.assertEqual(str(claude.match_path).replace("\\", "/"), "/work/projects")
        self.assertEqual(claude.anchor.kind, "first_message")
        self.assertIsNone(claude.anchor.weekday)
        self.assertIsNone(claude.anchor.day)
        self.assertEqual(claude.anchor.hour, 0)
        self.assertEqual(claude.anchor.minute, 0)

        codex = by_name["work-codex-weekly"]
        self.assertIn("codex", str(codex.tool).lower())
        self.assertEqual(str(codex.window), "weekly")
        self.assertEqual(codex.limit_tokens, 500000)
        self.assertEqual(codex.limit_messages, 200)
        self.assertEqual(codex.warn_percent, 75)
        self.assertEqual(codex.critical_percent, 90)
        self.assertEqual(str(codex.session_dir).replace("\\", "/"), "/srv/sessions/codex")
        self.assertEqual(str(codex.match_path).replace("\\", "/"), "/work/codex-projects")
        self.assertEqual(codex.anchor.kind, "fixed")
        self.assertEqual(codex.anchor.weekday, 0)
        self.assertIsNone(codex.anchor.day)
        self.assertEqual(codex.anchor.hour, 9)
        self.assertEqual(codex.anchor.minute, 30)

    def test_malformed_toml_raises_limits_config_error(self):
        path = self.write_accounts('[[account]]\nname = "unterminated\n')
        with self.assertRaises(limits.LimitsConfigError):
            limits.load_accounts(path)

    def test_unknown_tool_error_names_valid_sources(self):
        path = self.write_accounts(account_toml(tool="bogus-tool"))
        with self.assertRaises(limits.LimitsConfigError) as ctx:
            limits.load_accounts(path)
        message = str(ctx.exception).lower()
        self.assertIn("bogus-tool", message)
        self.assertIn("claude", message)
        self.assertIn("codex", message)

    def test_duplicate_account_names_are_an_error(self):
        text = account_toml(name="dup") + "\n" + account_toml(name="dup", tool="codex")
        with self.assertRaises(limits.LimitsConfigError) as ctx:
            limits.load_accounts(self.write_accounts(text))
        self.assertIn("dup", str(ctx.exception))

    def test_unknown_keys_are_an_error(self):
        text = account_toml(extra="surprise_key = true\n")
        with self.assertRaises(limits.LimitsConfigError) as ctx:
            limits.load_accounts(self.write_accounts(text))
        self.assertIn("surprise_key", str(ctx.exception))

    def test_negative_limit_and_bad_thresholds_are_errors(self):
        cases = {
            "negative limit_tokens": account_toml(limit_tokens=-5),
            "negative limit_messages": account_toml(limit_messages=-1),
            "warn above critical": account_toml(warn=95, critical=80),
            "warn equal to critical": account_toml(warn=90, critical=90),
        }
        for label, text in cases.items():
            with self.subTest(label=label):
                with self.assertRaises(limits.LimitsConfigError):
                    limits.load_accounts(self.write_accounts(text, name="bad.toml"))

    def test_known_sources_include_claude_and_codex(self):
        sources = [str(s).lower() for s in limits.known_sources()]
        self.assertTrue(sources)
        self.assertTrue(any("claude" in s for s in sources), sources)
        self.assertTrue(any("codex" in s for s in sources), sources)

    def test_default_accounts_path_honours_env(self):
        custom = self.root / "elsewhere" / "my-accounts.toml"
        with mock.patch.dict(os.environ, {"AI_TOKEN_TRACKER_ACCOUNTS": str(custom)}):
            got = limits.default_accounts_path()
        self.assertEqual(str(got).replace("\\", "/"), str(custom).replace("\\", "/"))

    def test_default_accounts_path_without_env_names_an_accounts_file(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("AI_TOKEN_TRACKER_ACCOUNTS", None)
            got = limits.default_accounts_path()
        self.assertIn("account", Path(str(got)).name.lower())


# --------------------------------------------------------------- notifications


class DueNotificationsTest(TempCase):
    def usage_for(self, tokens, account=None, when=BASE, db_name="n.db"):
        conn = self.new_conn(db_name) if tokens is not None else self.conn
        if tokens is not None:
            self.add_event(conn, when, tokens=tokens)
        account = account or make_account()
        return limits.usage_in_window(conn, account, when + HOUR)

    def test_warning_fires_once_per_window(self):
        usage = self.usage_for(850)
        self.assertEqual(usage.state, "warning")
        alerts, notified = run_due([usage], set())
        self.assertEqual(len(alerts), 1, alerts)
        text = " ".join(str(a) for a in alerts).lower()
        self.assertTrue("work" in text or "warn" in text, text)
        alerts2, notified = run_due([usage], notified)
        self.assertEqual(alerts2, [])
        # A later window (new window_start) fires again.
        later = self.usage_for(850, when=BASE + 6 * HOUR, db_name="n2.db")
        self.assertNotEqual(norm_ts(later.window_start), norm_ts(usage.window_start))
        alerts3, _ = run_due([later], notified)
        self.assertEqual(len(alerts3), 1, alerts3)

    def test_jump_straight_to_critical_alerts_once_and_marks_warn_seen(self):
        critical = self.usage_for(970)
        self.assertEqual(critical.state, "critical")
        alerts, notified = run_due([critical], set())
        self.assertEqual(len(alerts), 1, alerts)
        self.assertIn("critical", " ".join(str(a) for a in alerts).lower())
        # Same critical usage does not fire again...
        alerts2, notified = run_due([critical], notified)
        self.assertEqual(alerts2, [])
        # ...and the warning level is already seen for this window, so a
        # warning-level reading in the same window stays silent too.
        warning = self.usage_for(850, db_name="n3.db")
        self.assertEqual(norm_ts(warning.window_start), norm_ts(critical.window_start))
        alerts3, _ = run_due([warning], notified)
        self.assertEqual(alerts3, [])

    def test_idle_no_limit_and_no_data_never_alert(self):
        self.add_event(self.conn, BASE, tokens=100)
        idle = limits.usage_in_window(self.conn, make_account(), BASE + 7 * HOUR)
        no_limit_acc = make_account(name="unlimited", limit_tokens=0, limit_messages=0)
        conn2 = self.new_conn("nl.db")
        self.add_event(conn2, BASE, tokens=5000)
        no_limit = limits.usage_in_window(conn2, no_limit_acc, BASE + HOUR)
        empty_conn = self.new_conn("empty.db")
        no_data = limits.usage_in_window(empty_conn, make_account(name="empty"), BASE)
        self.assertEqual(idle.state, "idle")
        self.assertEqual(no_limit.state, "no-limit")
        self.assertEqual(no_data.state, "no-data")
        alerts, _ = run_due([idle, no_limit, no_data], set())
        self.assertEqual(alerts, [])


# ------------------------------------------------------------- report / table


class ReportTest(TempCase):
    def test_usage_report_schema_and_account_fields(self):
        self.add_event(self.conn, BASE, tokens=850)
        account = make_account()
        usage = limits.usage_in_window(self.conn, account, BASE + HOUR)
        report = limits.usage_report(self.conn, [account], BASE + HOUR)
        self.assertTrue({"schema", "schema_version", "generated_at", "accounts"} <= set(report))
        self.assertTrue(report["schema"])
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(norm_ts(report["generated_at"]), iso(BASE + HOUR))
        self.assertEqual(len(report["accounts"]), 1)
        entry = report["accounts"][0]
        name = getf(entry, "account_name") or getf(entry, "name")
        self.assertEqual(name, "work")
        self.assertAlmostEqual(getf(entry, "pct"), usage.pct)
        self.assertEqual(getf(entry, "state"), "warning")
        self.assertIs(getf(entry, "limit_is_estimate"), True)

    def test_render_usage_table_contains_name_and_state(self):
        self.add_event(self.conn, BASE, tokens=850)
        usage = limits.usage_in_window(self.conn, make_account(), BASE + HOUR)
        text = limits.render_usage_table([usage])
        self.assertIn("work", text)
        self.assertIn("warning", text.lower())
        self.assertIn("85", text)

    def test_source_totals_respects_tool_and_match_path(self):
        self.add_event(self.conn, BASE, tokens=100, project="/work/projects/a")
        self.add_event(self.conn, BASE + HOUR, tokens=50, project="/work/projects/b")
        self.add_event(self.conn, BASE + 2 * HOUR, tokens=999, project="/elsewhere/c")
        self.add_event(self.conn, BASE, tokens=777, project="/work/projects/a", source="codex")
        everything = limits.source_totals(self.conn, "claude")
        self.assertIn(150 + 999, collect_numbers(everything))
        matched = limits.source_totals(self.conn, "claude", match_path="/work/projects")
        numbers = collect_numbers(matched)
        self.assertIn(150, numbers)
        self.assertNotIn(150 + 999, numbers)


if __name__ == "__main__":
    unittest.main()
