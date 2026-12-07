"""Contract tests for the canonical answer types in `core/answer.py` (P0, R3)."""

from __future__ import annotations

import ast
from pathlib import Path

from core.answer import DEFAULT_CONFIDENCE, SOURCE_KINDS, AssistantReply, SourceRef, TraceStep

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_assistant_reply_defaults_are_backwards_compatible() -> None:
    reply = AssistantReply("hello")
    assert reply.text == "hello"
    assert reply.kind == "text"
    assert reply.action is None
    assert reply.payload is None
    assert reply.image_path is None
    assert reply.persist is True
    assert reply.meta == {}
    # The provenance fields added in 2.0 default to "nothing recorded".
    assert reply.sources == ()
    assert reply.trace == ()
    assert reply.confidence == DEFAULT_CONFIDENCE == 1.0


def test_assistant_reply_accepts_the_original_keyword_arguments() -> None:
    reply = AssistantReply(
        text="card",
        kind="knowledge",
        action="open_page",
        payload={"page": "knowledge"},
        image_path="plot.png",
        persist=False,
        meta={"fact_card": True},
    )
    assert reply.kind == "knowledge"
    assert reply.action == "open_page"
    assert reply.meta == {"fact_card": True}
    assert reply.sources == ()


def test_provenance_fields_are_carried_and_immutable() -> None:
    source = SourceRef("fact", "Germany", "population", 0.5)
    step = TraceStep("Compare", "Germany vs France", {"metric": "population"})
    reply = AssistantReply("text", sources=(source,), trace=(step,), confidence=0.0)
    assert reply.sources == (source,)
    assert reply.trace[0].label == "Compare"

    try:
        reply.text = "changed"  # type: ignore[misc]
    except Exception as error:  # noqa: BLE001 - dataclasses raise FrozenInstanceError
        assert error.__class__.__name__ == "FrozenInstanceError"
    else:  # pragma: no cover - a mutable reply is a contract regression
        raise AssertionError("AssistantReply must be immutable")


def test_trace_step_data_is_not_shared_between_instances() -> None:
    first = TraceStep("a", "b")
    second = TraceStep("c", "d")
    assert first.data == {}
    # Frozen dataclasses still expose the dict, so each step needs its own.
    assert first.data is not second.data


def test_every_source_kind_used_by_the_engines_is_declared() -> None:
    """`SOURCE_KINDS` is the vocabulary the interface renders; keep it closed."""

    used: set[str] = set()
    for path in sorted((PROJECT_ROOT / "core").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = getattr(func, "id", None) or getattr(func, "attr", None)
            if name != "SourceRef" or not node.args:
                continue
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                used.add(first.value)
    assert used, "expected at least one SourceRef construction"
    assert used <= SOURCE_KINDS, sorted(used - SOURCE_KINDS)


def test_brain_returns_the_canonical_type() -> None:
    from core.brain import AssistantReply as BrainAssistantReply

    assert BrainAssistantReply is AssistantReply
