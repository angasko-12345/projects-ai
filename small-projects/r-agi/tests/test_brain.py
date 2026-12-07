"""Integration tests for the brain: routing, persistence and guardrails."""

from __future__ import annotations

from pathlib import Path

from core.brain import Brain
from database.database import Database
from engines.knowledge import KnowledgeEngine, KnowledgeEntry
from engines.conversation import RIDDLES
from features.documents import PAGE_BREAK


def test_full_conversation_flow(brain: Brain, database: Database) -> None:
    conversation_id = database.create_conversation().id

    greeting = brain.respond("hello", conversation_id)
    assert greeting.kind == "conversation"
    assert "R-AGI" in greeting.text

    maths = brain.respond("2+2", conversation_id)
    assert maths.kind == "math"
    assert "4" in maths.text

    knowledge = brain.respond("what is photosynthesis", conversation_id)
    assert knowledge.kind == "knowledge"
    assert "Photosynthesis" in knowledge.text

    assert database.message_count(conversation_id) == 6
    conversation = database.get_conversation(conversation_id)
    assert conversation is not None
    assert conversation.title != "New conversation"


def test_memory_round_trip(brain: Brain, database: Database) -> None:
    conversation_id = database.create_conversation().id

    saved = brain.respond("remember that I like espresso", conversation_id)
    assert saved.kind == "memory"
    assert database.memory_count() == 1

    listed = brain.respond("what do you remember", conversation_id)
    assert "espresso" in listed.text.lower()

    forgotten = brain.respond("forget espresso", conversation_id)
    assert "forgotten" in forgotten.text.lower()
    assert database.memory_count() == 0


def test_sensitive_memory_is_refused(brain: Brain, database: Database) -> None:
    conversation_id = database.create_conversation().id
    reply = brain.respond("remember that my password is hunter2", conversation_id)
    assert reply.kind == "error"
    assert "won't store" in reply.text.lower()
    assert database.memory_count() == 0


def test_commands(brain: Brain, database: Database) -> None:
    conversation_id = database.create_conversation().id

    help_reply = brain.respond("/help", conversation_id)
    assert help_reply.kind == "command"
    assert "/remember" in help_reply.text

    time_reply = brain.respond("/time", conversation_id)
    assert time_reply.kind == "command"
    assert "Time" in time_reply.text

    diagnostics = brain.respond("/diagnostics", conversation_id)
    assert diagnostics.action == "open_diagnostics"

    exit_reply = brain.respond("/exit", conversation_id)
    assert exit_reply.action == "exit"
    assert exit_reply.persist is False

    unknown = brain.respond("/nonsense", conversation_id)
    assert unknown.kind == "error"
    assert "don't have a command" in unknown.text


def test_math_command_and_error(brain: Brain, database: Database) -> None:
    conversation_id = database.create_conversation().id
    result = brain.respond("/math 12 * 3", conversation_id)
    assert "36" in result.text

    failure = brain.respond("solve", conversation_id)
    assert failure.kind == "error"


def test_riddle_round_trip(brain: Brain, database: Database) -> None:
    conversation_id = database.create_conversation().id
    asked = brain.respond("give me a riddle", conversation_id)
    assert asked.kind == "riddle"

    context = brain.contexts.get(conversation_id)
    riddle = brain.conversation.get_riddle(context.riddle_id)
    assert riddle is not None

    answered = brain.respond(riddle.solution, conversation_id)
    assert "That's it" in answered.text
    assert context.riddle_id is None


def test_every_riddle_solution_resolves_through_brain(brain: Brain, database: Database) -> None:
    """A solution that looks like another intent must still count as a guess."""

    for riddle in RIDDLES:
        conversation_id = database.create_conversation().id
        context = brain.contexts.get(conversation_id)
        brain.router.set_riddle(context, riddle)
        answered = brain.respond(riddle.solution, conversation_id)
        assert answered.kind == "riddle", riddle.id
        assert "That's it" in answered.text, riddle.id
        assert context.riddle_id is None


def test_document_summary(brain: Brain, database: Database, tmp_path: Path) -> None:
    text = (
        "Gravity is the attraction between masses. It keeps planets in orbit around stars. "
        "Newton described gravity with an inverse-square law. Einstein reframed it as the "
        "curvature of spacetime. Gravitational waves were detected directly in 2015. "
        "Gravity is the weakest of the four fundamental forces."
    )
    path = tmp_path / "gravity_notes.txt"
    path.write_text(text, encoding="utf-8")

    document = brain.documents.load(path)
    record = database.save_document(
        document.name,
        document.path,
        document.kind,
        document.text,
        pages=document.pages,
        words=document.words,
    )
    conversation_id = database.create_conversation().id
    brain.set_active_document(conversation_id, record.id, record.name)

    summary = brain.respond("summarize the document", conversation_id)
    assert summary.kind == "document"
    assert "Summary" in summary.text
    assert "gravity_notes.txt" in summary.text

    found = brain.respond("search the document for gravitational waves", conversation_id)
    assert "match" in found.text.lower()
    assert "gravitational" in found.text.lower()


