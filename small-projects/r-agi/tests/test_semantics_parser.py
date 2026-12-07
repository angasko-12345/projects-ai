"""Tests for the compositional semantic parser."""

from __future__ import annotations

import pytest

from core.semantics.parser import SemanticParser, split_clauses
from core.semantics.resolve import EntityIndex
from core.semantics.tokens import tokenize
from core.semantics.types import Operation, OutputFormat, Polarity, QuestionType
from engines.facts import FactEngine
from engines.knowledge import KnowledgeEngine


@pytest.fixture(scope="module")
def facts() -> FactEngine:
    return FactEngine()


@pytest.fixture(scope="module")
def parser(facts: FactEngine) -> SemanticParser:
    return SemanticParser(EntityIndex(facts, KnowledgeEngine()), facts)


def test_required_example_frame(parser: SemanticParser) -> None:
    frame = parser.parse(
        "Compare Germany and France economically, and tell me which has a larger population."
    )

    assert frame.multi is True
    assert len(frame.requests) == 2
    first, second = frame.requests

    assert first.operation is Operation.COMPARE
    assert [mention.resolved for mention in first.subjects] == ["Germany", "France"]
    assert {requirement.domain for requirement in first.requirements} == {"economy"}
    assert {
        attribute for requirement in first.requirements for attribute in requirement.attributes
    } == {"gdp_billion_usd", "currency"}

    assert second.operation is Operation.RANK
    assert second.metric == "population"
    assert second.direction == "max"
    assert second.subjects == ()


@pytest.mark.parametrize(
    "text",
    [
        "compare Germany and France by GDP",
        "how do Germany and France compare economically",
        "Germany and France, economically?",
    ],
)
def test_phrasings_share_one_structured_reading(
    parser: SemanticParser, text: str
) -> None:
    frame = parser.parse(text)
    request = frame.requests[0]
    assert request.operation is Operation.COMPARE
    assert [mention.resolved for mention in request.subjects] == ["Germany", "France"]
    assert "gdp_billion_usd" in {
        attribute for requirement in request.requirements for attribute in requirement.attributes
    }


def test_entity_list_does_not_split_a_clause(parser: SemanticParser) -> None:
    frame = parser.parse("tell me about Germany and France")
    assert frame.multi is False
    assert len(frame.requests) == 1
    assert [mention.resolved for mention in frame.requests[0].subjects] == [
        "Germany",
        "France",
    ]


def test_sequenced_clause_records_dependency(parser: SemanticParser) -> None:
    frame = parser.parse("compare Germany and France, then convert 3 km to miles")
    assert frame.multi is True
    compare, convert = frame.requests
    assert compare.operation is Operation.COMPARE
    assert convert.operation is Operation.CONVERT
    assert convert.dependency == 0


def test_clause_splitter_sees_two_requests() -> None:
    clauses = split_clauses(
        tokenize("compare Germany and France, and tell me which has more people")
    )
    assert len(clauses) == 2


def test_output_format_cue(parser: SemanticParser) -> None:
    frame = parser.parse("compare Germany and France as a table")
    assert frame.requests[0].output is OutputFormat.TABLE


def test_negation_is_recorded(parser: SemanticParser) -> None:
    frame = parser.parse("compare Germany and France, not by area")
    assert frame.requests[0].polarity is Polarity.NEGATIVE


def test_temporal_reference(parser: SemanticParser) -> None:
    frame = parser.parse("what was the population of France in 1990")
    request = frame.requests[0]
    assert request.temporal == "1990"
    assert request.operation is Operation.ATTRIBUTE


def test_unknown_entity_is_reported_not_guessed(parser: SemanticParser) -> None:
    frame = parser.parse("compare Germany and Narnia")
    request = frame.requests[0]
    assert request.unknown_terms == ("Narnia",)
    assert [mention.kind for mention in request.subjects] == ["entity", "unknown"]


def test_unsupported_verb(parser: SemanticParser) -> None:
    frame = parser.parse("translate this sentence")
    assert frame.requests[0].operation is Operation.UNSUPPORTED
    assert frame.requests[0].action_word == "translate"


def test_misspelled_verb_and_entities(parser: SemanticParser) -> None:
    frame = parser.parse("compair Germny and Fance")
    request = frame.requests[0]
    assert request.operation is Operation.COMPARE
    assert [mention.resolved for mention in request.subjects] == ["Germany", "France"]


def test_a_longer_word_is_not_treated_as_a_misspelling(
    facts: FactEngine,
) -> None:
    """A known name plus extra letters is a different name, never a typo.

    Binding "Atlantica" to the Atlantic Ocean produced a confident comparison
    against the wrong entity (P2 holdout semh.020); genuine typos must keep
    resolving.
    """

    index = EntityIndex(facts, KnowledgeEngine())
    assert index.fuzzy("germny") is not None
    assert index.fuzzy("fance") is not None
    assert index.fuzzy("atlantica") is None
    assert index.fuzzy("amazonia") is None
    assert index.fuzzy("francee") is None


def test_fragment_with_pronoun(parser: SemanticParser) -> None:
    request = parser.parse("what about its economy?").requests[0]
    assert request.operation is Operation.FRAGMENT
    assert request.question_type is QuestionType.FRAGMENT
    assert [mention.kind for mention in request.subjects] == ["pronoun"]
    assert "gdp_billion_usd" in {
        attribute for requirement in request.requirements for attribute in requirement.attributes
    }


def test_conversion_parts(parser: SemanticParser) -> None:
    request = parser.parse("convert 3 km to miles").requests[0]
    assert request.operation is Operation.CONVERT
    assert request.value == 3.0
    assert request.units == ("km", "miles")


def test_list_with_size(parser: SemanticParser) -> None:
    request = parser.parse("list the planets by size").requests[0]
    assert request.operation is Operation.LIST
    assert request.kind == "planet"
    assert request.metric == "diameter_km"


def test_rank_with_scope(parser: SemanticParser) -> None:
    request = parser.parse("which country has the largest population in Europe").requests[0]
    assert request.operation is Operation.RANK
    assert request.kind == "country"
    assert request.metric == "population"
    scopes = [c.text for c in request.constraints if c.kind == "scope"]
    assert scopes == ["europe"]


def test_comparative_without_subjects(parser: SemanticParser) -> None:
    request = parser.parse("which has a larger population").requests[0]
    assert request.operation is Operation.RANK
    assert request.metric == "population"
    assert request.subjects == ()


def test_confidence_reflects_resolution(parser: SemanticParser) -> None:
    assert parser.parse("compare Germany and France").confidence >= 0.7
    assert parser.parse("asdfghjkl").confidence < 0.4
