"""U5: feedback is recorded and never changes an answer.

The isolation test is the point of this file. A correction that silently altered
ranking would turn every wrong answer into a permanent one, so the code has one
rule: nothing on the answer path reads `feedback`.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from core.brain import Brain
from core.feedback import VERDICTS, FeedbackError, FeedbackStore
from database.database import Database

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_all_three_verdicts_are_recorded(tmp_path: Path) -> None:
    database = Database(tmp_path / "feedback.sqlite3")
    try:
        store = FeedbackStore(database)
        for verdict in VERDICTS:
            record = store.record(
                "c1", verdict, question="what is gravity", target_key="Gravity"
            )
            assert record.verdict == verdict
        assert len(store.recent()) == 3
    finally:
        database.close()


def test_the_review_list_groups_by_topic(tmp_path: Path) -> None:
    database = Database(tmp_path / "feedback.sqlite3")
    try:
        store = FeedbackStore(database)
        store.record("c1", "incorrect", target_key="Gravity")
        store.record("c1", "incorrect", target_key="Gravity")
        store.record("c1", "correct", target_key="Tides")
        groups = {(group.target_key, group.verdict): group.count for group in store.groups()}
        assert groups[("Gravity", "incorrect")] == 2
        assert groups[("Tides", "correct")] == 1
    finally:
        database.close()


def test_an_unknown_verdict_is_refused(tmp_path: Path) -> None:
    database = Database(tmp_path / "feedback.sqlite3")
    try:
        with pytest.raises(FeedbackError):
            FeedbackStore(database).record("c1", "meh", target_key="Gravity")
    finally:
        database.close()


def test_a_sensitive_note_is_refused(tmp_path: Path) -> None:
    database = Database(tmp_path / "feedback.sqlite3")
    try:
        with pytest.raises(FeedbackError):
            FeedbackStore(database).record(
                "c1", "incorrect", target_key="Gravity", note="it said my password"
            )
        assert database.list_feedback() == []
    finally:
        database.close()


def test_answers_are_identical_before_and_after_feedback(brain: Brain) -> None:
    before = brain.respond("what is gravity", brain.db.create_conversation().id)
    brain.services.feedback.record(
        brain.current_conversation() or "c",
        "incorrect",
        question="what is gravity",
        target_key="Gravity",
    )
    after = brain.respond("what is gravity", brain.db.create_conversation().id)
    assert before.text == after.text
    assert before.kind == after.kind


def test_no_answer_engine_reads_feedback() -> None:
    """No answer path reads the store; only the command and the flag switch do."""

    offenders: list[str] = []
    for path in sorted(PROJECT_ROOT.rglob("*.py")):
        relative = path.relative_to(PROJECT_ROOT).as_posix()
        if not relative.startswith(("core/", "engines/", "features/")):
            continue
        # ``core/brain.py`` toggles the store's enabled flag and never reads a
        # row; ``core/services.py`` constructs it.
        if relative in {"core/brain.py", "core/feedback.py", "core/services.py"}:
            continue
        source = path.read_text(encoding="utf-8")
        if "services.feedback" in source or "FeedbackStore(" in source:
            offenders.append(relative)
    # `core/router.py` holds the command handler; that is the one allowed use.
    assert offenders == ["core/router.py"]


def test_the_command_records_a_row(brain: Brain) -> None:
    conversation = brain.db.create_conversation().id
    brain.respond("what is gravity", conversation)
    reply = brain.respond("/feedback incorrect the body was stale", conversation)
    assert reply.kind == "command"
    rows = brain.services.feedback.recent()
    assert rows and rows[0].verdict == "incorrect"
    assert "stale" in rows[0].note
    assert re.search(r"does not change any answer", reply.text)
