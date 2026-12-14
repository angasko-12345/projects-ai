"""Session handoff notes (handoff.py).

Fixtures are synthetic session files in temp dirs, modelled on the real
store formats read by collectors.collect_claude / collectors.collect_codex
(Claude JSONL user/assistant records with tool_use blocks and <synthetic>
rows; Codex rollout session_meta + event_msg/response_item records). No
real HOME reads: detection tests patch env/home resolution, git repos are
throwaway ``git init`` dirs, and the clock is frozen.
"""

import contextlib
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from token_tracker import collectors, config, db, handoff, limits
from token_tracker.model import normalize_event

UTC = timezone.utc
NOW = datetime(2027, 1, 15, 8, 0, tzinfo=UTC)
EPOCH = NOW.timestamp()

TASK = "Fix the parser in the login module and add tests"
INSPECT_TEXT = "Inspecting the login module first."
OLD_TODO_LINE = "- [ ] old-plan-item"
FOLLOWUP = "The token is parsed before the header is checked."
BUG_TEXT = "Found the bug in token parsing. Editing the login module now."
LONG_START = "Please also handle this edge case: "
LONG_USER = LONG_START + ("e" * 1500) + " EDGE-END-MARKER"
EDGE_TEXT = "Edge case handled."
DOCS_USER = "Now update the docs please"
LAST_TEXT = "Plan for the docs:\n- [ ] update the README\n- [ ] add the examples"

CODEX_TASK = "Fix the failing test in the login module"
CODEX_AGENT = "I'll start by fixing the failing test."
CODEX_USER2 = "Now run the parser tests"
CODEX_AGENT2 = "Parser tests updated."


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def norm_path(value) -> str:
    return str(value).replace("\\", "/").rstrip("/")


def write_jsonl(path: Path, objs) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(o) for o in objs) + "\n", encoding="utf-8")
    return path


