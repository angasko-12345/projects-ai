"""Tests for validated user knowledge packs (P3)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engines.knowledge import CURATED_ENTRIES, KnowledgeEngine
from engines.knowledge_packs import PACK_VERSION, PackError, apply_packs, load_pack

BODY = (
    "Roman aqueducts carried water across valleys on a gentle gradient, using "
    "gravity rather than pumps to supply cities."
)


def _pack(**overrides) -> dict:
    payload = {
        "version": PACK_VERSION,
        "name": "Notes",
        "source": "my notes.txt",
        "updated": "2026-12-01",
        "entries": [
            {
                "key": "roman-aqueducts",
                "title": "Roman aqueducts",
                "body": BODY,
                "keywords": ["aqueduct"],
                "aliases": ["aqueducts"],
                "tags": ["history"],
            }
        ],
    }
    payload.update(overrides)
    return payload


def _write(directory: Path, name: str, payload: dict | str) -> Path:
    path = directory / name
    text = payload if isinstance(payload, str) else json.dumps(payload)
    path.write_text(text, encoding="utf-8")
    return path


def test_a_missing_directory_means_no_packs(tmp_path: Path) -> None:
    entries, problems = apply_packs(CURATED_ENTRIES, tmp_path / "absent")
    assert entries == CURATED_ENTRIES
    assert problems == ()


def test_a_valid_pack_adds_a_topic_with_provenance(tmp_path: Path) -> None:
    _write(tmp_path, "notes.json", _pack())
    entries, problems = apply_packs(CURATED_ENTRIES, tmp_path)
    assert problems == ()
    assert len(entries) == len(CURATED_ENTRIES) + 1
    added = entries[-1]
    assert added.key == "roman-aqueducts"
    assert added.verification == "unverified"
    assert "my notes.txt" in added.provenance()
    assert "2026-12-01" in added.provenance()
    engine = KnowledgeEngine(entries=entries)
    assert engine.lookup("what are roman aqueducts") is added


def test_a_pack_can_declare_its_verification(tmp_path: Path) -> None:
    _write(tmp_path, "notes.json", _pack(verification="imported"))
    entries, _ = apply_packs(CURATED_ENTRIES, tmp_path)
    assert entries[-1].verification == "imported"


def test_a_broken_pack_is_skipped_whole_and_reported(tmp_path: Path) -> None:
    _write(tmp_path, "good.json", _pack())
    _write(tmp_path, "bad.json", _pack(version=99))
    entries, problems = apply_packs(CURATED_ENTRIES, tmp_path)
    assert len(entries) == len(CURATED_ENTRIES) + 1
    assert any("bad.json" in problem and "version" in problem for problem in problems)


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"version": 2}, "version"),
        ({"entries": []}, "entries"),
        ({"extra": True}, "unknown field"),
        ({"verification": "trusted"}, "verification"),
        ({"entries": [{"key": "Bad Key", "title": "T", "body": BODY}]}, "key"),
        ({"entries": [{"key": "ok", "title": "", "body": BODY}]}, "title"),
        ({"entries": [{"key": "ok", "title": "T", "body": "too short"}]}, "shorter"),
        ({"entries": [{"key": "ok", "title": "T", "body": BODY, "keyword": []}]}, "unknown field"),
        ({"entries": [{"key": "ok", "title": "T", "body": BODY, "keywords": "word"}]}, "list"),
        (
            {
                "entries": [
                    {"key": "dup", "title": "A", "body": BODY},
                    {"key": "dup", "title": "B", "body": BODY},
                ]
            },
            "duplicate",
        ),
    ],
)
def test_validation_names_the_broken_field(
    tmp_path: Path, overrides: dict, expected: str
) -> None:
    path = _write(tmp_path, "pack.json", _pack(**overrides))
    with pytest.raises(PackError) as error:
        load_pack(path)
    assert expected in str(error.value)
    assert "pack.json" in str(error.value)


def test_non_json_and_non_object_documents_are_refused(tmp_path: Path) -> None:
    with pytest.raises(PackError):
        load_pack(_write(tmp_path, "notjson.json", "{oops"))
    with pytest.raises(PackError):
        load_pack(_write(tmp_path, "list.json", "[]"))


def test_a_pack_cannot_replace_curated_knowledge(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "clash.json",
        _pack(entries=[{"key": "gravity", "title": "Gravity", "body": BODY}]),
    )
    entries, problems = apply_packs(CURATED_ENTRIES, tmp_path)
    assert len(entries) == len(CURATED_ENTRIES)
    assert any("already in the library" in problem for problem in problems)
    # The curated entry is untouched.
    curated = next(entry for entry in entries if entry.key == "gravity")
    assert curated.verification == "curated"
    assert curated.body != BODY


def test_pack_entries_stay_part_of_the_library_index(tmp_path: Path) -> None:
    _write(tmp_path, "notes.json", _pack())
    entries, _ = apply_packs(CURATED_ENTRIES, tmp_path)
    engine = KnowledgeEngine(entries=entries)
    assert engine.count() == len(CURATED_ENTRIES) + 1
    assert engine.search("aqueduct")
