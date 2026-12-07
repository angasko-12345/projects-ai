"""Documentation truth checks for `docs/index` (P0).

The index files used to be hand-written and drifted: they claimed 254 tests, 49
fact entities and a red suite long after the code had 393 cases, 50 entities and
a green suite. These tests make that impossible without noticing:

* the generated files must be byte-identical to a fresh generation;
* the numbers inside them must equal live measurements;
* the historical wrong claims must not come back.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import docs_index

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DOCS = PROJECT_ROOT / "docs" / "index"


@pytest.fixture(scope="module")
def measured() -> dict:
    return docs_index.measure(PROJECT_ROOT)


def test_generated_docs_are_up_to_date() -> None:
    stale = docs_index.check(PROJECT_ROOT)
    assert stale == [], (
        "docs/index is stale: " + ", ".join(stale) + " — run "
        "`python -m scripts.docs_index --write`"
    )


def test_counts_in_the_index_match_the_running_code(measured: dict) -> None:
    index = json.loads((DOCS / "CODEBASE_INDEX.json").read_text(encoding="utf-8"))
    counts = index["counts"]

    from core.intent import Intent
    from database.migrations import SCHEMA_VERSION
    from engines.facts import FactEngine
    from engines.knowledge import KnowledgeEngine

    assert counts["knowledge_entries"] == KnowledgeEngine().count()
    assert counts["fact_entities"] == FactEngine().count()
    assert counts["intents"] == len(list(Intent))
    assert counts["schema_version"] == SCHEMA_VERSION
    assert counts["semantic_modules"] == len(
        list((PROJECT_ROOT / "core" / "semantics").glob("*.py"))
    )
    assert counts["test_files"] == len(list((PROJECT_ROOT / "tests").glob("test_*.py")))
    assert counts["python_files"] == measured["counts"]["python_files"]


def test_known_stale_claims_are_gone() -> None:
    """The exact drifts found on 2026-12-01 must not reappear."""

    stale_phrases = (
        "254 collected",
        "253 passed",
        "49 structured fact entities",
        "The documented suite is red",
    )
    for path in DOCS.glob("*.md"):
        text = path.read_text(encoding="utf-8")
        for phrase in stale_phrases:
            assert phrase not in text, f"{path.name} still claims {phrase!r}"


def test_index_documents_the_new_foundations() -> None:
    text = (DOCS / "CODEBASE_INDEX.md").read_text(encoding="utf-8")
    assert "core/answer.py" in text
    assert "database/migrations.py" in text
    assert "evaluation" in text

    dependency_map = (DOCS / "DEPENDENCY_MAP.md").read_text(encoding="utf-8")
    assert "core/answer.py" in dependency_map
    assert "evaluation" in dependency_map


def test_symbol_index_lists_every_production_module(measured: dict) -> None:
    text = (DOCS / "SYMBOL_INDEX.md").read_text(encoding="utf-8")
    for module in measured["modules"]:
        if module["group"] in {"production", "root"}:
            assert f"`{module['path']}`" in text, module["path"]


def test_generator_is_deterministic() -> None:
    first = docs_index.render_all(PROJECT_ROOT)
    second = docs_index.render_all(PROJECT_ROOT)
    assert first == second