def run_git(*args, cwd=None):
    return subprocess.run(
        [shutil.which("git"), *args],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def init_git_repo(path: Path) -> bool:
    """Create a repo whose (unborn) branch is 'main'; False if git is absent."""
    if not shutil.which("git"):
        return False
    path.mkdir(parents=True, exist_ok=True)
    if run_git("init", str(path)).returncode != 0:
        return False
    run_git("-C", str(path), "symbolic-ref", "HEAD", "refs/heads/main")
    return True


def make_account(**over):
    fields = {
        "name": "work-claude",
        "tool": "claude",
        "window": "5h",
        "match_path": None,
        "session_dir": None,
        "limit_tokens": 100000,
        "limit_messages": 100,
        "warn_percent": 80,
        "critical_percent": 95,
        "anchor": limits.Anchor(kind="first_message", weekday=0, day=1, hour=0, minute=0),
    }
    fields.update(over)
    return limits.Account(**fields)


def turn_texts(transcript):
    return [str(text) for _role, text in transcript.turns]


class TempCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / "myproj"
        self.project.mkdir(parents=True)
        self._seq = 0

    def add_usage(self, conn, when, tokens, source="claude", project=None):
        self._seq += 1
        provider = "anthropic" if source == "claude" else "openai"
        model = "claude-sonnet-4-5" if source == "claude" else "gpt-5-codex"
        event = normalize_event(
            timestamp=iso(when),
            provider=provider,
            source=source,
            tool=source,
            model=model,
            project=str(project) if project else self.project.as_posix(),
            input_tokens=tokens,
            exact=True,
            request_id=f"req-{self._seq}",
        )
        db.insert_events(conn, [event])
        return event

    def open_db(self, name="usage.db"):
        conn = db.connect(self.root / name)
        self.addCleanup(conn.close)
        return conn

    # ---------------------------------------------------------- claude fixture

    def build_claude_sessions(self, session_dir: Path):
        cwd = self.project.as_posix()
        login_py = (self.project / "src" / "login.py").as_posix()
        test_py = (self.project / "tests" / "test_login.py").as_posix()
        docs_md = (self.project / "docs" / "login.md").as_posix()

        def at(minutes):
            return iso(NOW - timedelta(hours=3) + timedelta(minutes=minutes))

        def user(text, minute, **extra):
            record = {
                "type": "user",
                "timestamp": at(minute),
                "cwd": cwd,
                "sessionId": "sess-new",
                "message": {"role": "user", "content": text},
            }
            record.update(extra)
            return record

        def assistant(text, minute, tools=(), model="claude-sonnet-4-5"):
            content = [{"type": "text", "text": text}]
            for tool_id, (tool_name, file_path) in enumerate(tools):
                content.append(
                    {
                        "type": "tool_use",
                        "id": f"toolu_{minute}_{tool_id}",
                        "name": tool_name,
                        "input": {"file_path": file_path},
                    }
                )
            return {
                "type": "assistant",
                "timestamp": at(minute),
                "cwd": cwd,
                "sessionId": "sess-new",
                "requestId": f"req-{minute}",
                "message": {
                    "role": "assistant",
                    "model": model,
                    "content": content,
                    "usage": {
                        "input_tokens": 100,
                        "cache_read_input_tokens": 0,
                        "cache_creation_input_tokens": 0,
                        "output_tokens": 25,
                    },
                },
            }

        newer_records = [
            {
                "type": "system",
                "subtype": "init",
                "message": {"role": "system", "content": "meta noise"},
            },
            user("<command-name>meta</command-name> reminder", 0, isMeta=True),
            user(TASK, 1),
            assistant(INSPECT_TEXT + "\n" + OLD_TODO_LINE, 2, [("Read", login_py)]),
            {
                "type": "user",
                "timestamp": at(3),
                "cwd": cwd,
                "sessionId": "sess-new",
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "toolu_2_0",
                            "content": "file contents noise",
                        }
                    ],
                },
            },
            user(FOLLOWUP, 4),
            assistant(BUG_TEXT, 5, [("Edit", login_py), ("Edit", test_py)]),
            user(LONG_USER, 6),
            assistant(EDGE_TEXT, 7, [("Write", docs_md)]),
            user(DOCS_USER, 8),
            assistant(LAST_TEXT, 9, [("Edit", docs_md)]),
            assistant("synthetic placeholder noise", 10, model="<synthetic>"),
        ]
        older_records = [
            {
                "type": "user",
                "timestamp": iso(NOW - timedelta(days=1)),
                "cwd": cwd,
                "sessionId": "sess-old",
                "message": {"role": "user", "content": "old task should be ignored"},
            },
            {
                "type": "assistant",
                "timestamp": iso(NOW - timedelta(days=1) + timedelta(minutes=1)),
                "cwd": cwd,
                "sessionId": "sess-old",
                "message": {
                    "role": "assistant",
                    "model": "claude-sonnet-4-5",
                    "content": [{"type": "text", "text": "old answer"}],
                    "usage": {"input_tokens": 10, "output_tokens": 3},
                },
            },
        ]
        older = write_jsonl(session_dir / "session-old.jsonl", older_records)
        newer = write_jsonl(session_dir / "session-new.jsonl", newer_records)
        os.utime(older, (EPOCH - 86400, EPOCH - 86400))
        os.utime(newer, (EPOCH, EPOCH))
        return {
            "older": older,
            "newer": newer,
            "login": login_py,
            "test": test_py,
            "docs": docs_md,
            "cwd": cwd,
        }

    def claude_account(self, session_dir, **over):
        fields = {
            "name": "work-claude",
            "tool": "claude",
            "session_dir": str(session_dir),
            "match_path": self.project.as_posix(),
        }
        fields.update(over)
        return make_account(**fields)


