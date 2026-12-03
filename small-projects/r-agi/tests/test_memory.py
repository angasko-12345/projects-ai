"""Tests for persistent memory and its privacy guardrails."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.memory import MemoryError, MemoryManager
from database.database import Database


def test_save_and_recall(database: Database) -> None:
    memory = MemoryManager(database)
    saved = memory.save("I prefer metric units")
    assert saved.created is True
    assert saved.fact.fact == "I prefer metric units"
    assert memory.count() == 1

    results = memory.recall("metric")
    assert len(results) == 1
    assert "metric" in results[0].fact


def test_duplicate_is_not_created_twice(database: Database) -> None:
    memory = MemoryManager(database)
    first = memory.save("I like espresso")
    second = memory.save("I like espresso")
    assert first.created is True
    assert second.created is False
    assert first.fact.id == second.fact.id
    assert memory.count() == 1


def test_empty_fact_rejected(database: Database) -> None:
    memory = MemoryManager(database)
    with pytest.raises(MemoryError):
        memory.save("   ")


@pytest.mark.parametrize(
    "secret",
    [
        "my password is hunter2",
        "api key: sk-1234567890",
        "my card number is 4111 1111 1111 1111",
        "social security 123-45-6789",
        "the pin code is 1234",
    ],
)
def test_sensitive_information_refused(database: Database, secret: str) -> None:
    memory = MemoryManager(database)
    with pytest.raises(MemoryError):
        memory.save(secret)
    assert memory.count() == 0


def test_forget_by_id_and_text(database: Database) -> None:
    memory = MemoryManager(database)
    first = memory.save("I use Python")
    second = memory.save("I like tea")

    removed = memory.forget(str(first.fact.id))
    assert [item.id for item in removed] == [first.fact.id]
    assert memory.count() == 1

    removed = memory.forget("tea")
    assert len(removed) == 1
    assert removed[0].id == second.fact.id
    assert memory.count() == 0


def test_generic_forget_target_is_refused(database: Database) -> None:
    memory = MemoryManager(database)
    memory.save("I prefer metric units")
    memory.save("my favourite editor is neovim")

    assert memory.is_ambiguous("it") is True
    assert memory.forget("it") == []
    assert memory.count() == 2

    # A real term still deletes only what matches it.
    assert len(memory.forget("metric")) == 1
    assert memory.count() == 1


def test_clear(database: Database) -> None:
    memory = MemoryManager(database)
    memory.save("fact one")
    memory.save("fact two")
    assert memory.clear() == 2
    assert memory.count() == 0


def test_persists_across_reopen(tmp_path: Path) -> None:
    path = tmp_path / "persist.sqlite3"
    first_db = Database(path)
    MemoryManager(first_db).save("my name is Ada")
    first_db.close()

    second_db = Database(path)
    try:
        facts = MemoryManager(second_db).recall()
        assert any("Ada" in fact.fact for fact in facts)
    finally:
        second_db.close()


def test_long_fact_is_truncated(database: Database) -> None:
    memory = MemoryManager(database)
    saved = memory.save("x " * 500)
    assert len(saved.fact.fact) <= 501
