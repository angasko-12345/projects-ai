"""User-configured usage limits: accounts.toml parsing and window accounting.

Accounts are the user's own estimates of provider limits (see README/spec for
issue #13). They live in ``accounts.toml`` next to the tracker data. This
module is headless: it never imports PySide6, and the collectors module is
only imported lazily inside :func:`known_sources` to avoid import cycles.

No-estimation policy notes:

* ``used_*`` values are sums of provider-reported events already stored in
  the tracker DB. Nothing is estimated from scratch.
* A missing window is ``no-data`` with ``pct=None`` (shown as ``-``), never a
  fabricated 0%. The only 0.0 percentages are for an ``idle`` rolling window
  (the previous window expired before ``now``, so the fresh window is known
  to be empty) and for an active window whose sums are genuinely zero.
* ``limit_is_estimate`` is always ``True``: limits come from the user's
  config file, not from a provider, so they are labelled as estimates in
  every report. The usage numbers themselves are exact sums of stored
  events; it is the limit denominator that is an estimate.
"""

from __future__ import annotations

import calendar
import json
import math
import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    import tomllib
except ImportError:  # Python 3.10 floor: tomli is the backport (pyproject dep).
    import tomli as tomllib  # type: ignore[no-redef]

from .model import parse_timestamp

_WINDOWS = ("5h", "weekly", "monthly")
_WINDOW_DURATIONS = {
    "5h": timedelta(hours=5),
    "weekly": timedelta(days=7),
    "monthly": timedelta(days=30),
}
_ACCOUNT_KEYS = {
    "name",
    "tool",
    "window",
    "match",
    "limit_tokens",
    "limit_messages",
    "warn_percent",
    "critical_percent",
    "reset_anchor",
}
_MATCH_KEYS = {"path", "session_dir"}
_WEEKDAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
_TIME_RE = re.compile(r"^(\d{1,2}):(\d{1,2})$")


class LimitsConfigError(ValueError):
    """The accounts.toml configuration is malformed or inconsistent."""


@dataclass(frozen=True)
class Anchor:
    """Where a fixed window starts. ``kind="first_message"`` is rolling."""

    kind: str  # "first_message" | "fixed"
    weekday: int | None = None  # Mon=0 .. Sun=6, weekly windows only
    day: int | None = None  # 1..31, monthly windows only
    hour: int = 0
    minute: int = 0


@dataclass(frozen=True)
class Account:
    """One configured limit: a tool source, a window, and optional limits."""

    name: str
    tool: str
    window: str
    match_path: str | None = None
    session_dir: str | None = None
    limit_tokens: int = 0
    limit_messages: int = 0
    warn_percent: float = 80.0
    critical_percent: float = 95.0
    anchor: Anchor = Anchor(kind="first_message")


@dataclass(frozen=True)
class WindowUsage:
    """Usage of one account in its current window, as of ``now``."""

    account_name: str
    tool: str
    window: str
    state: str
    window_start: str | None
    resets_at: str | None
    used_tokens: int
    used_messages: int
    limit_tokens: int
    limit_messages: int
    token_pct: float | None
    message_pct: float | None
    pct: float | None
    warn_percent: float
    critical_percent: float
    events_total: int  # rows inside the current window (0 for idle/no-data)
    limit_is_estimate: bool = True


# ------------------------------------------------------------- sources/config


def known_sources() -> list[str]:
    """Registry source names in REGISTRY order. Imported lazily: collectors
    imports this package's db/model, and limits is imported by handoff/cli
    paths that must stay importable without the collector scan machinery."""
    from . import collectors

    return [entry.source for entry in collectors.REGISTRY]


def default_accounts_path() -> Path:
    env = os.environ.get("AI_TOKEN_TRACKER_ACCOUNTS")
    if env:
        return Path(env)
    return Path.home() / ".ai-token-tracker" / "accounts.toml"


def _fail(message: str) -> None:
    raise LimitsConfigError(message)