class ClaudeTranscriptTest(TempCase):
    def test_extract_transcript_picks_newest_and_cleans_noise(self):
        session_dir = self.root / "claude-sessions"
        info = self.build_claude_sessions(session_dir)
        location = handoff.newest_session("claude", session_dir=session_dir)
        self.assertIsNotNone(location)
        self.assertTrue(norm_path(location).endswith("session-new.jsonl"), location)
        transcript = handoff.extract_transcript("claude", location)

        self.assertEqual(norm_path(transcript.cwd), norm_path(info["cwd"]))
        self.assertEqual(transcript.first_user, TASK)
        self.assertEqual(transcript.turns[0][0], "user")

        joined = "\n".join(turn_texts(transcript))
        for expected in (
            TASK,
            INSPECT_TEXT,
            FOLLOWUP,
            BUG_TEXT,
            EDGE_TEXT,
            DOCS_USER,
            "- [ ] update the README",
        ):
            self.assertIn(expected, joined)
        self.assertIn(LONG_START, joined)
        for noise in (
            "old task should be ignored",
            "synthetic placeholder noise",
            "file contents noise",
            "meta noise",
            "<command-name>meta",
        ):
            self.assertNotIn(noise, joined)

        touched = transcript.files_touched
        if isinstance(touched, (str, Path)):
            touched = [touched]
        files = [norm_path(f) for f in touched]
        for part in ("src/login.py", "tests/test_login.py", "docs/login.md"):
            self.assertTrue(any(f.endswith(part) for f in files), files)
        self.assertEqual(len(files), len(set(files)))  # deduped
        self.assertEqual(sum(f.endswith("src/login.py") for f in files), 1)

        raw_todos = transcript.last_assistant_todos
        if isinstance(raw_todos, str):
            todos = raw_todos
        else:
            todos = "\n".join(str(t) for t in raw_todos)
        self.assertIn("- [ ] update the README", todos)
        self.assertIn("- [ ] add the examples", todos)
        self.assertNotIn("old-plan-item", todos)

        self.assertTrue(transcript.session_ref)
        ref = str(transcript.session_ref)
        self.assertTrue("session-new" in ref or "sess-new" in ref, ref)

    def test_build_handoff_text_has_task_files_todos_and_trimmed_turns(self):
        has_git = init_git_repo(self.project)
        session_dir = self.root / "claude-sessions"
        self.build_claude_sessions(session_dir)
        conn = self.open_db()
        self.add_usage(conn, NOW - timedelta(hours=1), 4321)
        account = self.claude_account(session_dir)
        target = handoff.resolve_target([account], account_name="work-claude")
        text = handoff.build_handoff_text(conn, target, NOW)

        self.assertIn("Paste this into your next session", text)
        self.assertTrue(str(self.project) in text or self.project.as_posix() in text, text)
        if has_git:
            self.assertIn("main", text)
            self.assertTrue("branch" in text.lower() or "git" in text.lower())
        self.assertIn(TASK, text)  # original task, even outside the last 5 turns
        for name in ("login.py", "test_login.py", "login.md"):
            self.assertIn(name, text)
        self.assertIn("- [ ] update the README", text)
        self.assertIn("- [ ] add the examples", text)
        self.assertIn("todo", text.lower())
        self.assertNotIn("old-plan-item", text)
        self.assertTrue("token" in text.lower() or "usage" in text.lower())

        # Last-5-turns window: early turns drop out, the long one is trimmed.
        self.assertIn(BUG_TEXT, text)
        self.assertIn(DOCS_USER, text)
        self.assertNotIn(INSPECT_TEXT, text)
        self.assertNotIn(FOLLOWUP, text)
        self.assertIn(LONG_START, text)
        self.assertNotIn("EDGE-END-MARKER", text)
        self.assertTrue(
            any(m in text for m in ("trim", "truncat", "\u2026", "...")),
            "expected a trim marker for the >1000-char turn",
        )


