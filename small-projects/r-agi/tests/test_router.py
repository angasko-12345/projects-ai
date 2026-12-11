"""Tests for the explicit routing table (P1).

The table is the assistant's precedence rules as data, so these tests pin the
order, prove no intent is unclaimed, and check that dispatch still records what
it did.
"""

from __future__ import annotations

import pytest

from core.brain import Brain
from core.errors import RouteError
from core.intent import Intent, IntentClassifier
from core.router import Router, Turn
from database.database import Database
from engines.knowledge import KnowledgeEngine, KnowledgeEntry

#: The pre-P1 branch order, one route per branch group. A change here is a
#: behaviour change, not a refactor, so it must be deliberate.
#:
#: Deliberate change (U2): `relations` was inserted between `facts` and
#: `semantic`. A question such as "what causes tides" must consult the curated
#: edge table before the semantic layer treats it as a list or a comparison, but
#: after a structured fact lookup, which owns plain attribute questions.
#:
#: Deliberate change (symbolic/compositional): `compositional` was inserted
#: between `patch` and `semantic`. A ';'/'and'-joined turn whose clauses are
#: each independently answerable (at least one of them math) must be split
#: before the semantic layer, whose tokeniser mangles math operators, but
#: after the fact/relations/reasoning routes, which keep priority for the
#: single-request turns they already own. A turn the splitter declines
#: passes through unchanged.
PRECEDENCE = (
    "pending_clarification",
    "riddle",
    "facts",
    "relations",
    "reasoning",
    "patch",
    "compositional",
    "semantic",
    "command",
    "social",
    "joke",
    "riddle_start",
    "math",
    "plot",
    "memory",
    "documents",
    "knowledge",
    "clock",
    "diagnostics",
    "follow_up",
    "social_reply",
    "fallback",
)


def _turn(brain: Brain, database: Database, text: str) -> Turn:
    conversation_id = database.create_conversation().id
    return Turn(
        text=text,
        match=IntentClassifier().classify(text),
        context=brain.contexts.get(conversation_id),
    )


def test_route_order_is_the_documented_precedence(brain: Brain) -> None:
    assert brain.router.route_names() == PRECEDENCE


#: `unknown` has no intent route on purpose: the fallback route answers it.
UNCLAIMED_BY_DESIGN = {Intent.UNKNOWN}


def test_every_intent_is_claimed_by_exactly_one_route(brain: Brain) -> None:
    claims = {
        intent: [
            route.name for route in brain.router.routes if intent in route.intents
        ]
        for intent in Intent
    }
    unclaimed = {
        intent.value for intent, names in claims.items() if not names
    }
    duplicated = {
        intent.value: names for intent, names in claims.items() if len(names) > 1
    }
    assert unclaimed == {i.value for i in UNCLAIMED_BY_DESIGN}
    assert duplicated == {}, f"intents claimed twice: {duplicated}"
    assert brain.router.route_names()[-1] == "fallback"


def test_describe_mirrors_the_route_table(brain: Brain) -> None:
    described = brain.router.describe()
    assert tuple(entry["name"] for entry in described) == PRECEDENCE
    assert all(entry["description"] for entry in described)
    described_social = next(e for e in described if e["name"] == "social")
    assert "greeting" in described_social["intents"]


def test_dispatch_records_the_route_it_used(brain: Brain, database: Database) -> None:
    turn = _turn(brain, database, "purple monkey dishwasher")
    reply = brain.router.dispatch(turn)
    assert reply.kind == "fallback"
    assert turn.route == "fallback"


def test_a_refusal_echoes_the_subject_but_queues_the_typed_question(
    brain: Brain, database: Database
) -> None:
    conversation = database.create_conversation().id

    reply = brain.respond("what is the population of Atlantis", conversation)

    assert reply.kind == "fallback"
    assert reply.text.startswith(
        "I don't have a rule for **the population of Atlantis**."
    )
    # The Gaps queue, unlike the reply, keeps the user's own words.
    group = brain.services.gaps.groups()[0]
    assert group.question == "what is the population of Atlantis"


def test_router_raises_when_the_table_cannot_answer(
    brain: Brain, database: Database
) -> None:
    router: Router = brain.router
    saved = router.routes
    router.routes = ()
    try:
        with pytest.raises(RouteError):
            router.dispatch(_turn(brain, database, "hello"))
    finally:
        router.routes = saved


def test_the_router_registers_every_command(brain: Brain) -> None:
    names = {spec.name for spec in brain.commands.specs()}
    assert {"help", "math", "history", "clear", "remember", "exit"} <= names


def test_a_command_clears_a_pending_clarification(
    brain: Brain, database: Database
) -> None:
    # Two synthetic topics share the only word in the query, which is genuine
    # ambiguity. The P3 index answers "what is an acid" directly now: the only
    # alternative it used to offer was "Databases", which merely mentions ACID
    # transactions, so that was a false positive rather than ambiguity.
    brain.knowledge = KnowledgeEngine(
        entries=(
            KnowledgeEntry("alpha", "Alpha", "Alpha is one test topic.", ("shared",), ("test",)),
            KnowledgeEntry("beta", "Beta", "Beta is another test topic.", ("shared",), ("test",)),
        )
    )
    conversation_id = database.create_conversation().id
    clarification = brain.respond("what is shared", conversation_id)
    assert clarification.kind == "clarification"
    context = brain.contexts.get(conversation_id)
    assert context.pending_choices

    reply = brain.respond("/help", conversation_id)
    assert reply.kind == "command"
    assert not context.pending_choices


def test_the_router_flag_is_mirrored_to_preferences(
    brain: Brain, database: Database
) -> None:
    # Every declared flag is resolved and mirrored, so the settings page and the
    # evaluation report can show what actually ran.
    assert brain.features
    assert brain.features["router"] is True
    for name in brain.features:
        assert database.get_bool(f"feature.{name}", False) is bool(
            brain.features[name]
        )


def test_timings_name_the_stage_and_the_route(
    brain: Brain, database: Database
) -> None:
    """Diagnostic keys only: no test asserts a duration (plan §7.6)."""

    conversation_id = database.create_conversation().id
    reply = brain.respond("hello", conversation_id)
    timings = reply.meta["timings"]
    assert {"classify", "route.social", "persist", "total"} <= set(timings)
    assert all(isinstance(value, (int, float)) for value in timings.values())
