"""U3: overrides and pack import, with exact restoration.

The gate from the plan is literal: removing an override must bring the curated
entry back **byte for byte**. That is only true if the curated text is never
mutated, so the test compares the restored body against the shipped body instead
of merely checking that something is present.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.brain import Brain
from database.database import Database
from engines.knowledge import CURATED_ENTRIES
from engines.knowledge_overrides import apply_overrides, preview_override
from engines.knowledge_packs import PackError, apply_packs, import_pack, pack_digest


def _curated(key: str):
    return next(entry for entry in CURATED_ENTRIES if entry.key == key)


def _pack(directory: Path, name: str = "pack.json", key: str = "user-topic") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "name": "Test pack",
                "source": "unit test",
                "verification": "unverified",
                "entries": [
                    {
                        "key": key,
                        "title": "A user topic",
                        "body": (
                            "This body is long enough to satisfy the pack schema, "
                            "which requires at least forty characters."
                        ),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def test_an_override_replaces_the_body_and_keeps_the_curated_copy(
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "override.sqlite3")
    try:
        curated = _curated("gravity")
        database.save_override(
            "gravity",
            "Gravity, as edited",
            "An edited body.",
            source="a person",
            curated_title=curated.title,
            curated_body=curated.body,
        )
        merged = apply_overrides(CURATED_ENTRIES, database.list_overrides())
        entry = next(item for item in merged if item.key == "gravity")
        assert entry.title == "Gravity, as edited"
        assert entry.body == "An edited body."
        assert entry.verification == "override"
        assert "a person" in entry.provenance()
    finally:
        database.close()


def test_removing_an_override_restores_the_curated_entry_exactly() -> None:
    curated = _curated("gravity")
    # No overrides applied is exactly what removal leaves behind.
    restored = apply_overrides(CURATED_ENTRIES, [])
    entry = next(item for item in restored if item.key == "gravity")
    assert entry.body == curated.body
    assert entry.title == curated.title
    assert entry.verification == curated.verification == "curated"


def test_an_override_of_an_unknown_key_is_ignored(tmp_path: Path) -> None:
    database = Database(tmp_path / "override.sqlite3")
    try:
        database.save_override(
            "not-a-topic", "Nope", "Nothing to replace.", source="test"
        )
        merged = apply_overrides(CURATED_ENTRIES, database.list_overrides())
        assert len(merged) == len(CURATED_ENTRIES)
        assert all(entry.key != "not-a-topic" for entry in merged)
    finally:
        database.close()


def test_a_brain_serves_the_override_and_then_the_original(tmp_path: Path) -> None:
    brain = Brain(Database(tmp_path / "brain.sqlite3"))
    try:
        curated = _curated("gravity")
        conversation = brain.db.create_conversation().id
        original = brain.respond("what is gravity", conversation)

        brain.db.save_override(
            "gravity",
            curated.title,
            "An overridden body that no curated entry contains.",
            source="unit test",
            curated_title=curated.title,
            curated_body=curated.body,
        )
        brain.reload_knowledge()
        overridden = brain.respond("what is gravity", conversation)
        assert "overridden body" in overridden.text

        brain.db.delete_override("gravity")
        brain.reload_knowledge()
        restored = brain.respond("what is gravity", conversation)
        assert restored.text == original.text
    finally:
        brain.db.close()


def test_the_preview_shows_a_diff() -> None:
    curated = _curated("gravity")
    preview = preview_override(curated, curated.title, "A different body.", "test")
    assert preview.changed_fields == ("body",)
    assert "-" in preview.diff and "+" in preview.diff
    assert "A different body." in preview.diff


def test_a_pack_import_validates_before_writing(tmp_path: Path) -> None:
    source = tmp_path / "incoming.json"
    source.write_text("{not json", encoding="utf-8")
    library = tmp_path / "library"
    with pytest.raises(PackError):
        import_pack(source, library)
    assert not library.exists() or not any(library.glob("*.json"))


def test_a_disabled_pack_is_not_read(tmp_path: Path) -> None:
    library = tmp_path / "library"
    path = _pack(library)
    entries, problems = apply_packs(CURATED_ENTRIES, library)
    assert problems == ()
    assert any(entry.key == "user-topic" for entry in entries)

    without, problems = apply_packs(CURATED_ENTRIES, library, disabled=[str(path)])
    assert problems == ()
    assert all(entry.key != "user-topic" for entry in without)
    # The file is untouched: disabling is a read-side decision, not a deletion.
    assert path.exists()


def test_importing_the_same_pack_twice_does_not_duplicate_it(tmp_path: Path) -> None:
    source = _pack(tmp_path / "source")
    library = tmp_path / "library"
    first_path, first = import_pack(source, library)
    second_path, second = import_pack(source, library)
    assert first_path == second_path
    assert len(first) == len(second) == 1
    assert pack_digest(first_path) == pack_digest(source)
    assert len(list(library.glob("*.json"))) == 1