class CodexTranscriptTest(TempCase):
    def build_codex_session(self, session_dir: Path):
        cwd = (self.root / "codex-proj").as_posix()
        (self.root / "codex-proj").mkdir(parents=True, exist_ok=True)

        def at(minutes, payload_type, payload, kind="event_msg"):
            return {
                "timestamp": iso(NOW - timedelta(hours=2) + timedelta(minutes=minutes)),
                "type": kind,
                "payload": {"type": payload_type, **payload},
            }

        records = [
            {
                "timestamp": iso(NOW - timedelta(hours=2)),
                "type": "session_meta",
                "payload": {
                    "id": "codex-sess-1",
                    "cwd": cwd,
                    "model_provider": "openai",
                    "originator": "codex_cli_rs",
                },
            },
            at(0, "turn_context", {"model": "gpt-5-codex"}, kind="turn_context"),
            at(
                1,
                "user_message",
                {"message": CODEX_TASK, "images": [], "local_images": [], "text_elements": []},
            ),
            at(
                1,
                "message",
                {"role": "user", "content": [{"type": "input_text", "text": CODEX_TASK}]},
                kind="response_item",
            ),
            at(2, "agent_message", {"message": CODEX_AGENT, "memory_citation": None}),
            at(
                2,
                "message",
                {"role": "assistant", "content": [{"type": "output_text", "text": CODEX_AGENT}]},
                kind="response_item",
            ),
            at(
                3,
                "function_call",
                {
                    "name": "shell",
                    "call_id": "call_1",
                    "arguments": '{"command": "cat src/login.py"}',
                },
                kind="response_item",
            ),
            at(
                4,
                "user_message",
                {"message": CODEX_USER2, "images": [], "local_images": [], "text_elements": []},
            ),
            at(
                4,
                "message",
                {"role": "user", "content": [{"type": "input_text", "text": CODEX_USER2}]},
                kind="response_item",
            ),
            at(5, "agent_message", {"message": CODEX_AGENT2, "memory_citation": None}),
            at(
                5,
                "message",
                {"role": "assistant", "content": [{"type": "output_text", "text": CODEX_AGENT2}]},
                kind="response_item",
            ),
            at(
                6,
                "token_count",
                {
                    "info": {
                        "last_token_usage": {
                            "input_tokens": 100,
                            "cached_input_tokens": 0,
                            "output_tokens": 10,
                            "reasoning_output_tokens": 0,
                            "total_tokens": 110,
                        }
                    }
                },
            ),
        ]
        path = write_jsonl(session_dir / "rollout-2027-01-15-codex-session.jsonl", records)
        os.utime(path, (EPOCH, EPOCH))
        return path, cwd

    def test_codex_extract_transcript_first_user_turns_and_cwd(self):
        session_dir = self.root / "codex-sessions"
        path, cwd = self.build_codex_session(session_dir)
        location = handoff.newest_session("codex", session_dir=session_dir)
        self.assertIsNotNone(location)
        self.assertTrue(norm_path(location).endswith(path.name), location)
        transcript = handoff.extract_transcript("codex", location)
        self.assertEqual(norm_path(transcript.cwd), norm_path(cwd))
        self.assertEqual(transcript.first_user, CODEX_TASK)
        self.assertEqual(transcript.turns[0][0], "user")
        joined = "\n".join(turn_texts(transcript))
        for expected in (CODEX_TASK, CODEX_AGENT, CODEX_USER2, CODEX_AGENT2):
            self.assertIn(expected, joined)