def test_history_and_clear_commands(brain: Brain, database: Database) -> None:
    conversation_id = database.create_conversation().id
    brain.respond("hello", conversation_id)
    history = brain.respond("/history 5", conversation_id)
    assert "You" in history.text

    cleared = brain.respond("/clear", conversation_id)
    assert cleared.action == "clear_chat"
    # The confirmation reply is persisted, the earlier messages are gone.
    assert database.message_count(conversation_id) == 1


def test_personality_level(brain: Brain, database: Database) -> None:
    brain.set_sarcasm_level(5)
    assert brain.personality.level == 5
    assert database.get_int("sarcasm_level", 3) == 5


def test_expanded_knowledge_replies(brain: Brain, database: Database) -> None:
    conversation_id = database.create_conversation().id
    cases = (
        ("what is the capital of Australia", "Canberra"),
        ("what is the tallest mountain", "Mount Everest"),
        ("who was Shakespeare", "Hamlet"),
        ("what is a VPN", "encrypted"),
    )
    for question, fragment in cases:
        reply = brain.respond(question, conversation_id)
        assert reply.kind == "knowledge"
        assert fragment.lower() in reply.text.lower()


def test_another_joke_and_smalltalk(brain: Brain, database: Database) -> None:
    conversation_id = database.create_conversation().id
    first = brain.respond("tell me a joke", conversation_id)
    assert first.kind == "conversation"
    context = brain.contexts.get(conversation_id)
    first_joke = context.last_joke_id

    second = brain.respond("another joke", conversation_id)
    assert second.kind == "conversation"
    assert context.last_joke_id is not None
    assert context.last_joke_id != first_joke

    smalltalk = brain.respond("I'm learning Python", conversation_id)
    assert smalltalk.kind == "conversation"
    assert "Active recall" in smalltalk.text


def test_single_word_topics(brain: Brain, database: Database) -> None:
    conversation_id = database.create_conversation().id
    for word, title in (
        ("gravity", "Gravity"),
        ("photosynthesis", "Photosynthesis"),
        ("democracy", "Democracy"),
        ("tea", "Tea"),
    ):
        reply = brain.respond(word, conversation_id)
        assert reply.kind == "knowledge", word
        assert title in reply.text, word


def test_any_more_continues_jokes_and_knowledge(brain: Brain, database: Database) -> None:
    conversation_id = database.create_conversation().id

    gravity = brain.respond("gravity", conversation_id)
    assert gravity.kind == "knowledge"
    context = brain.contexts.get(conversation_id)
    assert context.last_topic == "Gravity"

    more = brain.respond("any more?", conversation_id)
    assert more.kind == "knowledge"
    assert context.last_topic != "Gravity"
    assert len(context.seen_topics) >= 2

    joke = brain.respond("tell me a joke", conversation_id)
    assert joke.kind == "conversation"
    first_joke = context.last_joke_id
    another = brain.respond("any more?", conversation_id)
    assert another.kind == "conversation"
    assert context.last_joke_id is not None
    assert context.last_joke_id != first_joke


def test_ambiguous_topic_asks_and_resolves(brain: Brain, database: Database) -> None:
    entries = (
        KnowledgeEntry(
            "alpha",
            "Alpha",
            "Alpha is the first synthetic topic.",
            ("shared",),
            ("test",),
        ),
        KnowledgeEntry(
            "beta",
            "Beta",
            "Beta is the second synthetic topic.",
            ("shared",),
            ("test",),
        ),
    )
    brain.knowledge = KnowledgeEngine(entries=entries)
    conversation_id = database.create_conversation().id

    clarification = brain.respond("what is shared", conversation_id)
    assert clarification.kind == "clarification"
    context = brain.contexts.get(conversation_id)
    assert context.pending_choices
    assert "Alpha" in clarification.text and "Beta" in clarification.text

    resolved = brain.respond("1", conversation_id)
    assert resolved.kind == "knowledge"
    assert "Alpha" in resolved.text
    assert not context.pending_choices


def test_messages_for_returns_the_newest_in_order(database: Database) -> None:
    conversation_id = database.create_conversation().id
    for index in range(5):
        database.add_message(conversation_id, "user", f"message {index}")

    recent = database.messages_for(conversation_id, limit=3)
    assert [message.content for message in recent] == [
        "message 2",
        "message 3",
        "message 4",
    ]


def test_fact_answer_tracks_the_topic_for_follow_ups(
    brain: Brain, database: Database
) -> None:
    conversation_id = database.create_conversation().id
    answer = brain.respond("how deep is the Pacific Ocean", conversation_id)
    assert answer.kind == "knowledge"

    context = brain.contexts.get(conversation_id)
    assert context.last_topic == "Pacific Ocean"
    assert context.last_topic_source == "fact"

    more = brain.respond("any more?", conversation_id)
    assert "Pacific Ocean" in more.text


def test_cross_kind_comparison_uses_the_star_row(
    brain: Brain, database: Database
) -> None:
    reply = brain.respond("compare Earth and the Sun", database.create_conversation().id)
    assert reply.kind == "knowledge"
    assert "Earth" in reply.text
    assert "Diameter" in reply.text


