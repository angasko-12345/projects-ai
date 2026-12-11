"""Focused shot-3 tests: collector parsing, cross-source dedup, attribution,
sync status, aggregation, and legacy import compatibility.

All sources are tiny fixtures built in a temp directory; no test touches a
real installation.
"""

import json
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from token_tracker import collectors, config, db
from token_tracker.model import EVENT_COLUMNS, normalize_event


# ----------------------------------------------------------- fixtures


def build_kilo_db(path: Path) -> None:
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE session (id TEXT, directory TEXT, agent TEXT)")
    con.execute("CREATE TABLE message (id TEXT, session_id TEXT, time_created INTEGER, data TEXT)")
    con.execute("INSERT INTO session VALUES ('s1', 'D:/work/repo', 'plan')")
    assistant = json.dumps(
        {
            "role": "assistant",
            "providerID": "kilo",
            "modelID": "stepfun/step-3.7-flash:free",
            "agent": "build",
            "cost": 0,
            "tokens": {
                "total": 167,
                "input": 100,
                "output": 20,
                "reasoning": 5,
                "cache": {"read": 40, "write": 2},
            },
        }
    )
    zero = json.dumps(
        {
            "role": "assistant",
            "providerID": "kilo",
            "modelID": "stepfun/step-3.7-flash:free",
            "tokens": {
                "total": 0,
                "input": 0,
                "output": 0,
                "reasoning": 0,
                "cache": {"read": 0, "write": 0},
            },
        }
    )
    con.execute("INSERT INTO message VALUES ('m1', 's1', 1790775641047, ?)", (assistant,))
    con.execute("INSERT INTO message VALUES ('m2', 's1', 1790775642047, ?)", (zero,))
    con.execute(
        "INSERT INTO message VALUES ('m3', 's1', 1790775643047, ?)",
        (json.dumps({"role": "user", "content": "hi"}),),
    )
    con.execute(
        "INSERT INTO message VALUES ('m4', 's1', 1790775644047, ?)",
        ("{not json",),
    )
    con.commit()
    con.close()