class OpenCodePartTranscriptTest(TempCase):
    def build_opencode_db(
        self,
        db_dir: Path,
        *,
        directory: str,
        messages=(),
        parts=(),
        create_part_table=True,
        session_id="ses_1",
    ):
        db_dir.mkdir(parents=True, exist_ok=True)
        path = db_dir / "opencode.db"
        conn = sqlite3.connect(path)
        try:
            conn.execute("CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT, agent TEXT)")
            conn.execute(
                "CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, "
                "time_created INTEGER NOT NULL, data TEXT NOT NULL)"
            )
            conn.execute("INSERT INTO session VALUES (?, ?, ?)", (session_id, directory, "build"))

            def encode(value):
                return json.dumps(value) if isinstance(value, (dict, list)) else value

            conn.executemany(
                "INSERT INTO message VALUES (?, ?, ?, ?)",
                [(mid, session_id, when, encode(data)) for mid, when, data in messages],
            )
            if create_part_table:
                conn.execute(
                    "CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT NOT NULL, "
                    "session_id TEXT NOT NULL, time_created INTEGER NOT NULL, data TEXT NOT NULL)"
                )
                conn.executemany(
                    "INSERT INTO part VALUES (?, ?, ?, ?, ?)",
                    [(pid, mid, session_id, when, encode(data)) for pid, mid, when, data in parts],
                )
            conn.commit()
        finally:
            conn.close()
        return path

    def test_part_text_becomes_turns_and_handoff(self):
        db_dir = self.root / "opencode-parts"
        login = (self.project / "src" / "login.py").as_posix()
        user_part = "Fix the parser in the login module (from part)"
        asst_part_1 = "Inspecting the login module first. (from part)"
        asst_part_2 = "Editing it now. (from part)"
        path = self.build_opencode_db(
            db_dir,
            directory=self.project.as_posix(),
            messages=[
                ("msg_user", 1000, {"role": "user", "time": {"created": 1000}}),
                ("msg_asst", 2000, {"role": "assistant", "time": {"created": 2000}}),
            ],
            parts=[
                ("prt_1", "msg_user", 1000, {"type": "text", "text": user_part}),
                ("prt_2", "msg_asst", 2000, {"type": "text", "text": asst_part_1}),
                ("prt_3", "msg_asst", 2001, {"type": "text", "text": asst_part_2}),
                (
                    "prt_4",
                    "msg_asst",
                    2002,
                    {
                        "type": "tool",
                        "tool": "edit",
                        "state": {"input": {"filePath": login}},
                    },
                ),
                ("prt_bad", "msg_asst", 2003, "{not json"),
            ],
        )
        transcript = handoff.extract_transcript("opencode", path)
        self.assertIsNotNone(transcript)
        self.assertEqual(norm_path(transcript.cwd), norm_path(self.project.as_posix()))
        self.assertEqual(transcript.first_user, user_part)
        self.assertEqual(
            transcript.turns,
            [("user", user_part), ("assistant", asst_part_1 + "\n" + asst_part_2)],
        )
        self.assertIn(login, [norm_path(f) for f in transcript.files_touched])

        conn = self.open_db()
        target = handoff.resolve_target(None, source="opencode", session_dir=str(db_dir))
        text = handoff.build_handoff_text(conn, target, NOW)
        self.assertIn(user_part, text)
        self.assertIn(asst_part_1, text)
        self.assertIn(asst_part_2, text)
        self.assertIn(login, text)
        self.assertNotIn("transcript: unavailable for opencode", text)

    def test_part_only_texts_without_message_content_still_yield_transcript(self):
        db_dir = self.root / "opencode-part-only"
        path = self.build_opencode_db(
            db_dir,
            directory=self.project.as_posix(),
            messages=[
                ("msg_user", 1000, {"role": "user"}),
                ("msg_asst", 2000, {"role": "assistant"}),
            ],
            parts=[
                ("prt_1", "msg_user", 1000, {"type": "text", "text": "part-only user request"}),
                ("prt_2", "msg_asst", 2000, {"content": "part-only assistant reply"}),
            ],
        )
        transcript = handoff.extract_transcript("opencode", path)
        self.assertIsNotNone(transcript)
        self.assertEqual(norm_path(transcript.cwd), norm_path(self.project.as_posix()))
        self.assertEqual(transcript.first_user, "part-only user request")
        self.assertIn("part-only assistant reply", turn_texts(transcript))

    def test_message_data_text_still_works_without_part_table(self):
        db_dir = self.root / "opencode-no-part-table"
        path = self.build_opencode_db(
            db_dir,
            directory=self.project.as_posix(),
            create_part_table=False,
            messages=[
                ("msg_user", 1000, {"role": "user", "content": "data user text"}),
                ("msg_asst", 2000, {"role": "assistant", "text": "data assistant text"}),
            ],
        )
        transcript = handoff.extract_transcript("opencode", path)
        self.assertIsNotNone(transcript)
        self.assertEqual(transcript.first_user, "data user text")
        self.assertEqual(
            transcript.turns,
            [("user", "data user text"), ("assistant", "data assistant text")],
        )

    def test_message_data_text_wins_over_part_text(self):
        db_dir = self.root / "opencode-both"
        path = self.build_opencode_db(
            db_dir,
            directory=self.project.as_posix(),
            messages=[
                ("msg_user", 1000, {"role": "user", "content": "DATA-WINS user text"}),
                ("msg_asst", 2000, {"role": "assistant"}),
            ],
            parts=[
                ("prt_1", "msg_user", 1000, {"type": "text", "text": "PART-LOSES user text"}),
                ("prt_2", "msg_asst", 2000, {"type": "text", "text": "assistant reply from parts"}),
            ],
        )
        transcript = handoff.extract_transcript("opencode", path)
        self.assertIsNotNone(transcript)
        self.assertEqual(transcript.first_user, "DATA-WINS user text")
        joined = "\n".join(turn_texts(transcript))
        self.assertNotIn("PART-LOSES user text", joined)
        self.assertIn("assistant reply from parts", joined)

    def test_metadata_only_session_keeps_cwd_and_no_cwd_stays_none(self):
        db_dir = self.root / "opencode-metadata-only"
        path = self.build_opencode_db(
            db_dir,
            directory=self.project.as_posix(),
            messages=[
                ("msg_user", 1000, {"role": "user"}),
                ("msg_asst", 2000, {"role": "assistant"}),
            ],
        )
        transcript = handoff.extract_transcript("opencode", path)
        self.assertIsNotNone(transcript)
        self.assertEqual(norm_path(transcript.cwd), norm_path(self.project.as_posix()))
        self.assertEqual(transcript.turns, [])
        self.assertIsNone(transcript.first_user)
        self.assertIn("no readable message text", transcript.note or "")

        conn = self.open_db()
        target = handoff.resolve_target(None, source="opencode", session_dir=str(db_dir))
        text = handoff.build_handoff_text(conn, target, NOW)
        self.assertIn(self.project.as_posix(), text)
        self.assertIn("no readable message text", text)
        self.assertNotIn("transcript: unavailable for opencode", text)

        no_cwd_dir = self.root / "opencode-no-cwd"
        no_cwd_path = self.build_opencode_db(
            no_cwd_dir,
            directory="",
            messages=[("msg_user", 1000, {"role": "user"})],
        )
        self.assertIsNone(handoff.extract_transcript("opencode", no_cwd_path))


