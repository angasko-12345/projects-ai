"""Tests for the deterministic response composer."""

from __future__ import annotations

from core.semantics.compose import ResponseComposer
from core.semantics.types import (
    Operation,
    Outcome,
    Request,
    SourceRef,
    Status,
)


def request(operation: Operation = Operation.COMPARE) -> Request:
    return Request(clause="test", operation=operation)


def test_table_rendering() -> None:
    text = ResponseComposer().compose(
        (
            Outcome(
                request=request(),
                title="Germany vs France",
                columns=("Metric", "Germany", "France"),
                rows=(("Population", "83,000,000", "68,400,000"),),
            ),
        )
    )
    assert "**Germany vs France**" in text
    assert "| Metric | Germany | France |" in text
    assert "| Population | 83,000,000 | 68,400,000 |" in text


def test_table_cells_escape_pipes() -> None:
    text = ResponseComposer().compose(
        (
            Outcome(
                request=request(),
                columns=("Metric", "A"),
                rows=(("Ratio", "a|b"),),
            ),
        )
    )
    assert "a\\|b" in text


def test_lists_and_steps_have_distinct_shapes() -> None:
    composer = ResponseComposer()
    listed = composer.compose(
        (
            Outcome(
                request=request(Operation.LIST),
                title="Planet list",
                bullets=("- **Jupiter** — 139,820 km",),
            ),
        )
    )
    stepped = composer.compose(
        (
            Outcome(
                request=request(Operation.CALCULATE),
                title="Calculation",
                steps=("Input — 12 * 3", "Evaluated — 36"),
            ),
        )
    )
    assert listed.startswith("**Planet list**\n\n- ")
    assert "1. Input — 12 * 3" in stepped
    assert "2. Evaluated — 36" in stepped


def test_refusals_use_status_leads() -> None:
    composer = ResponseComposer()
    unsupported = composer.compose(
        (
            Outcome(
                request=request(Operation.UNSUPPORTED),
                status=Status.UNSUPPORTED,
                notes=("I can't translate — that needs a model I don't have.",),
            ),
        )
    )
    missing = composer.compose(
        (
            Outcome(
                request=request(),
                status=Status.MISSING_INFO,
                notes=("No document is loaded.",),
            ),
        )
    )
    assert unsupported.startswith("**Not something I can do.**")
    assert missing.startswith("**I'm missing something.**")
    assert "- No document is loaded." in missing


def test_followups_only_appear_for_single_requests() -> None:
    composer = ResponseComposer()
    single = composer.compose(
        (
            Outcome(
                request=request(Operation.ATTRIBUTE),
                paragraph="One answer.",
                followups=("Ask for the other one.",),
            ),
        )
    )
    multiple = composer.compose(
        (
            Outcome(request=request(), paragraph="One answer.", followups=("More?",)),
            Outcome(request=request(Operation.RANK), paragraph="Two answer."),
        )
    )
    assert "_Next: Ask for the other one._" in single
    assert "One answer." in multiple and "Two answer." in multiple
    assert "_Next:" not in multiple


def test_sources_are_shown_for_retrieved_material_only() -> None:
    composer = ResponseComposer()
    facts = composer.compose(
        (
            Outcome(
                request=request(Operation.ATTRIBUTE),
                paragraph="Berlin.",
                sources=(SourceRef("fact", "Germany"),),
            ),
        )
    )
    knowledge = composer.compose(
        (
            Outcome(
                request=request(Operation.EXPLAIN),
                paragraph="Photosynthesis ...",
                sources=(SourceRef("knowledge", "Photosynthesis", "science"),),
            ),
        )
    )
    assert "Sources:" not in facts
    assert "Sources: knowledge — Photosynthesis (science)" in knowledge


def test_sections_keep_request_order() -> None:
    text = ResponseComposer().compose(
        (
            Outcome(request=request(), title="First", paragraph="A"),
            Outcome(request=request(), title="Second", paragraph="B"),
        )
    )
    assert text.index("First") < text.index("Second")


def test_clarification_lists_candidates() -> None:
    text = ResponseComposer().clarify(
        "**its** could mean either of the two things we were just discussing.",
        ("Germany", "France"),
    )
    assert "**I need one detail.**" in text
    assert "**Germany**, **France**" in text


def test_empty_body_is_explicit() -> None:
    assert ResponseComposer().compose(()) == (
        "I found nothing in that request I can answer."
    )