def _req_nonempty_str(value: object, field_name: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail(f"{label}: {field_name} is required and must be a non-empty string")
    return value.strip()


def _parse_limit(value: object, field_name: str, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _fail(f"{label}: {field_name} must be an integer, got {value!r}")
    if value < 0:
        _fail(f"{label}: {field_name} must be >= 0, got {value}")
    return int(value)


def _parse_percent(value: object, field_name: str, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail(f"{label}: {field_name} must be a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        _fail(f"{label}: {field_name} must be finite, got {value!r}")
    return number


def _parse_time(value: object, label: str) -> tuple[int, int]:
    if not isinstance(value, str):
        _fail(f'{label}: reset_anchor.time must be a "HH:MM" string, got {value!r}')
    match = _TIME_RE.match(value.strip())
    if not match:
        _fail(f'{label}: reset_anchor.time must be "HH:MM", got {value!r}')
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        _fail(f"{label}: reset_anchor.time is out of range: {value!r}")
    return hour, minute


def _parse_weekday(value: object, label: str) -> int:
    if isinstance(value, bool):
        _fail(f'{label}: reset_anchor.weekday must be 0-6 or "mon".."sun", got {value!r}')
    if isinstance(value, int):
        if 0 <= value <= 6:
            return int(value)
        _fail(f"{label}: reset_anchor.weekday must be 0-6, got {value}")
    if isinstance(value, str):
        token = value.strip().lower()
        if token in _WEEKDAYS:
            return _WEEKDAYS[token]
        _fail(f'{label}: reset_anchor.weekday must be 0-6 or "mon".."sun", got {value!r}')
    _fail(f'{label}: reset_anchor.weekday must be 0-6 or "mon".."sun", got {value!r}')
    raise AssertionError("unreachable")  # pragma: no cover


def _parse_anchor(value: object, window: str, label: str) -> Anchor:
    if isinstance(value, str):
        if value == "first_message":
            return Anchor(kind="first_message")
        _fail(
            f'{label}: reset_anchor string must be "first_message", got {value!r} '
            "(use a table for a fixed anchor)"
        )
    if not isinstance(value, dict):
        _fail(f'{label}: reset_anchor must be "first_message" or a table, got {value!r}')
    # Table form: a fixed anchor.
    if window == "5h":
        _fail(f"{label}: fixed reset_anchor is not allowed for the 5h window")
    allowed = {"weekday", "time"} if window == "weekly" else {"day", "time"}
    unknown = sorted(set(value) - allowed)
    if unknown:
        _fail(
            f"{label}: reset_anchor for the {window} window allows only "
            f"{sorted(allowed)} keys, got unknown key(s): {', '.join(unknown)}"
        )
    hour = minute = 0
    if "time" in value:
        hour, minute = _parse_time(value["time"], label)
    if window == "weekly":
        weekday = _parse_weekday(value["weekday"], label) if "weekday" in value else 0
        return Anchor(kind="fixed", weekday=weekday, day=None, hour=hour, minute=minute)
    # monthly
    if "day" in value:
        day_value = value["day"]
        if isinstance(day_value, bool) or not isinstance(day_value, int):
            _fail(f"{label}: reset_anchor.day must be an integer 1-31, got {day_value!r}")
        if not 1 <= day_value <= 31:
            _fail(f"{label}: reset_anchor.day must be 1-31, got {day_value}")
        day = int(day_value)
    else:
        day = 1
    return Anchor(kind="fixed", weekday=None, day=day, hour=hour, minute=minute)


def load_accounts(path: Path | str | None = None) -> list[Account]:
    """Parse accounts.toml. Missing file -> []. Malformed -> LimitsConfigError."""
    accounts_path = Path(path) if path is not None else default_accounts_path()
    if not accounts_path.exists():
        return []
    try:
        with accounts_path.open("rb") as handle:
            data = tomllib.load(handle)
    except Exception as exc:  # TOMLDecodeError, OSError, decode errors
        raise LimitsConfigError(str(exc)) from exc
    if not isinstance(data, dict):
        _fail("accounts file: root must be a TOML table")
    unknown_root = sorted(set(data) - {"account"})
    if unknown_root:
        _fail(
            "accounts file: only the `account` key is allowed at the top level, "
            f"got unknown key(s): {', '.join(unknown_root)}"
        )
    raw_accounts = data.get("account", [])
    if not isinstance(raw_accounts, list):
        _fail("accounts file: `account` must be a list of tables")

    valid_sources = known_sources()
    accounts: list[Account] = []
    seen_names: set[str] = set()
    for index, raw in enumerate(raw_accounts):
        label = f"account #{index + 1}"
        if not isinstance(raw, dict):
            _fail(f"{label}: expected a table, got {type(raw).__name__}")
        unknown = sorted(set(raw) - _ACCOUNT_KEYS)
        if unknown:
            _fail(f"{label}: unknown key(s): {', '.join(unknown)}")
        name = _req_nonempty_str(raw.get("name"), "name", label)
        label = f"account {name!r}"
        if name in seen_names:
            _fail(f"{label}: duplicate account name {name!r}")
        seen_names.add(name)
        tool = _req_nonempty_str(raw.get("tool"), "tool", label)
        if tool not in valid_sources:
            _fail(f"{label}: unknown tool {tool!r}; valid tools: {', '.join(valid_sources)}")
        window_value = raw.get("window", "5h")
        if not isinstance(window_value, str) or window_value not in _WINDOWS:
            _fail(f"{label}: window must be one of {', '.join(_WINDOWS)}, got {window_value!r}")
        window = window_value

        limit_tokens = 0
        if "limit_tokens" in raw:
            limit_tokens = _parse_limit(raw["limit_tokens"], "limit_tokens", label)
        limit_messages = 0
        if "limit_messages" in raw:
            limit_messages = _parse_limit(raw["limit_messages"], "limit_messages", label)

        warn_percent = 80.0
        if "warn_percent" in raw:
            warn_percent = _parse_percent(raw["warn_percent"], "warn_percent", label)
        critical_percent = 95.0
        if "critical_percent" in raw:
            critical_percent = _parse_percent(raw["critical_percent"], "critical_percent", label)
        if not (0 < warn_percent < critical_percent <= 100):
            _fail(
                f"{label}: percents must satisfy 0 < warn_percent < critical_percent <= 100, "
                f"got warn_percent={warn_percent} critical_percent={critical_percent}"
            )

        match_path: str | None = None
        session_dir: str | None = None
        if "match" in raw:
            match_table = raw["match"]
            if not isinstance(match_table, dict):
                _fail(f"{label}: match must be a table, got {type(match_table).__name__}")
            unknown_match = sorted(set(match_table) - _MATCH_KEYS)
            if unknown_match:
                _fail(
                    f"{label}: match allows only path/session_dir keys, "
                    f"got unknown key(s): {', '.join(unknown_match)}"
                )
            for key in ("path", "session_dir"):
                if key not in match_table:
                    continue
                value = match_table[key]
                if not isinstance(value, str):
                    _fail(f"{label}: match.{key} must be a string, got {value!r}")
                cleaned = value.strip() or None
                if key == "path":
                    match_path = cleaned
                else:
                    session_dir = cleaned

        anchor = Anchor(kind="first_message")
        if "reset_anchor" in raw:
            anchor = _parse_anchor(raw["reset_anchor"], window, label)

        accounts.append(
            Account(
                name=name,
                tool=tool,
                window=window,
                match_path=match_path,
                session_dir=session_dir,
                limit_tokens=limit_tokens,
                limit_messages=limit_messages,
                warn_percent=warn_percent,
                critical_percent=critical_percent,
                anchor=anchor,
            )
        )
    return accounts


# --------------------------------------------------------------- path matching


def _normalize_path(value: object) -> str:
    return str(value).replace("\\", "/").casefold().rstrip("/")


def path_matches(project: str | None, match_path: str | None) -> bool:
    """Segment-boundary prefix match: ``.../projects`` must not match
    ``.../projects-old``. A match of None/empty matches everything; a missing
    project only matches when there is no match filter."""
    if match_path is None or (isinstance(match_path, str) and not match_path):
        return True
    if project is None or (isinstance(project, str) and not project):
        return False
    match_norm = _normalize_path(match_path)
    if not match_norm:
        return True
    project_norm = _normalize_path(project)
    if not project_norm:
        return False
    return project_norm == match_norm or project_norm.startswith(match_norm + "/")


# --------------------------------------------------------------- time helpers


def _normalize_now(value: object) -> datetime:
    """An aware UTC datetime from a datetime, ISO string, or epoch value."""
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, datetime):
        dt = value
    else:
        parsed = _parse_timestamp_dt(value)
        if parsed is None:
            raise ValueError(f"invalid timestamp: {value!r}")
        return parsed
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


normalize_now = _normalize_now


def _parse_timestamp_dt(value: object) -> datetime | None:
    """Parse via model.parse_timestamp (naive = UTC), back to an aware dt."""
    try:
        canonical = parse_timestamp(value)  # type: ignore[arg-type]
    except Exception:
        return None
    try:
        dt = datetime.fromisoformat(
            canonical[:-1] + "+00:00" if canonical.endswith("Z") else canonical
        )
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _iso(dt: datetime) -> str:
    return parse_timestamp(dt.astimezone(timezone.utc))


# --------------------------------------------------------------- DB access


def _fetch_rows(
    conn: sqlite3.Connection, source: str, match_path: str | None, now: datetime
) -> list[tuple[datetime, int, object]]:
    """(timestamp, total_tokens, raw_metadata) for matching events up to now."""
    try:
        rows = conn.execute(
            "SELECT timestamp,total_tokens,project,raw_metadata FROM events "
            "WHERE source=? ORDER BY timestamp ASC, id ASC",
            (source,),
        ).fetchall()
    except sqlite3.Error:
        return []
    fetched: list[tuple[datetime, int, object]] = []
    for row in rows:
        ts = _parse_timestamp_dt(row[0])
        if ts is None or ts > now:
            continue
        if not path_matches(row[2], match_path):
            continue
        total = row[1]
        if total is None:
            tokens = 0
        else:
            try:
                tokens = int(total)
            except (TypeError, ValueError):
                tokens = 0
        fetched.append((ts, tokens, row[3]))
    # The SQL order is lexicographic on the stored strings; re-sort on the
    # parsed instants (stable, so equal timestamps keep id order) for the
    # rolling-window chain below.
    fetched.sort(key=lambda item: item[0])
    return fetched


def _count(raw: object) -> int:
    """Request count for one event: raw_metadata `requests` if int > 0 else 1."""
    requests: object = None
    if isinstance(raw, dict):
        requests = raw.get("requests")
    elif isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return 1
        if isinstance(parsed, dict):
            requests = parsed.get("requests")
        else:
            return 1
    else:
        return 1
    if isinstance(requests, bool):
        return 1
    if isinstance(requests, int) and requests > 0:
        return int(requests)
    return 1


_count_messages = _count


def _clamped_datetime(year: int, month: int, day: int, hour: int, minute: int) -> datetime:
    last_day = calendar.monthrange(year, month)[1]
    return datetime(year, month, min(day, last_day), hour, minute, tzinfo=timezone.utc)


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    total = (year * 12 + (month - 1)) + delta
    new_year, month_index = divmod(total, 12)
    return new_year, month_index + 1


def _fixed_bounds(account: Account, now: datetime) -> tuple[datetime, datetime]:
    anchor = account.anchor
    hour = int(anchor.hour or 0)
    minute = int(anchor.minute or 0)
    if account.window == "weekly":
        weekday = anchor.weekday if anchor.weekday is not None else 0
        days_back = (now.weekday() - int(weekday)) % 7
        start_date = now.date() - timedelta(days=days_back)
        start = datetime(
            start_date.year, start_date.month, start_date.day, hour, minute, tzinfo=timezone.utc
        )
        if start > now:
            start -= timedelta(days=7)
        return start, start + timedelta(days=7)
    # monthly
    day = anchor.day if anchor.day is not None else 1
    start = _clamped_datetime(now.year, now.month, int(day), hour, minute)
    if start > now:
        prev_year, prev_month = _shift_month(now.year, now.month, -1)
        start = _clamped_datetime(prev_year, prev_month, int(day), hour, minute)
    next_year, next_month = _shift_month(start.year, start.month, 1)
    resets = _clamped_datetime(next_year, next_month, int(day), hour, minute)
    return start, resets


def usage_in_window(conn: sqlite3.Connection, account: Account, now: object) -> WindowUsage:
    """Current-window usage for one account.

    Rolling (``first_message``) windows chain from event timestamps only:
    the first matching event starts a window, and the first event at or
    after a window's end starts the next window at that event. Fixed
    windows are anchored to the configured weekday/day + time in UTC and
    are always active (the current anchored window always exists).

    ``events_total`` counts rows inside the current window
    ``[window_start, resets_at)`` for active/no-limit states, and is 0 for
    idle and no-data windows. The ever-count of all rows (up to ``now``) is
    kept internally only for no-data precedence.
    """
    now_dt = _normalize_now(now)
    rows = _fetch_rows(conn, account.tool, account.match_path, now_dt)
    events_ever = len(rows)
    duration = _WINDOW_DURATIONS.get(account.window, timedelta(hours=5))
    is_fixed = account.anchor.kind == "fixed" and account.window in ("weekly", "monthly")

    window_start_dt: datetime | None = None
    resets_dt: datetime | None = None
    rolling_idle = False
    if is_fixed:
        window_start_dt, resets_dt = _fixed_bounds(account, now_dt)
    elif rows:
        start = rows[0][0]
        end = start + duration
        for ts, _tokens, _raw in rows[1:]:
            if ts >= end:
                start = ts
                end = start + duration
        window_start_dt = start
        resets_dt = end
        rolling_idle = now_dt >= end

    warn = float(account.warn_percent)
    critical = float(account.critical_percent)
    limit_tokens = int(account.limit_tokens)
    limit_messages = int(account.limit_messages)

    if events_ever == 0:
        # Missing window is absent, never 0% (AGENTS.md headroom rules).
        return WindowUsage(
            account_name=account.name,
            tool=account.tool,
            window=account.window,
            state="no-data",
            window_start=_iso(window_start_dt) if (is_fixed and window_start_dt) else None,
            resets_at=_iso(resets_dt) if (is_fixed and resets_dt) else None,
            used_tokens=0,
            used_messages=0,
            limit_tokens=limit_tokens,
            limit_messages=limit_messages,
            token_pct=None,
            message_pct=None,
            pct=None,
            warn_percent=warn,
            critical_percent=critical,
            events_total=0,
            limit_is_estimate=True,
        )

    if rolling_idle:
        token_pct: float | None = 0.0 if limit_tokens > 0 else None
        message_pct: float | None = 0.0 if limit_messages > 0 else None
        present = [p for p in (token_pct, message_pct) if p is not None]
        return WindowUsage(
            account_name=account.name,
            tool=account.tool,
            window=account.window,
            state="idle",
            # The expired window is over: the (empty) current window starts
            # at the last window's end, and there is no upcoming reset.
            window_start=_iso(resets_dt) if resets_dt else None,
            resets_at=None,
            used_tokens=0,
            used_messages=0,
            limit_tokens=limit_tokens,
            limit_messages=limit_messages,
            token_pct=token_pct,
            message_pct=message_pct,
            pct=max(present) if present else None,
            warn_percent=warn,
            critical_percent=critical,
            events_total=0,
            limit_is_estimate=True,
        )

    # Active window: sum only rows inside [window_start, resets_at).
    assert window_start_dt is not None and resets_dt is not None
    used_tokens = 0
    used_messages = 0
    events_total = 0
    for ts, tokens, raw in rows:
        if window_start_dt <= ts < resets_dt:
            used_tokens += tokens
            used_messages += _count(raw)
            events_total += 1

    if limit_tokens == 0 and limit_messages == 0:
        return WindowUsage(
            account_name=account.name,
            tool=account.tool,
            window=account.window,
            state="no-limit",
            window_start=_iso(window_start_dt),
            resets_at=_iso(resets_dt),
            used_tokens=used_tokens,
            used_messages=used_messages,
            limit_tokens=limit_tokens,
            limit_messages=limit_messages,
            token_pct=None,
            message_pct=None,
            pct=None,
            warn_percent=warn,
            critical_percent=critical,
            events_total=events_total,
            limit_is_estimate=True,
        )

    token_pct = used_tokens / limit_tokens * 100.0 if limit_tokens > 0 else None
    message_pct = used_messages / limit_messages * 100.0 if limit_messages > 0 else None
    present_values = [p for p in (token_pct, message_pct) if p is not None]
    pct = max(present_values)
    if pct >= 100:
        state = "exhausted"
    elif pct >= critical:
        state = "critical"
    elif pct >= warn:
        state = "warning"
    else:
        state = "ok"
    return WindowUsage(
        account_name=account.name,
        tool=account.tool,
        window=account.window,
        state=state,
        window_start=_iso(window_start_dt),
        resets_at=_iso(resets_dt),
        used_tokens=used_tokens,
        used_messages=used_messages,
        limit_tokens=limit_tokens,
        limit_messages=limit_messages,
        token_pct=token_pct,
        message_pct=message_pct,
        pct=pct,
        warn_percent=warn,
        critical_percent=critical,
        events_total=events_total,
        limit_is_estimate=True,
    )


def due_notifications(
    usages: list[WindowUsage],
    notified: set[tuple[str, str, float]],
) -> tuple[list[tuple[WindowUsage, float]], set[tuple[str, str, float]]]:
    """Alerts newly due at each usage's warn/critical threshold.

    A key is ``(account_name, window_start, threshold)``. When an alert
    fires, both threshold keys for that window are marked notified, so a
    jump straight to critical does not later re-fire the warn alert for
    the same window. The input set is never mutated.
    """
    new_notified: set[tuple[str, str, float]] = set(notified) if notified else set()
    alerts: list[tuple[WindowUsage, float]] = []
    for usage in usages:
        if usage.window_start is None:
            continue
        if usage.state == "warning":
            threshold = float(usage.warn_percent)
        elif usage.state in ("critical", "exhausted"):
            threshold = float(usage.critical_percent)
        else:
            continue
        key = (usage.account_name, usage.window_start, threshold)
        if key in new_notified:
            continue
        alerts.append((usage, threshold))
        new_notified.add((usage.account_name, usage.window_start, float(usage.warn_percent)))
        new_notified.add((usage.account_name, usage.window_start, float(usage.critical_percent)))
    return alerts, new_notified


def source_totals(
    conn: sqlite3.Connection, tool: str, match_path: str | None = None
) -> tuple[int, int]:
    """(events, tokens) over all stored rows for a source, path-filtered."""
    try:
        rows = conn.execute(
            "SELECT total_tokens,project FROM events WHERE source=?", (tool,)
        ).fetchall()
    except sqlite3.Error:
        return (0, 0)
    events = 0
    tokens_total = 0
    for row in rows:
        if not path_matches(row[1], match_path):
            continue
        events += 1
        total = row[0]
        if total is None:
            continue
        try:
            tokens_total += int(total)
        except (TypeError, ValueError):
            continue
    return (events, tokens_total)


def usage_report(conn: sqlite3.Connection, accounts: list[Account], now: object) -> dict:
    """The versioned usage document (schema ``ai-token-tracker/usage`` v1)."""
    now_dt = _normalize_now(now)
    entries = []
    for account in accounts or []:
        usage = usage_in_window(conn, account, now_dt)
        entries.append(
            {
                "account_name": usage.account_name,
                "tool": usage.tool,
                "window": usage.window,
                "state": usage.state,
                "window_start": usage.window_start,
                "resets_at": usage.resets_at,
                "used_tokens": usage.used_tokens,
                "used_messages": usage.used_messages,
                "limit_tokens": usage.limit_tokens,
                "limit_messages": usage.limit_messages,
                "token_pct": usage.token_pct,
                "message_pct": usage.message_pct,
                "pct": usage.pct,
                "warn_percent": usage.warn_percent,
                "critical_percent": usage.critical_percent,
                "events_total": usage.events_total,
                "limit_is_estimate": usage.limit_is_estimate,
            }
        )
    return {
        "schema": "ai-token-tracker/usage",
        "schema_version": 1,
        "generated_at": _iso(now_dt),
        "accounts": entries,
    }


def _pct_text(pct: float | None) -> str:
    return "-" if pct is None else f"{pct:.1f}%"


def _used_limit(used: int, limit: int) -> str:
    return f"{used}/{limit}" if limit > 0 else f"{used}/-"


def render_usage_table(usages: list[WindowUsage]) -> str:
    """Plain-ASCII human view. A missing pct renders as ``-``, never 0%."""
    rows = [("ACCOUNT", "TOOL", "WINDOW", "STATE", "USED", "TOKENS", "MESSAGES", "RESETS")]
    for usage in usages:
        rows.append(
            (
                usage.account_name,
                usage.tool,
                usage.window,
                usage.state,
                _pct_text(usage.pct),
                _used_limit(usage.used_tokens, usage.limit_tokens),
                _used_limit(usage.used_messages, usage.limit_messages),
                usage.resets_at or "-",
            )
        )
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    lines = ["  ".join(cell.ljust(widths[i]) for i, cell in enumerate(r)).rstrip() for r in rows]
    return "\n".join(lines) + "\n"


__all__ = [
    "Account",
    "Anchor",
    "LimitsConfigError",
    "WindowUsage",
    "default_accounts_path",
    "due_notifications",
    "known_sources",
    "load_accounts",
    "path_matches",
    "render_usage_table",
    "source_totals",
    "usage_in_window",
    "usage_report",
]