class FallbackBuildTest(TempCase):
    def fallback_account(self, *, empty_sessions, match_path, **over):
        fields = {
            "name": "fallback-acct",
            "tool": "codex",
            "session_dir": str(empty_sessions),
            "match_path": str(match_path),
        }
        fields.update(over)
        return make_account(**fields)

    @unittest.skipUnless(shutil.which("git"), "git not available")
    def test_fallback_with_git_match_path_still_builds(self):
        self.assertTrue(init_git_repo(self.project))
        empty = self.root / "empty-sessions"
        empty.mkdir()
        conn = self.open_db()
        self.add_usage(
            conn,
            NOW - timedelta(hours=1),
            2500,
            source="codex",
            project=self.project.as_posix(),
        )
        account = self.fallback_account(
            empty_sessions=empty,
            match_path=self.project,
            name="fallback-codex",
        )
        target = handoff.resolve_target([account], account_name="fallback-codex")
        text = handoff.build_handoff_text(conn, target, NOW)
        self.assertIn("transcript: unavailable for", text)
        self.assertIn("codex", text.lower())
        self.assertIn("main", text)
        self.assertIn("git", text.lower())
        self.assertTrue("token" in text.lower() or "usage" in text.lower())
        self.assertTrue(any(v in text for v in ("2500", "2,500", "2.5k")), text)

    def test_fallback_with_non_git_match_path_reports_git_unavailable(self):
        empty = self.root / "empty-sessions"
        empty.mkdir()
        conn = self.open_db()
        self.add_usage(conn, NOW - timedelta(hours=1), 1500)
        account = self.fallback_account(
            empty_sessions=empty,
            match_path=self.project,
            name="fallback-claude",
            tool="claude",
        )
        target = handoff.resolve_target([account], account_name="fallback-claude")
        text = handoff.build_handoff_text(conn, target, NOW)
        self.assertIn("transcript: unavailable for", text)
        self.assertIn("claude", text.lower())
        self.assertIn("git: unavailable", text)
        self.assertTrue(any(v in text for v in ("1500", "1,500", "1.5k")), text)