def build_pi_dir(root: Path) -> None:
    slug = root / "slug-one"
    slug.mkdir(parents=True)
    lines = [
        json.dumps(
            {
                "type": "session",
                "version": 3,
                "id": "sess-1",
                "timestamp": "2026-09-12T10:31:50.419Z",
                "cwd": "D:/work/pi-project",
            }
        ),
        json.dumps({"type": "message", "id": "msg-user", "message": {"role": "user"}}),
        json.dumps(
            {
                "type": "message",
                "id": "msg-1",
                "timestamp": "2026-09-12T10:32:23.080Z",
                "message": {
                    "role": "assistant",
                    "api": "openai-completions",
                    "provider": "groq",
                    "model": "llama-3.1-8b-instant",
                    "usage": {
                        "input": 300,
                        "output": 50,
                        "cacheRead": 10,
                        "cacheWrite": 1,
                        "reasoning": 10,
                        "totalTokens": 371,
                        "cost": {"total": 0.5},
                    },
                },
            }
        ),
        json.dumps(
            {
                "type": "message",
                "id": "msg-no-usage",
                "message": {"role": "assistant", "provider": "groq"},
            }
        ),
        "{broken json line",
        json.dumps(
            {
                "type": "message",
                "id": "msg-zero",
                "timestamp": "2026-09-12T10:33:00.000Z",
                "message": {
                    "role": "assistant",
                    "provider": "groq",
                    "model": "llama-3.1-8b-instant",
                    "usage": {
                        "input": 0,
                        "output": 0,
                        "cacheRead": 0,
                        "cacheWrite": 0,
                        "totalTokens": 0,
                    },
                },
            }
        ),
    ]
    (slug / "session.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def build_codex_dir(root: Path) -> None:
    day = root / "2026" / "10" / "06"
    day.mkdir(parents=True)
    lines = [
        json.dumps(
            {
                "timestamp": "2026-10-06T13:52:26.997Z",
                "ordinal": 0,
                "type": "session_meta",
                "payload": {
                    "session_id": "sess-codex",
                    "cwd": "D:/work/codex-project",
                    "model_provider": "openai",
                },
            }
        ),
        json.dumps(
            {
                "timestamp": "2026-10-06T13:52:27.888Z",
                "ordinal": 1,
                "type": "turn_context",
                "payload": {"model": "gpt-5.6-terra"},
            }
        ),
        "{malformed",
        json.dumps(
            {
                "timestamp": "2026-10-06T13:52:33.117Z",
                "ordinal": 2,
                "type": "token_usage_record",
                "payload": {
                    "session_id": "sess-codex",
                    "turn_id": "turn-1",
                    "response_id": "resp_abc",
                    "usage": {
                        "input_tokens": 1000,
                        "cached_input_tokens": 600,
                        "cache_write_input_tokens": 100,
                        "output_tokens": 80,
                        "reasoning_output_tokens": 30,
                        "total_tokens": 1080,
                    },
                },
            }
        ),
        # usage record without a usage payload: skipped, not crashed on
        json.dumps(
            {
                "timestamp": "2026-10-06T13:52:34.000Z",
                "ordinal": 3,
                "type": "token_usage_record",
                "payload": {"session_id": "sess-codex"},
            }
        ),
    ]
    (day / "rollout-fixture.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def build_hermes_db(path: Path) -> None:
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE sessions (id TEXT, cwd TEXT)")
    con.execute(
        "CREATE TABLE session_model_usage ("
        " session_id TEXT, model TEXT, billing_provider TEXT, billing_base_url TEXT,"
        " task TEXT, api_call_count INTEGER, input_tokens INTEGER, output_tokens INTEGER,"
        " cache_read_tokens INTEGER, cache_write_tokens INTEGER, reasoning_tokens INTEGER,"
        " estimated_cost_usd REAL, actual_cost_usd REAL, cost_status TEXT, cost_source TEXT,"
        " first_seen REAL, last_seen REAL)"
    )
    con.execute("INSERT INTO sessions VALUES ('h1', 'D:/work/hermes-project')")
    con.execute("INSERT INTO sessions VALUES ('h2', NULL)")
    con.execute(
        "INSERT INTO session_model_usage VALUES"
        " ('h1', 'model-y', 'nous', 'https://inference-api.nousresearch.com/v1',"
        "  '', 3, 100, 20, 40, 2, 5, 0.0, 1.25, 'reported', 'invoice',"
        "  1791111702.5, 1791111800.5)"
    )
    con.execute(
        "INSERT INTO session_model_usage VALUES"
        " ('h2', 'model-z', '', 'https://example.test/v1',"
        "  'summarize', 1, 10, 5, 0, 0, 0, 0.75, 0.0, 'estimated', 'pricing_table',"
        "  1791112702.5, 1791112800.5)"
    )
    # Real-store rows where no pricing engine produced anything:
    # cost_status NULL or 'unknown' and both cost columns zero. Storing $0.00
    # would fabricate money; the tracker stores NULL instead.
    con.execute(
        "INSERT INTO session_model_usage VALUES"
        " ('h3', 'model-free', 'nous', 'https://inference-api.nousresearch.com/v1',"
        "  '', 2, 50, 8, 0, 0, 0, 0.0, 0.0, NULL, NULL,"
        "  1791113702.5, 1791113800.5)"
    )
    con.execute(
        "INSERT INTO session_model_usage VALUES"
        " ('h4', 'model-w', 'nous', 'https://inference-api.nousresearch.com/v1',"
        "  '', 4, 80, 12, 0, 0, 0, 0.0, 0.0, 'unknown', 'provider_models_api',"
        "  1791114702.5, 1791114800.5)"
    )
    con.commit()
    con.close()


def build_copilot_dir(root: Path) -> None:
    """Copilot session-state shaped like the real store (verified 2026-10-19).

    Real semantics (e.g. session 0642f84c): usage.inputTokens (511997) is the
    TOTAL input including cache reads/writes; tokenDetails.input.tokenCount
    (33) is the EXCLUSIVE non-cached input: 33 + 436512 + 75452 == 511997.
    usage.outputTokens includes reasoning. A second event carries no
    tokenDetails, which must fall back to subtracting cache from inputTokens.
    """
    session = root / "uuid-fixture"
    session.mkdir(parents=True)
    lines = [
        json.dumps({"type": "event.other"}),
        "{bad line",
        json.dumps(
            {
                "type": "session.shutdown",
                "timestamp": "2026-10-03T05:46:19.487Z",
                "id": "shutdown-1",
                "data": {
                    "modelMetrics": {
                        "gpt-5.6-luna": {
                            "requests": {"count": 11, "cost": 1.0},
                            "usage": {
                                "inputTokens": 511997,
                                "outputTokens": 5895,
                                "cacheReadTokens": 436512,
                                "cacheWriteTokens": 75452,
                                "reasoningTokens": 1960,
                            },
                            "tokenDetails": {
                                "input": {"tokenCount": 33},
                                "cache_read": {"tokenCount": 436512},
                                "cache_write": {"tokenCount": 75452},
                                "output": {"tokenCount": 5895},
                            },
                        }
                    }
                },
            }
        ),
        # Older stores expose no tokenDetails: inclusive input, subtract cache.
        json.dumps(
            {
                "type": "session.shutdown",
                "timestamp": "2026-10-03T05:50:19.487Z",
                "id": "shutdown-2",
                "data": {
                    "modelMetrics": {
                        "mai-code-1.1-flash": {
                            "requests": {"count": 3, "cost": 1.0},
                            "usage": {
                                "inputTokens": 3000,
                                "outputTokens": 500,
                                "cacheReadTokens": 2000,
                                "cacheWriteTokens": 100,
                                "reasoningTokens": 100,
                            },
                        }
                    }
                },
            }
        ),
    ]
    (session / "events.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ----------------------------------------------------------- claude fixtures


def build_claude_dir(root: Path) -> str:
    """Claude Code projects: one JSONL file with assistant records including duplicates.

    Returns the project path recorded in the fixture, which lives under the
    test's temp directory rather than naming a real working copy.
    """
    project_dir = root / "projects" / "session-1"
    project_dir.mkdir(parents=True)
    project_cwd = (root / "work" / "projects").as_posix()
    # Record 1: normal assistant message with usage; model string uses the
    # real router alias "open_router" (437 of 449 records in the live store).
    rec1 = {
        "type": "assistant",
        "requestId": "req-1",
        "timestamp": "2026-10-06T10:00:00.100Z",
        "cwd": project_cwd,
        "model": "anthropic/open_router/google/gemma-4-26b-a4b-it:free",
        "message": {
            "role": "assistant",
            "usage": {
                "input_tokens": 22298,
                "cache_read_input_tokens": 1234,
                "cache_creation_input_tokens": 567,
                "output_tokens": 892,
                "output_tokens_details": {"thinking_tokens": 210},
            },
        },
    }
    # Record 2: duplicate rid, different timestamp (newline-append copy with
    # identical usage, the pattern observed across the live store's files)
    rec2 = {
        "type": "assistant",
        "requestId": "req-1",
        "timestamp": "2026-10-06T10:00:01.200Z",
        "cwd": project_cwd,
        "model": "anthropic/open_router/google/gemma-4-26b-a4b-it:free",
        "message": {
            "role": "assistant",
            "usage": {
                "input_tokens": 22298,
                "cache_read_input_tokens": 1234,
                "cache_creation_input_tokens": 567,
                "output_tokens": 892,
                "output_tokens_details": {"thinking_tokens": 210},
            },
        },
    }
    # Record 3: another request, plain model (no router)
    rec3 = {
        "type": "assistant",
        "requestId": "req-2",
        "timestamp": "2026-10-06T10:05:00.000Z",
        "cwd": project_cwd,
        "model": "claude-sonnet-4-5",
        "message": {
            "role": "assistant",
            "usage": {
                "input_tokens": 5000,
                "cache_read_input_tokens": 0,
                "cache_creation_input_tokens": 0,
                "output_tokens": 1200,
                "output_tokens_details": {"thinking_tokens": 0},
            },
        },
    }
    # Record 4: synthetic placeholder; real stores attach a zero-usage block
    # to these rows (client placeholders, not API usage) and must be skipped.
    rec4 = {
        "type": "assistant",
        "requestId": "",
        "timestamp": "2026-10-06T10:10:00.000Z",
        "cwd": project_cwd,
        "model": "<synthetic>",
        "message": {
            "role": "assistant",
            "content": "placeholder",
            "usage": {
                "input_tokens": 0,
                "cache_read_input_tokens": 0,
                "cache_creation_input_tokens": 0,
                "output_tokens": 0,
                "output_tokens_details": {"thinking_tokens": 0},
            },
        },
    }
    # Record 5: user message (should be skipped)
    rec5 = {
        "type": "user",
        "message": {"role": "user", "content": "hello"},
    }
    (project_dir / "session.jsonl").write_text(
        "\n".join(json.dumps(r) for r in [rec1, rec2, rec3, rec4, rec5]) + "\n",
        encoding="utf-8",
    )
    return project_cwd


# ----------------------------------------------------------- cline fixtures


def build_cline_dir(root: Path) -> None:
    """Cline sessions: .messages.json + companion .json meta."""
    session_dir = root / "sess-cline"
    session_dir.mkdir(parents=True)
    # Session meta
    meta = {
        "id": "sess-cline",
        "cwd": "D:/work/cline-project",
        "started_at": 1790775641047,
        "model": "anthropic/claude-3-5-sonnet",
        "provider": "anthropic",
        "metadata": {"usage": {"inputTokens": 100000, "outputTokens": 20000}},
    }
    # Messages with metrics
    messages = {
        "messages": [
            {
                "role": "assistant",
                "id": "msg-1",
                "ts": 1790775641047,
                "modelInfo": {"id": "anthropic/claude-3-5-sonnet", "provider": "anthropic"},
                "metrics": {
                    "inputTokens": 5000,
                    "outputTokens": 800,
                    "cacheReadTokens": 100,
                    "cacheWriteTokens": 20,
                },
            },
            {
                "role": "assistant",
                "id": "msg-2",
                "ts": 1790775642047,
                "modelInfo": {"id": "anthropic/claude-3-5-sonnet", "provider": "anthropic"},
                "metrics": {
                    "inputTokens": 5800,
                    "outputTokens": 900,
                    "cacheReadTokens": 5000,
                    "cacheWriteTokens": 10,
                    "reasoningTokenCount": 50,
                },
            },
            {"role": "user", "id": "msg-user", "ts": 1790775643047},
            {
                "role": "assistant",
                "id": "msg-3",
                "ts": 1790775644047,
                "modelInfo": {"id": "openai/gpt-4o", "provider": "openai"},
                "metrics": {
                    "inputTokens": 3000,
                    "outputTokens": 600,
                    "cacheReadTokens": 5800,
                    "cacheWriteTokens": 5,
                },
            },
        ]
    }
    (session_dir / "sess-cline.json").write_text(json.dumps(meta), encoding="utf-8")
    (session_dir / "sess-cline.messages.json").write_text(json.dumps(messages), encoding="utf-8")


# ----------------------------------------------------------- dsh fixtures


def build_dsh_dir(root: Path) -> None:
    """DeepSeek Harness: zstd-compressed JSONL with model/selection + assistant/message."""
    # The compression backends differ by interpreter: 3.14+ ships stdlib
    # compression.zstd, older supported runtimes only have the optional
    # zstandard package, and without either there is nothing to encode the
    # session with. Raise SkipTest rather than error so the suite stays green
    # on the 3.11 CI runtime.
    try:
        import compression.zstd as zstd
    except ImportError:
        try:
            import zstandard as zstd
        except ImportError:
            raise unittest.SkipTest(
                "no zstd backend on this interpreter (expected on 3.11)"
            ) from None
    session_dir = root / "session-1" / "run-1"
    session_dir.mkdir(parents=True)
    lines = [
        json.dumps(
            {
                "type": "session",
                "data": {"cwd": "D:/work/dsh-project"},
                "time": 1790775641047,
            }
        ),
        json.dumps(
            {
                "type": "model/selection",
                "data": {"provider": "codecraft", "model": "claude-opus-5.5"},
                "time": 1790775641147,
            }
        ),
        json.dumps(
            {
                "type": "assistant/message",
                "id": "dsh-1",
                "time": 1790775641247,
                "data": {
                    "usage": {
                        "inputTokens": 11762,
                        "outputTokens": 114,
                        "totalTokens": 12033,
                        "cacheReadTokens": 157,
                    }
                },
            }
        ),
        json.dumps(
            {
                "type": "assistant/message",
                "id": "dsh-2",
                "time": 1790775642247,
                "data": {
                    "usage": {
                        "inputTokens": 5000,
                        "outputTokens": 500,
                        "totalTokens": 5500,
                        "cacheReadTokens": 0,
                    }
                },
            }
        ),
        json.dumps(
            {
                "type": "assistant/attempt",
                "id": "attempt-1",
                "time": 1790775643247,
                "data": {
                    "usage": {
                        "inputTokens": 0,
                        "outputTokens": 0,
                        "totalTokens": 0,
                        "cacheReadTokens": 0,
                    }
                },
            }
        ),
        "{bad line",
    ]
    compressed = zstd.compress("\n".join(lines).encode("utf-8"))
    (session_dir / "session.v4.jsonl.zstd").write_bytes(compressed)


# ------------------------------------------------------------ parsing


class CollectorParsingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_kilo_parses_usage_rows_and_skips_the_rest(self):
        db_path = self.root / "kilo.db"
        build_kilo_db(db_path)
        events = collectors.collect_kilo(db_path)
        self.assertEqual(len(events), 2)  # usage rows only; user/bad json skipped
        full, zero = events
        self.assertEqual(full.tool, "Kilo")
        self.assertEqual(full.agent, "build")
        self.assertEqual(full.project, "D:/work/repo")
        self.assertEqual(full.provider, "kilo")
        self.assertEqual(full.model, "stepfun/step-3.7-flash:free")
        self.assertEqual(full.total_tokens, 167)
        self.assertEqual(
            (
                full.input_tokens,
                full.output_tokens,
                full.cache_read_tokens,
                full.cache_write_tokens,
                full.reasoning_tokens,
            ),
            (100, 20, 40, 2, 5),
        )
        self.assertTrue(full.exact)
        self.assertTrue(zero.total_tokens == 0)

    def test_pi_parses_session_project_usage_and_malformed_lines(self):
        pi_dir = self.root / "pi"
        build_pi_dir(pi_dir)
        events = collectors.collect_pi(pi_dir)
        self.assertEqual(len(events), 2)  # no-usage message and bad line skipped
        full, zero = events
        self.assertEqual(full.tool, "Pi")
        self.assertEqual(full.source, "pi")
        self.assertEqual(full.project, "D:/work/pi-project")
        self.assertEqual(full.provider, "groq")
        self.assertEqual(full.model, "llama-3.1-8b-instant")
        self.assertEqual(full.total_tokens, 371)
        self.assertEqual(full.cost, 0.5)
        self.assertTrue(full.exact)
        self.assertEqual(zero.total_tokens, 0)

    def test_codex_splits_inclusive_usage_and_tracks_model(self):
        codex_dir = self.root / "codex"
        build_codex_dir(codex_dir)
        events = collectors.collect_codex(codex_dir)
        self.assertEqual(len(events), 1)  # record without usage skipped
        event = events[0]
        self.assertEqual(event.tool, "Codex")
        self.assertEqual(event.provider, "openai")
        self.assertEqual(event.model, "gpt-5.6-terra")
        self.assertEqual(event.project, "D:/work/codex-project")
        self.assertEqual(event.request_id, "resp_abc")
        # input_tokens includes cache, output includes reasoning in the source;
        # the stored split must sum back to the source-reported total.
        self.assertEqual(
            (
                event.input_tokens,
                event.cache_read_tokens,
                event.cache_write_tokens,
                event.output_tokens,
                event.reasoning_tokens,
            ),
            (300, 600, 100, 50, 30),
        )
        self.assertEqual(
            event.input_tokens
            + event.cache_read_tokens
            + event.cache_write_tokens
            + event.output_tokens
            + event.reasoning_tokens,
            1080,
        )
        self.assertTrue(event.exact)

    def test_hermes_rollups_cost_provenance_and_unknown_provider(self):
        hermes_db = self.root / "state.db"
        build_hermes_db(hermes_db)
        events = collectors.collect_hermes(hermes_db)
        self.assertEqual(len(events), 4)
        by_model = {e.model: e for e in events}
        real = by_model["model-y"]
        self.assertEqual(real.tool, "Hermes")
        self.assertEqual(real.provider, "nous")
        self.assertEqual(real.project, "D:/work/hermes-project")
        self.assertEqual(real.cost, 1.25)  # actual cost preferred
        self.assertEqual(real.raw_metadata["requests"], 3)
        self.assertEqual(real.raw_metadata["cost_source"], "invoice")
        est = by_model["model-z"]
        self.assertEqual(est.provider, "unknown")  # empty billing provider
        self.assertIsNone(est.project)  # session cwd was NULL
        self.assertEqual(est.cost, 0.75)  # estimated cost, flagged in metadata
        self.assertEqual(est.raw_metadata["cost_source"], "pricing_table")
        self.assertTrue(all(e.exact for e in events))  # tokens API-counted
        # No pricing result (status NULL/'unknown', both cost columns empty):
        # cost stays None; a fabricated $0.00 would invent money data.
        self.assertIsNone(by_model["model-free"].cost)
        self.assertIsNone(by_model["model-w"].cost)
        # Token data still lands even when cost is unknown.
        self.assertEqual(by_model["model-free"].total_tokens, 58)

    def test_copilot_uses_exclusive_input_details_and_splits_totals(self):
        copilot_dir = self.root / "session-state"
        build_copilot_dir(copilot_dir)
        events = collectors.collect_copilot(copilot_dir)
        self.assertEqual(len(events), 2)  # malformed + non-shutdown lines skipped
        by_model = {e.model: e for e in events}
        details_event = by_model["gpt-5.6-luna"]
        self.assertEqual(details_event.tool, "GitHub Copilot")
        self.assertEqual(details_event.provider, "github-copilot")
        # tokenDetails.input.tokenCount is the vendor's EXCLUSIVE non-cached
        # input (33); it must land directly in input_tokens, not be double-
        # subtracted as if it were the inclusive total (511997).
        self.assertEqual(
            (
                details_event.input_tokens,
                details_event.cache_read_tokens,
                details_event.cache_write_tokens,
                details_event.output_tokens,
                details_event.reasoning_tokens,
            ),
            (33, 436512, 75452, 3935, 1960),
        )
        # Tracker invariant vs the vendor's reported totals.
        self.assertEqual(
            details_event.input_tokens
            + details_event.cache_read_tokens
            + details_event.cache_write_tokens
            + details_event.output_tokens
            + details_event.reasoning_tokens,
            511997 + 5895,
        )
        self.assertEqual(details_event.raw_metadata["requests"], 11)
        self.assertEqual(details_event.raw_metadata["input_total_reported"], 511997)
        self.assertIsNone(details_event.cost)  # request-cost units are not documented
        self.assertTrue(details_event.exact)
        # Without tokenDetails: inclusive inputTokens minus cache sides.
        fallback = by_model["mai-code-1.1-flash"]
        self.assertEqual(
            (
                fallback.input_tokens,
                fallback.cache_read_tokens,
                fallback.cache_write_tokens,
                fallback.output_tokens,
                fallback.reasoning_tokens,
            ),
            (900, 2000, 100, 400, 100),
        )
        self.assertEqual(fallback.total_tokens, 3000 + 500)

    def test_claude_dedupes_duplicate_rids_and_splits_usage(self):
        claude_dir = self.root / "claude"
        project_cwd = build_claude_dir(claude_dir)
        events = collectors.collect_claude(claude_dir)
        # req-1 appears twice (different timestamps) → deduped to one
        # req-2 is separate request; synthetic (no usage) skipped; user skipped
        self.assertEqual(len(events), 2)
        # Find by request_id
        by_rid = {e.request_id: e for e in events}
        e1 = by_rid["req-1"]
        self.assertEqual(e1.tool, "Claude Code")
        self.assertEqual(e1.provider, "openrouter")  # router model parsed; open_router aliased
        self.assertEqual(
            e1.raw_metadata["model_raw"], "anthropic/open_router/google/gemma-4-26b-a4b-it:free"
        )
        self.assertEqual(e1.model, "google/gemma-4-26b-a4b-it:free")
        self.assertEqual(e1.project, project_cwd)
        # Anthropic: input excludes cache; output includes thinking
        self.assertEqual(e1.input_tokens, 22298)
        self.assertEqual(e1.cache_read_tokens, 1234)
        self.assertEqual(e1.cache_write_tokens, 567)
        self.assertEqual(e1.reasoning_tokens, 210)
        self.assertEqual(e1.output_tokens, 892 - 210)
        self.assertEqual(e1.total_tokens, 22298 + 682 + 1234 + 567 + 210)
        self.assertTrue(e1.exact)
        e2 = by_rid["req-2"]
        self.assertEqual(e2.provider, "anthropic")  # plain model
        self.assertEqual(e2.model, "claude-sonnet-4-5")
        self.assertEqual(e2.input_tokens, 5000)
        self.assertEqual(e2.output_tokens, 1200)
        self.assertEqual(e2.total_tokens, 6200)
        self.assertTrue(e2.exact)
        self.assertIsNone(e2.cost)  # live store carries no costUSD field

    def test_claude_skips_synthetic_zero_usage_rows(self):
        # Real stores attach zero-usage blocks to <synthetic> placeholder rows
        # (client error placeholders); they are not API usage and must be
        # skipped, not recorded as zero-valued events.
        claude_dir = self.root / "claude"
        build_claude_dir(claude_dir)
        events = collectors.collect_claude(claude_dir)
        self.assertEqual(len(events), 2)
        self.assertNotIn("<synthetic>", [(e.model or "") for e in events])
        self.assertEqual(
            [e.total_tokens for e in events if e.total_tokens == 0],
            [],  # no zero-usage rows survived
        )

    def test_claude_dedupe_prefers_records_that_carry_usage(self):
        # A rid group whose earliest copy lacks usage must not swallow the
        # usage-bearing sibling copied into another session file.
        claude_dir = self.root / "claude-dedupe"
        project_dir = claude_dir / "proj" / "session-1"
        project_dir.mkdir(parents=True)
        bare = {
            "type": "assistant",
            "requestId": "req-9",
            "timestamp": "2026-10-06T09:00:00.000Z",
            "cwd": "D:/work/p",
            "model": "claude-sonnet-4-5",
            "message": {"role": "assistant", "content": "placeholder"},
        }
        with_usage = {
            "type": "assistant",
            "requestId": "req-9",
            "timestamp": "2026-10-06T09:00:01.000Z",
            "cwd": "D:/work/p",
            "model": "claude-sonnet-4-5",
            "message": {
                "role": "assistant",
                "usage": {
                    "input_tokens": 100,
                    "cache_read_input_tokens": 0,
                    "cache_creation_input_tokens": 0,
                    "output_tokens": 40,
                    "output_tokens_details": {"thinking_tokens": 0},
                },
            },
        }
        # Earlier file gets the usage-less copy first (rglob sorted order).
        (project_dir / "a.jsonl").write_text(json.dumps(bare) + "\n", encoding="utf-8")
        (project_dir / "b.jsonl").write_text(json.dumps(with_usage) + "\n", encoding="utf-8")
        events = collectors.collect_claude(claude_dir)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].input_tokens, 100)
        self.assertEqual(events[0].request_id, "req-9")

    def test_cline_splits_inclusive_input_and_tracks_model(self):
        cline_dir = self.root / "cline"
        build_cline_dir(cline_dir)
        events = collectors.collect_cline(cline_dir)
        # 3 assistant messages with metrics (msg-user skipped)
        self.assertEqual(len(events), 3)
        e1, e2, e3 = events
        # msg-1: input=5000, cr=100, cw=20 → input_excl=4880
        self.assertEqual(e1.tool, "Cline")
        self.assertEqual(e1.provider, "anthropic")
        self.assertEqual(e1.model, "anthropic/claude-3-5-sonnet")
        self.assertEqual(e1.project, "D:/work/cline-project")
        self.assertEqual(e1.input_tokens, 4880)
        self.assertEqual(e1.cache_read_tokens, 100)
        self.assertEqual(e1.cache_write_tokens, 20)
        self.assertEqual(e1.output_tokens, 800)
        self.assertEqual(e1.reasoning_tokens, 0)
        self.assertEqual(e1.total_tokens, 5800)
        self.assertTrue(e1.exact)
        # msg-2: input=5800, cr=5000, cw=10, reasoning=50 → input_excl=790, out_excl=850
        self.assertEqual(e2.input_tokens, 790)
        self.assertEqual(e2.cache_read_tokens, 5000)
        self.assertEqual(e2.cache_write_tokens, 10)
        self.assertEqual(e2.output_tokens, 850)
        self.assertEqual(e2.reasoning_tokens, 50)
        self.assertEqual(e2.total_tokens, 6700)
        # msg-3: different model/provider
        self.assertEqual(e3.provider, "openai")
        self.assertEqual(e3.model, "openai/gpt-4o")
        self.assertEqual(e3.input_tokens, 0)  # max(3000-5800-5, 0) = 0 (input < cacheRead!)
        # input_excl clamped at 0 when cacheRead > input
        self.assertEqual(e3.cache_read_tokens, 5800)
        self.assertEqual(e3.output_tokens, 600)

    def test_dsh_uses_file_order_provider_model_and_verifies_totals(self):
        dsh_dir = self.root / "dsh"
        build_dsh_dir(dsh_dir)
        events = collectors.collect_dsh(dsh_dir)
        # 2 assistant/message records with usage; attempt + bad line skipped
        self.assertEqual(len(events), 2)
        e1, e2 = events
        self.assertEqual(e1.tool, "DeepSeek Harness")
        self.assertEqual(e1.provider, "codecraft")
        self.assertEqual(e1.model, "claude-opus-5.5")
        self.assertEqual(e1.project, "D:/work/dsh-project")
        self.assertEqual(e1.request_id, "dsh-1")
        self.assertEqual(e1.input_tokens, 11762)
        self.assertEqual(e1.output_tokens, 114)
        self.assertEqual(e1.cache_read_tokens, 157)
        self.assertEqual(e1.cache_write_tokens, 0)
        self.assertEqual(e1.reasoning_tokens, 0)
        self.assertEqual(e1.total_tokens, 12033)
        self.assertTrue(e1.exact)
        e2 = events[1]
        self.assertEqual(e2.request_id, "dsh-2")
        self.assertEqual(e2.total_tokens, 5500)

    def test_dsh_corrupt_session_does_not_discard_other_events(self):
        """A corrupt zstd session must not lose every DSH event for the sync.

        collect_dsh's ``except CollectorError`` branch is commented "Record as
        error and continue other files" but re-raises, and a decoder error is
        not caught at all, so one damaged session aborts the whole collector.
        """
        dsh_dir = self.root / "dsh"
        build_dsh_dir(dsh_dir)
        corrupt_dir = dsh_dir / "session-2" / "run-1"
        corrupt_dir.mkdir(parents=True)
        (corrupt_dir / "session.v4.jsonl.zstd").write_bytes(b"not zstd at all")

        events = collectors.collect_dsh(dsh_dir)

        # Both assistant/message records from the healthy session survive.
        self.assertEqual(len(events), 2)

    def test_dsh_without_decoder_is_a_collector_error(self):
        """No zstd decoder at all is a source-level error, not an empty success."""
        dsh_dir = self.root / "dsh"
        session_dir = dsh_dir / "session-1" / "run-1"
        session_dir.mkdir(parents=True)
        (session_dir / "session.v4.jsonl.zstd").write_bytes(b"anything")

        with mock.patch.object(
            collectors,
            "_decompress_zstd",
            side_effect=collectors.CollectorError("no zstd decoder available"),
        ):
            with self.assertRaises(collectors.CollectorError):
                collectors.collect_dsh(dsh_dir)


# ------------------------------------------------------------- dedup


class CrossSourceDedupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conn = db.connect(Path(self.tmp.name) / "test.db")
        self.addCleanup(self.conn.close)

    @staticmethod
    def _event(*, source, tool, timestamp, request_id, agent=None):
        return normalize_event(
            timestamp=timestamp,
            provider="openrouter",
            agent=agent,
            tool=tool,
            model="z-ai/glm-5",
            input_tokens=1000,
            output_tokens=200,
            cache_read_tokens=50,
            reasoning_tokens=25,
            exact=True,
            source=source,
            request_id=request_id,
        )

    def test_same_request_seen_by_two_sources_counts_once(self):
        first = self._event(
            source="pi",
            tool="Pi",
            timestamp="2026-10-06T10:00:00.100Z",
            request_id="pi-1",
        )
        second = self._event(
            source="opencode",
            tool="OpenCode",
            timestamp="2026-10-06T10:00:00.900Z",
            request_id="oc-1",
        )
        self.assertNotEqual(first.id, second.id)  # ids are source-scoped
        self.assertEqual(first.dedup_key, second.dedup_key)  # content identity
        self.assertEqual(db.insert_events(self.conn, [first]), (1, 0, 0))
        self.assertEqual(db.insert_events(self.conn, [second]), (0, 0, 1))
        totals = db.totals(self.conn)
        self.assertEqual(totals["events"], 1)
        self.assertEqual(totals["total_tokens"], 1275)
        # first-seen attribution wins
        self.assertEqual(db.breakdown(self.conn, "tool"), [("Pi", 1275, 1)])

    def test_content_dedup_is_order_independent(self):
        second = self._event(
            source="opencode",
            tool="OpenCode",
            timestamp="2026-10-06T10:00:00.900Z",
            request_id="oc-1",
        )
        first = self._event(
            source="pi",
            tool="Pi",
            timestamp="2026-10-06T10:00:00.100Z",
            request_id="pi-1",
        )
        db.insert_events(self.conn, [second, first])
        self.assertEqual(db.totals(self.conn)["events"], 1)
        self.assertEqual(db.breakdown(self.conn, "tool"), [("OpenCode", 1275, 1)])

    def test_dedup_fills_missing_tool_attribution(self):
        provider_side = self._event(
            source="openrouter",
            tool=None,
            timestamp="2026-10-06T10:00:00.100Z",
            request_id=None,
        )
        agent_side = self._event(
            source="kilo",
            tool="Kilo",
            timestamp="2026-10-06T10:00:00.600Z",
            request_id="kilo-7",
            agent="plan",
        )
        self.assertEqual(db.insert_events(self.conn, [provider_side]), (1, 0, 0))
        self.assertEqual(db.insert_events(self.conn, [agent_side]), (0, 1, 0))
        self.assertEqual(db.totals(self.conn)["events"], 1)
        self.assertEqual(db.breakdown(self.conn, "tool"), [("Kilo", 1275, 1)])

    def test_zero_usage_rows_stay_distinct(self):
        # Zero rows carry no tokens to double-count; merging them would
        # undercount requests, so each source event stays its own row.
        first = normalize_event(
            timestamp="2026-10-06T10:00:00.100Z",
            provider="groq",
            model="m",
            exact=True,
            source="pi",
            tool="Pi",
            request_id="z1",
        )
        second = normalize_event(
            timestamp="2026-10-06T10:00:00.200Z",
            provider="groq",
            model="m",
            exact=True,
            source="opencode",
            tool="OpenCode",
            request_id="z2",
        )
        self.assertNotEqual(first.dedup_key, second.dedup_key)
        db.insert_events(self.conn, [first, second])
        self.assertEqual(db.totals(self.conn)["events"], 2)

    def test_same_source_distinct_requests_with_identical_tokens_not_merged(self):
        a = self._event(
            source="pi", tool="Pi", timestamp="2026-10-06T10:00:00.100Z", request_id="r1"
        )
        b = self._event(
            source="pi", tool="Pi", timestamp="2026-10-06T10:00:00.400Z", request_id="r2"
        )
        self.assertEqual(db.insert_events(self.conn, [a, b]), (2, 0, 0))
        self.assertEqual(db.totals(self.conn)["events"], 2)


# -------------------------------------------------------- aggregation


class AggregationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conn = db.connect(Path(self.tmp.name) / "test.db")
        self.addCleanup(self.conn.close)
        rows = [
            # tool, provider, model, input, output
            ("OpenCode", "openrouter", "glm-5", 100, 10),
            ("OpenCode", "openrouter", "glm-5", 50, 5),
            ("Oh My Pi", "omp-zen", "mimo-flash", 400, 40),
            ("Hermes", "nous", "model-y", 1000, 100),
        ]
        for index, (tool, provider, model, inp, out) in enumerate(rows):
            event = normalize_event(
                timestamp=f"2026-10-05T10:00:0{index}.000Z",
                provider=provider,
                model=model,
                tool=tool,
                exact=True,
                source="manual",
                input_tokens=inp,
                output_tokens=out,
            )
            db.insert_events(self.conn, [event])

    def test_breakdown_by_tool(self):
        result = dict((key, total) for key, total, _events in db.breakdown(self.conn, "tool"))
        self.assertEqual(result["OpenCode"], 165)
        self.assertEqual(result["Oh My Pi"], 440)
        self.assertEqual(result["Hermes"], 1100)

    def test_breakdown_by_provider(self):
        result = dict((key, total) for key, total, _events in db.breakdown(self.conn, "provider"))
        self.assertEqual(result["openrouter"], 165)
        self.assertEqual(result["omp-zen"], 440)
        self.assertEqual(result["nous"], 1100)

    def test_breakdown_by_model(self):
        result = dict((key, total) for key, total, _events in db.breakdown(self.conn, "model"))
        self.assertEqual(result["glm-5"], 165)
        self.assertEqual(result["mimo-flash"], 440)
        self.assertEqual(result["model-y"], 1100)

    def test_time_window_filters_and_exact_split(self):
        recent = normalize_event(
            timestamp="2026-10-06T10:00:00.000Z",
            provider="kilo",
            model="step",
            tool="Kilo",
            exact=False,
            source="manual",
            input_tokens=1000000,
        )
        db.insert_events(self.conn, [recent])
        window = db.totals(self.conn, since="2026-10-06")
        self.assertEqual(window["events"], 1)
        self.assertEqual(window["total_tokens"], 1000000)
        self.assertEqual(window["estimated_tokens"], 1000000)
        self.assertEqual(window["exact_tokens"], 0)
        lifetime = db.totals(self.conn)
        self.assertEqual(lifetime["events"], 5)
        self.assertEqual(lifetime["exact_events"], 4)


# ------------------------------------------------------------ sync_all


class SyncAllTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.conn = db.connect(self.root / "test.db")
        self.addCleanup(self.conn.close)

    def test_partial_failure_is_isolated_and_recorded(self):
        kilo_db = self.root / "kilo.db"
        build_kilo_db(kilo_db)
        registry = [
            collectors.Collector(
                "kilo", "Kilo", "exact", "agent", lambda: kilo_db, collectors.collect_kilo
            ),
            collectors.Collector(
                "ghost", "Ghost Agent", "exact", "agent", lambda: None, collectors.collect_kilo
            ),
            collectors.Collector(
                "openrouter",
                "OpenRouter",
                "unavailable",
                "provider",
                unavailable_reason="activity API returned HTTP 403",
            ),
        ]
        with mock.patch.object(collectors, "REGISTRY", registry):
            results = collectors.sync_all(self.conn)
        self.assertEqual(results["kilo"]["status"], "ok")
        self.assertEqual(results["kilo"]["stored"], 2)
        self.assertEqual(results["ghost"]["status"], "error")
        self.assertIn("not found", results["ghost"]["error"])
        self.assertEqual(results["openrouter"]["status"], "unavailable")
        statuses = {row["source"]: row for row in db.collector_statuses(self.conn)}
        self.assertEqual(statuses["kilo"]["capability"], "exact")
        self.assertEqual(statuses["kilo"]["error"], None)
        self.assertEqual(statuses["kilo"]["events"], 2)
        self.assertIsNotNone(statuses["kilo"]["last_sync"])
        self.assertEqual(statuses["ghost"]["capability"], "error")
        self.assertIn("not found", statuses["ghost"]["error"])
        # A transient collection failure is an error, not a designed
        # "unavailable": the coverage indicator must not claim the source was
        # audited and found without usable data.
        self.assertNotEqual(statuses["ghost"]["capability"], "unavailable")
        # a failed collector leaves other collectors' data untouched
        self.assertEqual(db.totals(self.conn)["events"], 2)

    def test_dsh_partial_file_error_is_recorded_without_losing_events(self):
        """A corrupt DSH session stores the healthy session's events and reports the error."""
        dsh_dir = self.root / "dsh"
        build_dsh_dir(dsh_dir)
        corrupt_dir = dsh_dir / "session-2" / "run-1"
        corrupt_dir.mkdir(parents=True)
        corrupt = corrupt_dir / "session.v4.jsonl.zstd"
        corrupt.write_bytes(b"not zstd at all")
        registry = [
            collectors.Collector(
                "dsh", "DeepSeek Harness", "exact", "agent", lambda: dsh_dir, collectors.collect_dsh
            ),
        ]
        with mock.patch.object(collectors, "REGISTRY", registry):
            results = collectors.sync_all(self.conn)

        self.assertEqual(results["dsh"]["status"], "error")
        self.assertIn(str(corrupt), results["dsh"]["error"])
        self.assertEqual(results["dsh"]["inserted"], 2)
        self.assertEqual(results["dsh"]["stored"], 2)
        # The healthy session's events are in the database...
        self.assertEqual(db.totals(self.conn)["events"], 2)
        # ...and the unreadable file is reported, not silently dropped.
        statuses = {row["source"]: row for row in db.collector_statuses(self.conn)}
        self.assertEqual(statuses["dsh"]["capability"], "error")
        self.assertIn(str(corrupt), statuses["dsh"]["error"])

    def test_cancel_stops_before_the_next_collector(self):
        cancel = threading.Event()
        calls = []

        def first(_path):
            calls.append("first")
            cancel.set()
            return []

        def second(_path):
            calls.append("second")
            return []

        registry = [
            collectors.Collector("one", "One", "exact", "agent", lambda: Path("."), first),
            collectors.Collector("two", "Two", "exact", "agent", lambda: Path("."), second),
        ]
        with mock.patch.object(collectors, "REGISTRY", registry):
            results = collectors.sync_all(self.conn, cancel=cancel)
        self.assertEqual(calls, ["first"])
        self.assertEqual(set(results), {"one"})

    def test_repeated_sync_is_idempotent(self):
        kilo_db = self.root / "kilo.db"
        build_kilo_db(kilo_db)
        registry = [
            collectors.Collector(
                "kilo", "Kilo", "exact", "agent", lambda: kilo_db, collectors.collect_kilo
            ),
        ]
        with mock.patch.object(collectors, "REGISTRY", registry):
            first = collectors.sync_all(self.conn)
            second = collectors.sync_all(self.conn)
        self.assertEqual(first["kilo"]["inserted"], 2)
        self.assertEqual(second["kilo"]["inserted"], 0)
        self.assertEqual(second["kilo"]["unchanged"], 2)
        self.assertEqual(db.totals(self.conn)["events"], 2)
        # historical scan: every sync re-reads full history, not deltas
        statuses = db.collector_statuses(self.conn)
        self.assertEqual(statuses[0]["events"], 2)

    def test_success_clears_a_previous_error(self):
        registry_fail = [
            collectors.Collector(
                "kilo", "Kilo", "exact", "agent", lambda: None, collectors.collect_kilo
            ),
        ]
        with mock.patch.object(collectors, "REGISTRY", registry_fail):
            collectors.sync_all(self.conn)
        statuses = {r["source"]: r for r in db.collector_statuses(self.conn)}
        self.assertIsNotNone(statuses["kilo"]["error"])
        self.assertIsNone(statuses["kilo"]["last_sync"])
        self.assertEqual(statuses["kilo"]["capability"], "error")

        kilo_db = self.root / "kilo.db"
        build_kilo_db(kilo_db)
        registry_ok = [
            collectors.Collector(
                "kilo", "Kilo", "exact", "agent", lambda: kilo_db, collectors.collect_kilo
            ),
        ]
        with mock.patch.object(collectors, "REGISTRY", registry_ok):
            collectors.sync_all(self.conn)
        statuses = {r["source"]: r for r in db.collector_statuses(self.conn)}
        self.assertIsNone(statuses["kilo"]["error"])
        self.assertIsNotNone(statuses["kilo"]["last_sync"])
        self.assertEqual(statuses["kilo"]["events"], 2)
        # The source's own declared capability returns after success.
        self.assertEqual(statuses["kilo"]["capability"], "exact")

    def test_finder_for_local_share_kilo_database(self):
        """Real Kilo installs keep the DB at ~/.local/share/kilo/kilo.db."""
        fake_home = self.root / "home"
        kilo_dir = fake_home / ".local" / "share" / "kilo"
        kilo_dir.mkdir(parents=True)
        kilo_db = kilo_dir / "kilo.db"
        kilo_db.write_bytes(b"")  # existence is all find_kilo checks
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KILO_DB", None)
            os.environ.pop(config.ENV_VAR, None)
            with mock.patch.object(config, "config_file", lambda: self.root / "config.json"):
                with mock.patch.object(collectors, "_user_home", lambda: fake_home):
                    self.assertEqual(collectors.find_kilo(), kilo_db)


# ------------------------------------------- data directory configuration


class DataDirConfigurationTest(unittest.TestCase):
    """The collected-agent tree root is configured, never hardcoded."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        # Never read the developer's real setting or config file.
        saved = {
            key: os.environ.pop(key) for key in (config.ENV_VAR, "KILO_DB") if key in os.environ
        }
        self.addCleanup(lambda: os.environ.update(saved))
        self.real_config_file = config.config_file
        patcher = mock.patch.object(config, "config_file", lambda: self.root / "config.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_environment_variable_selects_the_data_trees(self):
        trees = self.root / "collected"
        kilo_db = trees / "kilo" / "home" / "share" / "kilo.db"
        kilo_db.parent.mkdir(parents=True)
        kilo_db.write_bytes(b"")
        with mock.patch.dict(os.environ, {config.ENV_VAR: str(trees)}):
            with mock.patch.object(collectors, "_user_home", lambda: self.root / "home"):
                self.assertEqual(collectors.find_kilo(), kilo_db)

    def test_config_file_is_used_when_the_variable_is_unset(self):
        trees = self.root / "collected"
        trees.mkdir()
        (self.root / "config.json").write_text(
            json.dumps({"data_dir": str(trees)}), encoding="utf-8"
        )
        self.assertEqual(config.data_dir(), trees)

    def test_environment_variable_wins_over_the_config_file(self):
        from_env = self.root / "from-env"
        from_file = self.root / "from-file"
        from_env.mkdir()
        from_file.mkdir()
        (self.root / "config.json").write_text(
            json.dumps({"data_dir": str(from_file)}), encoding="utf-8"
        )
        with mock.patch.dict(os.environ, {config.ENV_VAR: str(from_env)}):
            self.assertEqual(config.data_dir(), from_env)

    def test_home_directory_is_the_last_resort(self):
        with mock.patch.object(config.Path, "home", lambda: self.root):
            self.assertEqual(config.data_dir(), self.root)

    def test_missing_configured_directory_names_the_setting(self):
        missing = self.root / "gone"
        with mock.patch.dict(os.environ, {config.ENV_VAR: str(missing)}):
            with self.assertRaises(config.ConfigError) as caught:
                config.data_dir()
        message = str(caught.exception)
        self.assertIn(config.ENV_VAR, message)
        self.assertIn("gone", message)

    def test_config_file_prefers_appdata_over_xdg_on_windows(self):
        env = {"APPDATA": str(self.root / "roaming"), "XDG_CONFIG_HOME": str(self.root / "xdg")}
        with mock.patch.dict(os.environ, env):
            with mock.patch.object(config, "_is_windows", lambda: True):
                self.assertEqual(
                    self.real_config_file(),
                    self.root / "roaming" / "ai-token-tracker" / "config.json",
                )
            with mock.patch.object(config, "_is_windows", lambda: False):
                self.assertEqual(
                    self.real_config_file(),
                    self.root / "xdg" / "ai-token-tracker" / "config.json",
                )

    def test_malformed_config_file_is_reported(self):
        (self.root / "config.json").write_text("{not json", encoding="utf-8")
        with self.assertRaises(config.ConfigError) as caught:
            config.data_dir()
        self.assertIn("config.json", str(caught.exception))

    def test_misconfigured_data_dir_does_not_hide_an_agent_in_its_home_location(self):
        home = self.root / "home"
        kilo_db = home / ".kilo" / "share" / "kilo.db"
        kilo_db.parent.mkdir(parents=True)
        build_kilo_db(kilo_db)
        conn = db.connect(self.root / "test.db")
        self.addCleanup(conn.close)
        registry = [
            collectors.Collector(
                "kilo", "Kilo", "exact", "agent", collectors.find_kilo, collectors.collect_kilo
            ),
            collectors.Collector(
                "codex", "Codex", "exact", "agent", collectors.find_codex, collectors.collect_codex
            ),
        ]
        with (
            mock.patch.dict(os.environ, {config.ENV_VAR: str(self.root / "typo")}),
            mock.patch.object(collectors, "_user_home", lambda: home),
            mock.patch.object(collectors, "REGISTRY", registry),
        ):
            os.environ.pop("CODEX_SESSIONS", None)
            results = collectors.sync_all(conn)
        self.assertEqual(results["kilo"]["status"], "ok")
        self.assertEqual(results["kilo"]["stored"], 2)
        # A source found nowhere still names the bad setting.
        self.assertEqual(results["codex"]["status"], "error")
        self.assertIn(config.ENV_VAR, results["codex"]["error"])

    def test_misconfigured_data_dir_is_recorded_as_a_sync_error(self):
        empty_home = self.root / "empty-home"
        empty_home.mkdir()
        conn = db.connect(self.root / "test.db")
        self.addCleanup(conn.close)
        registry = [
            collectors.Collector(
                "kilo", "Kilo", "exact", "agent", collectors.find_kilo, collectors.collect_kilo
            ),
        ]
        with (
            mock.patch.dict(os.environ, {config.ENV_VAR: str(self.root / "gone")}),
            mock.patch.object(collectors, "_user_home", lambda: empty_home),
            mock.patch.object(collectors, "REGISTRY", registry),
        ):
            os.environ.pop("KILO_DB", None)
            results = collectors.sync_all(conn)
        self.assertEqual(results["kilo"]["status"], "error")
        self.assertIn(config.ENV_VAR, results["kilo"]["error"])


# ------------------------------------------------- pre-ad73f30 upgrade


def _renormalize(event, **changes):
    """The event as a collector with different semantics would have built it."""
    fields = {
        "timestamp": event.timestamp,
        "provider": event.provider,
        "source": event.source,
        "input_tokens": event.input_tokens,
        "output_tokens": event.output_tokens,
        "cache_read_tokens": event.cache_read_tokens,
        "cache_write_tokens": event.cache_write_tokens,
        "reasoning_tokens": event.reasoning_tokens,
        "cost": event.cost,
        "exact": event.exact,
        "agent": event.agent,
        "tool": event.tool,
        "model": event.model,
        "project": event.project,
        "request_id": event.request_id,
        "raw_metadata": event.raw_metadata,
    }
    fields.update(changes)
    return normalize_event(**fields)


class UpgradeRekeyTest(unittest.TestCase):
    """A usage.db written before ad73f30 must not double-count on resync.

    That commit changed the claude provider spelling, the hermes missing-cost
    value and the copilot input source, all of which feed the event id.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        build_hermes_db(self.root / "state.db")
        build_copilot_dir(self.root / "session-state")
        project = self.root / "claude" / "p1"
        project.mkdir(parents=True)
        records = [
            {
                "type": "assistant",
                "requestId": "req_A",
                "timestamp": "2026-10-20T10:00:00Z",
                "cwd": "/w",
                "message": {
                    "model": "anthropic/open_router/anthropic/claude-sonnet-4.5",
                    "usage": {"input_tokens": 100, "output_tokens": 50},
                },
            },
            {
                "type": "assistant",
                "requestId": "req_B",
                "timestamp": "2026-10-20T10:01:00Z",
                "cwd": "/w",
                "message": {
                    "model": "anthropic/OpenRouter/openai/gpt-5",
                    "usage": {"input_tokens": 7, "output_tokens": 3},
                },
            },
        ]
        (project / "s.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in records), encoding="utf-8"
        )
        self.kilo_db = self.root / "kilo.db"
        build_kilo_db(self.kilo_db)

    def current(self):
        return {
            "claude": collectors.collect_claude(self.root / "claude"),
            "hermes": collectors.collect_hermes(self.root / "state.db"),
            "copilot": collectors.collect_copilot(self.root / "session-state"),
            "kilo": collectors.collect_kilo(self.kilo_db),
        }

    def legacy(self):
        """The same sources as the pre-ad73f30 collectors stored them."""
        now = self.current()
        old_claude = []
        for event, raw in zip(now["claude"], ("open_router", "OpenRouter"), strict=True):
            self.assertEqual(event.provider, "openrouter")
            old_claude.append(_renormalize(event, provider=raw))
        old_claude.append(
            normalize_event(
                timestamp="2026-10-20T10:02:00Z",
                provider="anthropic",
                source="claude",
                tool="Claude Code",
                model="<synthetic>",
                exact=True,
                request_id="req_S",
            )
        )
        old_hermes = [
            _renormalize(e, cost=0.0 if e.cost is None else e.cost) for e in now["hermes"]
        ]
        # Old copilot input: (tokenDetails.input.tokenCount or inputTokens)
        # minus cache, clamped at zero, recomputed from the fixture file.
        old_input = {}
        for line in (
            (self.root / "session-state" / "uuid-fixture" / "events.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ):
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            for model, m in (obj.get("data") or {}).get("modelMetrics", {}).items():
                u = m["usage"]
                base = ((m.get("tokenDetails") or {}).get("input") or {}).get("tokenCount")
                base = base or u["inputTokens"]
                old_input[model] = max(base - u["cacheReadTokens"] - u["cacheWriteTokens"], 0)
        old_copilot = []
        for event in now["copilot"]:
            meta = dict(event.raw_metadata)
            meta.pop("input_total_reported")
            old_copilot.append(
                _renormalize(event, input_tokens=old_input[event.model], raw_metadata=meta)
            )
        self.assertNotEqual(
            {e.id for e in old_copilot},
            {e.id for e in now["copilot"]},
            "fixture must exercise a copilot id change",
        )
        return {
            "claude": old_claude,
            "hermes": old_hermes,
            "copilot": old_copilot,
            "kilo": now["kilo"],
        }

    def write_legacy_db(self, path, *, extra=()):
        conn = db.connect(path)
        for events in self.legacy().values():
            db.insert_events(conn, events)
        for events in extra:
            db.insert_events(conn, events)
        conn.execute("PRAGMA user_version = 0")
        conn.execute("DELETE FROM pending_resync")
        conn.commit()
        conn.close()

    def resync(self, conn):
        registry = [
            collectors.Collector(
                src, src, "exact", "agent", lambda: Path("."), lambda _p, e=events: e
            )
            for src, events in self.current().items()
        ]
        with mock.patch.object(collectors, "REGISTRY", registry):
            results = collectors.sync_all(conn)
        self.assertTrue(all(r["status"] == "ok" for r in results.values()), results)

    @staticmethod
    def rows(conn):
        return sorted(tuple(r) for r in conn.execute("SELECT * FROM events"))

    def fresh_rows(self):
        conn = db.connect(self.root / "fresh.db")
        self.addCleanup(conn.close)
        self.resync(conn)
        return self.rows(conn)

    def test_resync_after_upgrade_matches_a_fresh_database(self):
        self.write_legacy_db(self.root / "old.db")
        conn = db.connect(self.root / "old.db")
        self.addCleanup(conn.close)
        self.resync(conn)
        self.assertEqual(self.rows(conn), self.fresh_rows())
        by_source = dict(conn.execute("SELECT source, COUNT(*) FROM events GROUP BY source"))
        self.assertEqual(by_source, {"claude": 2, "hermes": 4, "copilot": 2, "kilo": 2})
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM pending_resync").fetchone()[0], 0)
        # A second sync changes nothing.
        before = self.rows(conn)
        self.resync(conn)
        self.assertEqual(self.rows(conn), before)

    def test_migration_keeps_history_whose_source_is_gone_and_skips_other_sources(self):
        self.write_legacy_db(self.root / "old.db")
        raw = sqlite3.connect(self.root / "old.db")
        kilo_before = sorted(raw.execute("SELECT * FROM events WHERE source = 'kilo'"))
        raw.close()
        conn = db.connect(self.root / "old.db")
        self.addCleanup(conn.close)
        # No resync: claude/hermes are re-keyed in place, copilot rows wait
        # for their source, kilo is byte-for-byte untouched.
        current = self.current()
        ids = {r[0] for r in conn.execute("SELECT id FROM events")}
        for src in ("claude", "hermes"):
            self.assertLessEqual({e.id for e in current[src]}, ids, src)
        self.assertEqual(
            sorted(tuple(r) for r in conn.execute("SELECT * FROM events WHERE source = 'kilo'")),
            [tuple(r) for r in kilo_before],
        )
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM events WHERE source = 'copilot'").fetchone()[0], 2
        )
        # Reopening does not run the migration again.
        conn.close()
        conn = db.connect(self.root / "old.db")
        self.addCleanup(conn.close)
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)

    def test_database_already_double_counted_by_a_resync_is_repaired(self):
        current = self.current()
        self.write_legacy_db(
            self.root / "old.db",
            extra=[current["claude"], current["hermes"], current["copilot"]],
        )
        conn = db.connect(self.root / "old.db")
        self.addCleanup(conn.close)
        self.resync(conn)
        self.assertEqual(self.rows(conn), self.fresh_rows())


class ClaudeNoRequestIdTest(unittest.TestCase):
    """A Claude record without a requestId must keep one id across scans.

    It used to be stored as request_id '__no_rid_<n>', its position among the
    scan's request ids, so a <synthetic> record that pre-ad73f30 code counted
    (or any new earlier record or file) shifted n and a resync stored the
    same record a second time.
    """

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / "claude" / "p1"
        self.project.mkdir(parents=True)
        self.synthetic = {
            "type": "assistant",
            "timestamp": "2026-10-20T10:00:00.000Z",
            "cwd": "/w",
            "message": {"model": "<synthetic>", "usage": {"input_tokens": 0, "output_tokens": 0}},
        }
        self.no_rid = {
            "type": "assistant",
            "timestamp": "2026-10-20T10:01:00.000Z",
            "cwd": "/w",
            "message": {
                "model": "claude-sonnet-4-5",
                "usage": {"input_tokens": 300, "output_tokens": 30},
            },
        }

    def write(self, name, records):
        (self.project / name).write_text(
            "".join(json.dumps(r) + "\n" for r in records), encoding="utf-8"
        )

    def stored(self, conn):
        return conn.execute(
            "SELECT COUNT(*), SUM(total_tokens) FROM events WHERE source = 'claude'"
        ).fetchone()

    def test_id_does_not_depend_on_earlier_records(self):
        self.write("b.jsonl", [self.no_rid])
        first = collectors.collect_claude(self.root / "claude")
        self.write(
            "a.jsonl",
            [{**self.no_rid, "requestId": "req_new", "timestamp": "2026-10-20T09:00:00.000Z"}],
        )
        second = collectors.collect_claude(self.root / "claude")
        self.assertIn(first[0].id, {event.id for event in second})
        self.assertIsNone(first[0].request_id)

    def test_upgraded_row_with_positional_request_id_is_not_double_counted(self):
        # Pre-ad73f30 code counted the <synthetic> record as by_rid entry 0,
        # so the real record was stored as __no_rid_1.
        self.write("s.jsonl", [self.synthetic, self.no_rid])
        legacy = normalize_event(
            timestamp=self.no_rid["timestamp"],
            provider="anthropic",
            source="claude",
            tool="Claude Code",
            model="claude-sonnet-4-5",
            project="/w",
            input_tokens=300,
            output_tokens=30,
            exact=True,
            request_id="__no_rid_1",
        )
        for version in (0, 1):
            with self.subTest(user_version=version):
                path = self.root / f"old{version}.db"
                conn = db.connect(path)
                db.insert_events(conn, [legacy])
                conn.execute(f"PRAGMA user_version = {version}")
                conn.commit()
                conn.close()
                conn = db.connect(path)
                self.addCleanup(conn.close)
                db.insert_events(conn, collectors.collect_claude(self.root / "claude"))
                self.assertEqual(tuple(self.stored(conn)), (1, 330))
                self.assertEqual(
                    conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION
                )


# ----------------------------------------------------- legacy imports


class LegacyExportCompatTest(unittest.TestCase):
    """Exports written before tool/dedup_key existed must still import."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conn = db.connect(Path(self.tmp.name) / "test.db")
        self.addCleanup(self.conn.close)

    def test_legacy_csv_header_imports(self):
        legacy_header = [c for c in EVENT_COLUMNS if c not in ("tool", "dedup_key")]
        self.assertNotIn("tool", legacy_header)
        path = Path(self.tmp.name) / "legacy.csv"
        row = {
            "id": "legacy-1",
            "timestamp": "2026-10-06T10:00:00.000Z",
            "provider": "openrouter",
            "agent": "build",
            "model": "glm-5",
            "project": "D:/work",
            "input_tokens": "100",
            "output_tokens": "20",
            "cache_read_tokens": "10",
            "cache_write_tokens": "0",
            "reasoning_tokens": "5",
            "total_tokens": "135",
            "cost": "0.1",
            "exact": "1",
            "source": "opencode",
            "request_id": "msg_1",
            "raw_metadata": "{}",
        }
        with open(path, "w", newline="", encoding="utf-8") as handle:
            handle.write(",".join(legacy_header) + "\n")
            handle.write(",".join(str(row[c]) for c in legacy_header) + "\n")
        self.assertEqual(db.import_csv(self.conn, path), (1, 0, 0))
        event = db.all_events(self.conn)[0]
        self.assertEqual(event.tool, "OpenCode")  # inferred from source map
        self.assertTrue(event.dedup_key)

    def test_current_header_round_trips(self):
        event = normalize_event(
            timestamp="2026-10-06T10:00:00.000Z",
            provider="openrouter",
            tool="Pi",
            exact=True,
            source="pi",
            input_tokens=100,
        )
        db.insert_events(self.conn, [event])
        path = Path(self.tmp.name) / "export.csv"
        db.export_csv(self.conn, path)
        self.assertEqual(db.import_csv(self.conn, path), (0, 0, 1))


if __name__ == "__main__":
    unittest.main()