def test_superlative_respects_its_scope(brain: Brain, database: Database) -> None:
    conversation_id = database.create_conversation().id
    reply = brain.respond(
        "which country has the largest population in Europe", conversation_id
    )
    assert "Russia" in reply.text
    assert "India" not in reply.text


def test_inverted_knowledge_question_answers(brain: Brain, database: Database) -> None:
    reply = brain.respond("tell me what photosynthesis is", database.create_conversation().id)
    assert reply.kind == "knowledge"
    assert "Photosynthesis" in reply.text


def test_riddle_keeps_a_topic_word_out_of_the_guess_path(
    brain: Brain, database: Database
) -> None:
    conversation_id = database.create_conversation().id
    assert brain.respond("give me a riddle", conversation_id).kind == "riddle"

    context = brain.contexts.get(conversation_id)
    riddle_id = context.riddle_id
    reply = brain.respond("photosynthesis", conversation_id)
    assert reply.kind == "knowledge"
    assert context.riddle_id == riddle_id
    assert context.riddle_attempts == 0


def test_refusing_to_give_up_does_not_reveal_the_answer(
    brain: Brain, database: Database
) -> None:
    conversation_id = database.create_conversation().id
    assert brain.respond("give me a riddle", conversation_id).kind == "riddle"

    context = brain.contexts.get(conversation_id)
    riddle = brain.conversation.get_riddle(context.riddle_id)
    assert riddle is not None

    reply = brain.respond("I won't give up", conversation_id)
    assert reply.kind == "riddle"
    assert context.riddle_id is not None
    assert brain.conversation.riddle_reveal(riddle) not in reply.text


# -- provenance badges: fact and document sources -----------------------------


def _persisted_sources(database: Database, conversation_id: str) -> list[dict]:
    messages = database.messages_for(conversation_id)
    assistant = [message for message in messages if message.role == "assistant"]
    assert assistant, "the turn produced no assistant message"
    return assistant[-1].meta["sources"]


def test_structured_fact_answer_records_and_persists_its_source(
    brain: Brain, database: Database
) -> None:
    conversation_id = database.create_conversation().id
    reply = brain.respond("what is the population of France", conversation_id)

    assert [(source.kind, source.name) for source in reply.sources] == [
        ("fact", "France")
    ]
    persisted = _persisted_sources(database, conversation_id)
    assert any(
        source["kind"] == "fact" and source["name"] == "France"
        for source in persisted
    )


def test_classic_comparison_records_both_fact_sources(
    brain: Brain, database: Database
) -> None:
    conversation_id = database.create_conversation().id
    reply = brain.respond("which is taller, Everest or K2", conversation_id)

    assert {source.name for source in reply.sources} == {"Mount Everest", "K2"}
    assert all(source.kind == "fact" for source in reply.sources)
    persisted = _persisted_sources(database, conversation_id)
    assert {source["name"] for source in persisted if source["kind"] == "fact"} == {
        "Mount Everest",
        "K2",
    }


def test_fact_card_records_its_source(brain: Brain, database: Database) -> None:
    conversation_id = database.create_conversation().id
    reply = brain.respond("Tell me about Norway", conversation_id)

    assert reply.meta.get("fact_card") is True
    assert [(source.kind, source.name) for source in reply.sources] == [
        ("fact", "Norway")
    ]
    persisted = _persisted_sources(database, conversation_id)
    assert any(
        source["kind"] == "fact" and source["name"] == "Norway"
        for source in persisted
    )


def test_document_question_records_cited_passage_sources(
    brain: Brain, database: Database
) -> None:
    handbook = (
        "The travel policy covers economy flights only. "
        "Receipts must be submitted within thirty days of the trip."
    )
    report = PAGE_BREAK.join(
        [
            "Quarterly maintenance spending rose by four percent.",
            "Auditors flagged the leasing contract in November.",
        ]
    )
    database.save_document(
        "handbook.txt",
        "/library/handbook.txt",
        "text",
        handbook,
        words=len(handbook.split()),
    )
    database.save_document(
        "report.pdf",
        "/library/report.pdf",
        "pdf",
        report,
        pages=2,
        words=len(report.split()),
    )
    conversation_id = database.create_conversation().id

    reply = brain.respond(
        "what do my documents say about auditors", conversation_id
    )
    assert reply.kind == "document"
    assert any(
        source.kind == "document"
        and source.name == "report.pdf"
        and source.locator == "page 2"
        and source.score > 0
        for source in reply.sources
    )
    persisted = _persisted_sources(database, conversation_id)
    assert any(
        source["kind"] == "document"
        and source["name"] == "report.pdf"
        and source["locator"] == "page 2"
        for source in persisted
    )

    reply = brain.respond(
        "according to my documents, when must receipts be submitted",
        conversation_id,
    )
    assert any(
        source.kind == "document"
        and source.name == "handbook.txt"
        and source.locator == "line 1"
        for source in reply.sources
    )
    persisted = _persisted_sources(database, conversation_id)
    assert any(
        source["kind"] == "document"
        and source["name"] == "handbook.txt"
        and source["locator"] == "line 1"
        for source in persisted
    )