class ResolveAndFailureTest(TempCase):
    def accounts(self):
        return [
            make_account(name="work-claude", tool="claude"),
            make_account(name="work-codex", tool="codex"),
        ]

    def test_unknown_source_rejected(self):
        with self.assertRaises(handoff.HandoffError):
            handoff.resolve_target(self.accounts(), source="bogus-source")
        with self.assertRaises(handoff.HandoffError):
            handoff.extract_transcript("bogus-source", self.root / "missing.jsonl")

    def test_unknown_source_newest_session_rejected(self):
        with self.assertRaises(handoff.HandoffError):
            handoff.newest_session("bogus-source", session_dir=self.root)

    def test_account_and_source_together_rejected(self):
        with self.assertRaises(handoff.HandoffError):
            handoff.resolve_target(self.accounts(), account_name="work-claude", source="claude")

    def test_neither_account_nor_source_rejected(self):
        with self.assertRaises(handoff.HandoffError):
            handoff.resolve_target(self.accounts())

    def test_unknown_account_lists_configured_names(self):
        with self.assertRaises(handoff.HandoffError) as ctx:
            handoff.resolve_target(self.accounts(), account_name="ghost-acct")
        message = str(ctx.exception)
        self.assertIn("work-claude", message)
        self.assertIn("work-codex", message)

    def test_resolve_by_source_uses_matching_account(self):
        target = handoff.resolve_target(self.accounts(), source="codex")
        self.assertIsNotNone(target)
        self.assertIn("codex", str(target).lower())

    def test_build_with_no_session_and_no_match_path_rejected(self):
        empty_sessions = self.root / "empty-sessions"
        empty_sessions.mkdir(parents=True, exist_ok=True)
        bare = make_account(
            name="bare", tool="claude", session_dir=str(empty_sessions), match_path=None
        )
        target = handoff.resolve_target([bare], account_name="bare")
        conn = self.open_db()
        with self.assertRaises(handoff.HandoffError):
            handoff.build_handoff_text(conn, target, NOW)

    def test_resolve_by_session_dir_and_match_path_builds(self):
        session_dir = self.root / "claude-sessions"
        self.build_claude_sessions(session_dir)
        target = handoff.resolve_target(
            self.accounts(),
            source="claude",
            session_dir=str(session_dir),
            match_path=self.project.as_posix(),
        )
        conn = self.open_db()
        text = handoff.build_handoff_text(conn, target, NOW)
        self.assertIn("Paste this into your next session", text)
        self.assertIn(TASK, text)


class BoundaryTest(TempCase):
    def test_newest_session_does_not_escape_session_root(self):
        root_sessions = self.root / "sessions-root"
        outside = self.root / "outside"
        own = write_jsonl(
            root_sessions / "own.jsonl",
            [
                {
                    "type": "user",
                    "timestamp": iso(NOW - timedelta(hours=5)),
                    "cwd": self.project.as_posix(),
                    "sessionId": "own",
                    "message": {"role": "user", "content": "root own task"},
                }
            ],
        )
        escape = write_jsonl(
            outside / "escape.jsonl",
            [
                {
                    "type": "user",
                    "timestamp": iso(NOW - timedelta(minutes=1)),
                    "cwd": self.project.as_posix(),
                    "sessionId": "escape",
                    "message": {"role": "user", "content": "outside secret task"},
                }
            ],
        )
        os.utime(own, (EPOCH - 1000, EPOCH - 1000))
        os.utime(escape, (EPOCH, EPOCH))
        # Where permitted, also plant a link inside the root pointing out;
        # the sibling-dir miss above is the minimum assertion either way.
        try:
            os.symlink(escape, root_sessions / "linked.jsonl")
            os.utime(root_sessions / "linked.jsonl", (EPOCH + 10, EPOCH + 10))
        except OSError:
            if os.name == "nt":
                subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(root_sessions / "linked-dir"), str(outside)],
                    capture_output=True,
                    timeout=60,
                    check=False,
                )

        selected = handoff.newest_session("claude", session_dir=root_sessions)
        self.assertIsNotNone(selected)
        self.assertTrue(norm_path(selected).endswith("own.jsonl"), selected)
        self.assertTrue(Path(selected).resolve().is_relative_to(root_sessions.resolve()))
        transcript = handoff.extract_transcript("claude", selected)
        self.assertEqual(transcript.first_user, "root own task")

    def test_newest_session_on_empty_dir_is_none(self):
        empty = self.root / "empty"
        empty.mkdir()
        self.assertIsNone(handoff.newest_session("claude", session_dir=empty))
        self.assertIsNone(handoff.newest_session("codex", session_dir=empty))


class AtomicWriteTest(TempCase):
    def test_write_handoff_atomic_writes_and_leaves_no_tmp(self):
        out_dir = self.root / "out"
        out_dir.mkdir()
        path = out_dir / "handoff.md"
        handoff.write_handoff_atomic(path, "hello handoff\n")
        self.assertEqual(path.read_text(encoding="utf-8"), "hello handoff\n")
        self.assertEqual(list(out_dir.glob("*.tmp")), [])
        self.assertEqual([p.name for p in out_dir.iterdir()], ["handoff.md"])

    def test_write_handoff_atomic_overwrites_existing(self):
        out_dir = self.root / "out"
        out_dir.mkdir()
        path = out_dir / "handoff.md"
        path.write_text("stale", encoding="utf-8")
        handoff.write_handoff_atomic(path, "fresh content\n")
        self.assertEqual(path.read_text(encoding="utf-8"), "fresh content\n")
        self.assertEqual(list(out_dir.glob("*.tmp")), [])

    def test_default_handoff_filename_uses_frozen_date(self):
        name = str(handoff.default_handoff_filename(NOW))
        self.assertIn("handoff", name.lower())
        self.assertTrue(any(d in name for d in ("2027-01-15", "20270115", "2027_01_15")), name)
        self.assertTrue(name.lower().endswith(".md"), name)


class GitContextTest(TempCase):
    @unittest.skipUnless(shutil.which("git"), "git not available")
    def test_git_context_reports_branch_in_repo(self):
        self.assertTrue(init_git_repo(self.project))
        result = handoff.git_context(str(self.project))
        self.assertIn("main", str(result))


class DetectSourcesTest(TempCase):
    REMOVE_KEYS = (
        "CLAUDE_PROJECTS",
        "CODEX_SESSIONS",
        "KILO_DB",
        "CLINE_SESSIONS",
        "DSH_SESSIONS",
        "PI_SESSIONS",
        "OMP_SESSIONS",
        "HERMES_STATE_DB",
        "TOKEN_TRACKER_DATA_DIR",
    )

    def source_names(self, detected):
        names = []
        items = detected.keys() if isinstance(detected, dict) else detected or []
        for item in items:
            if isinstance(item, str):
                names.append(item.lower())
            elif isinstance(item, dict):
                names.append(str(item.get("source") or item.get("name") or "").lower())
            elif isinstance(item, (list, tuple)) and item:
                names.append(str(item[0]).lower())
            else:
                value = (
                    getattr(item, "source", None)
                    or getattr(item, "name", None)
                    or getattr(item, "tool", None)
                    or str(item)
                )
                names.append(str(value).lower())
        return names

    def detect_with_env(self, overrides):
        fake_home = self.root / "fake-home"
        fake_home.mkdir(parents=True, exist_ok=True)
        (fake_home / "AppData").mkdir(exist_ok=True)
        env = {
            "HOME": str(fake_home),
            "USERPROFILE": str(fake_home),
            "APPDATA": str(fake_home / "AppData"),
            **overrides,
        }
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.dict(os.environ, env, clear=False))
            for key in self.REMOVE_KEYS:
                if key not in overrides:
                    os.environ.pop(key, None)
            stack.enter_context(mock.patch.object(collectors, "_user_home", lambda: fake_home))
            stack.enter_context(mock.patch.object(config, "data_dir", lambda: fake_home))
            stack.enter_context(mock.patch.object(Path, "home", lambda: fake_home))
            return self.source_names(handoff.detect_sources())

    def test_detect_sources_finds_env_configured_claude_and_codex(self):
        claude_dir = self.root / "env-claude"
        codex_dir = self.root / "env-codex"
        write_jsonl(claude_dir / "session.jsonl", [{"type": "user"}])
        write_jsonl(codex_dir / "rollout-2027-01-15-x.jsonl", [{"type": "session_meta"}])
        names = self.detect_with_env(
            {"CLAUDE_PROJECTS": str(claude_dir), "CODEX_SESSIONS": str(codex_dir)}
        )
        self.assertTrue(any("claude" in n for n in names), names)
        self.assertTrue(any("codex" in n for n in names), names)

    def test_detect_sources_absent_when_no_dirs_exist(self):
        names = self.detect_with_env({})
        self.assertFalse(any("claude" in n for n in names), names)
        self.assertFalse(any("codex" in n for n in names), names)


if __name__ == "__main__":
    unittest.main()
