"""The R-AGI brain: intent routing, engines and persistence.

This module contains no Qt and no network code, which keeps it testable from
plain Python and safe to run on a worker thread. The interface calls
:meth:`Brain.respond` and renders the returned :class:`AssistantReply`.

Ordering of responsibility:
1. Classify intent (rules, regex, fuzzy).
2. Try conversational context (riddles, follow-ups).
3. Dispatch to the math, knowledge, memory, document or command engine.
4. Format with the response engine and persist both messages.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import config
from core.context import ContextStore, ConversationContext
from core.intent import Intent, IntentClassifier, IntentMatch
from core.memory import MemoryError, MemoryManager
from core.personality import Personality
from core.response_engine import ResponseEngine, format_clock
from database.database import Database, DocumentRecord
from engines.commands import CommandResult, CommandRouter, CommandSpec
from engines.conversation import ConversationEngine, Riddle
from engines.facts import FactEngine
from engines.knowledge import KnowledgeEngine, KnowledgeEntry, LookupResult
from engines.mathematics import MathEngine, MathError
from features.diagnostics import Diagnostics
from features.documents import (
    CorpusDocument,
    DocumentError,
    DocumentReader,
    rank_passages,
)

logger = logging.getLogger(__name__)

MAX_INPUT_CHARS = 4000
MAX_CORPUS_DOCUMENTS = 15


@dataclass(slots=True)
class AssistantReply:
    """Everything the interface needs to display one assistant turn."""

    text: str
    kind: str = "text"
    action: str | None = None
    payload: Any = None
    image_path: str | None = None
    persist: bool = True
    meta: dict[str, Any] = field(default_factory=dict)


class Brain:
    """Rule-based assistant orchestrator."""

    def __init__(
        self,
        database: Database,
        *,
        plot_dir: Path | None = None,
    ) -> None:
        self.db = database
        self.plot_dir = Path(plot_dir or config.PLOT_DIR)

        self.intents = IntentClassifier()
        self.contexts = ContextStore()
        self.math = MathEngine()
        self.knowledge = KnowledgeEngine()
        self.facts = FactEngine()
        self.memory = MemoryManager(database)
        self.documents = DocumentReader()
        self.diagnostics = Diagnostics()

        level = database.get_int("sarcasm_level", 3)
        self.personality = Personality(level)
        self.conversation = ConversationEngine(self.personality, self.knowledge)
        self.responses = ResponseEngine(self.personality)

        self.theme = str(database.get_preference("theme", "dark"))
        self.document_citations = database.get_bool("document_citations", True)
        self._local = threading.local()
        self.commands = CommandRouter()
        self._register_commands()
        logger.info(
            "Brain ready: %d knowledge entries, %d commands",
            self.knowledge.count(),
            len(self.commands.specs()),
        )

    # -- configuration ----------------------------------------------------
    def set_sarcasm_level(self, level: int) -> None:
        self.personality.level = level
        self.db.set_preference("sarcasm_level", self.personality.level)

    def set_theme(self, mode: str) -> None:
        self.theme = "light" if str(mode).lower() == "light" else "dark"

    def set_document_citations(self, enabled: bool) -> None:
        """Enable or disable cross-document Q&A with citations."""

        self.document_citations = bool(enabled)
        self.db.set_preference("document_citations", self.document_citations)

    def set_active_document(
        self,
        conversation_id: str,
        document_id: int | None,
        name: str | None = None,
    ) -> None:
        self.contexts.set_active_document(conversation_id, document_id, name)

    # -- main entry point -------------------------------------------------
    def respond(
        self,
        text: str,
        conversation_id: str,
        *,
        source: str = "chat",
    ) -> AssistantReply:
        """Process one user turn and persist the exchange."""

        clean = (text or "").strip()
        if not clean:
            return AssistantReply("Say something and I'll have a go at answering it.")
        if len(clean) > MAX_INPUT_CHARS:
            clean = clean[:MAX_INPUT_CHARS]

        self._local.conversation_id = conversation_id
        context = self.contexts.get(conversation_id)

        self._store_message(conversation_id, "user", clean)
        match = self.intents.classify(clean)
        context.record_user(clean, match.intent.value)
        self._ensure_title(conversation_id, clean)

        reply = self._safe_dispatch(clean, match, context)

        if reply.persist and reply.text.strip():
            self._store_message(
                conversation_id,
                "assistant",
                reply.text,
                kind=reply.kind,
                meta={
                    "image_path": reply.image_path,
                    "action": reply.action,
                    "intent": match.intent.value,
                    "source": source,
                },
            )
        context.record_assistant(reply.text, match.intent.value, reply.kind)
        return reply

    def _store_message(
        self,
        conversation_id: str,
        role: str,
        text: str,
        *,
        kind: str = "text",
        meta: dict[str, Any] | None = None,
    ) -> bool:
        """Persist one message, tolerating a conversation deleted mid-turn.

        A background worker can outlive the conversation it belongs to: the user
        may delete it while SymPy or a PDF import is still running. The foreign
        key then rejects the insert, which must not escape as a crash.
        """

        try:
            self.db.add_message(conversation_id, role, text, kind=kind, meta=meta or {})
            return True
        except sqlite3.DatabaseError:
            logger.info(
                "Conversation %s no longer exists; dropped one %s message",
                conversation_id,
                role,
            )
            return False

    def _safe_dispatch(
        self,
        text: str,
        match: IntentMatch,
        context: ConversationContext,
    ) -> AssistantReply:
        try:
            return self._dispatch(text, match, context)
        except MathError as exc:
            logger.info("Math rejected %r: %s", text, exc)
            return AssistantReply(f"**Mathematics**\n\n{exc}", kind="error")
        except MemoryError as exc:
            return AssistantReply(f"**Memory**\n\n{exc}", kind="error")
        except DocumentError as exc:
            return AssistantReply(f"**Documents**\n\n{exc}", kind="error")
        except Exception:  # noqa: BLE001 - the UI must never see a crash
            logger.exception("Unhandled failure while responding to %r", text)
            return AssistantReply(
                "Something went sideways inside my rule engine. "
                "The details are in `data/logs/r-agi.log`; your data is untouched.",
                kind="error",
            )

    def _dispatch(
        self,
        text: str,
        match: IntentMatch,
        context: ConversationContext,
    ) -> AssistantReply:
        if context.pending_choices:
            if not text.lstrip().startswith("/"):
                chosen = self._pending_choice(text, context)
                if chosen is not None:
                    return self._knowledge_answer(chosen, context)
            context.pending_choices.clear()
            context.pending_question = None

        riddle_reply = self._riddle_interaction(text, match, context)
        if riddle_reply is not None:
            return riddle_reply

        fact_reply = self.facts.answer(text)
        if fact_reply is not None:
            return AssistantReply(
                fact_reply,
                kind="knowledge",
                meta={"fact_query": text},
            )

        intent = match.intent
        sentiment = match.sentiment

        if intent is Intent.COMMAND:
            return self._handle_command(text)

        if intent is Intent.GREETING:
            return AssistantReply(
                self.conversation.greeting(sentiment, self._saved_name()),
                kind="conversation",
            )
        if intent is Intent.FAREWELL:
            return AssistantReply(self.conversation.farewell(sentiment), kind="conversation")
        if intent is Intent.THANKS:
            return AssistantReply(self.conversation.thanks("positive"), kind="conversation")
        if intent is Intent.APOLOGY:
            return AssistantReply(self.conversation.apology(sentiment), kind="conversation")
        if intent is Intent.HOW_ARE_YOU:
            return AssistantReply(self.conversation.how_are_you(sentiment), kind="conversation")
        if intent is Intent.IDENTITY:
            return AssistantReply(self.conversation.identity(), kind="conversation")
        if intent is Intent.CAPABILITIES:
            return AssistantReply(self.conversation.capabilities(), kind="conversation")
        if intent is Intent.HELP:
            return AssistantReply(self.commands.help_text(), kind="command")

        if intent is Intent.JOKE:
            return self._joke_reply(context, sentiment)

        if intent is Intent.RIDDLE:
            riddle = self.conversation.riddle()
            self._set_riddle(context, riddle)
            return AssistantReply(
                "**A riddle**\n\n"
                f"{riddle.question}\n\n"
                "Reply with your answer — or ask for a hint if you'd rather negotiate.",
                kind="riddle",
                meta={"riddle_id": riddle.id},
            )

        if intent is Intent.MATH:
            return self._math_reply(text, sentiment, context)
        if intent is Intent.PLOT:
            return self._plot_reply(text, context)

        if intent is Intent.MEMORY_SAVE:
            return self._memory_save(match, context, sentiment)
        if intent is Intent.MEMORY_RECALL:
            facts = self.memory.recall(match.entity("query") or None)
            return AssistantReply(
                self.responses.memory_list(
                    facts, query=match.entity("query"), sentiment=sentiment
                ),
                kind="memory",
            )
        if intent is Intent.MEMORY_FORGET:
            return self._memory_forget(match, context, sentiment)
        if intent is Intent.MEMORY_CLEAR:
            count = self.memory.clear()
            return AssistantReply(
                self.responses.memory_cleared(count, sentiment=sentiment), kind="memory"
            )

        if intent is Intent.DOCUMENT_SUMMARY:
            return self._document_summary(context, sentiment)
        if intent is Intent.DOCUMENT_SEARCH:
            return self._document_search(match, context, sentiment)
        if intent is Intent.DOCUMENT_QUESTION:
            return self._document_question(match, context, sentiment)

        if intent is Intent.KNOWLEDGE:
            return self._knowledge_reply(match, context, sentiment)

        if intent is Intent.TIME:
            return self._time_reply()
        if intent is Intent.DATE:
            return self._date_reply()
        if intent is Intent.DIAGNOSTICS:
            snapshot = self.diagnostics.snapshot(self.db.stats())
            return AssistantReply(
                self.responses.diagnostics_text(snapshot),
                kind="diagnostics",
                payload=snapshot,
            )

        if intent is Intent.FOLLOW_UP:
            return self._follow_up(context, sentiment)

        if intent is Intent.OPINION:
            return AssistantReply(
                self.conversation.opinion(match.entity("subject"), sentiment),
                kind="conversation",
            )
        if intent is Intent.COMPLIMENT:
            return AssistantReply(self.conversation.compliment(sentiment), kind="conversation")
        if intent is Intent.INSULT:
            return AssistantReply(self.conversation.insult(), kind="conversation")
        if intent is Intent.SMALLTALK:
            return AssistantReply(
                self.conversation.smalltalk(text, sentiment), kind="conversation"
            )

        suggestions = self.knowledge.suggestions(text, limit=3)
        bare_topic = self._bare_topic_reply(text, context)
        if bare_topic is not None:
            return bare_topic
        card = self.facts.card(text)
        if card is not None:
            return AssistantReply(card, kind="knowledge", meta={"fact_card": True})
        return AssistantReply(
            self.responses.fallback(text, suggestions=suggestions, sentiment=sentiment),
            kind="fallback",
        )

    def _bare_topic_reply(
        self,
        text: str,
        context: ConversationContext,
    ) -> AssistantReply | None:
        """Answer a bare topic word such as `gravity` or `photosynthesis`."""

        if not re.fullmatch(r"[^\W\d_][\w'’-]*[.!?]?", text.strip(), re.UNICODE):
            return None
        resolution = self.knowledge.resolve(text)
        if (
            resolution.entry is None
            or resolution.ambiguous
            or resolution.confidence < 0.8
        ):
            return None
        return self._knowledge_answer(resolution.entry, context)

    # -- maths ------------------------------------------------------------
    def _math_reply(
        self,
        text: str,
        sentiment: str,
        context: ConversationContext,
    ) -> AssistantReply:
        result = self.math.calculate(text)
        context.last_math_expression = result.expression or text
        context.last_math_kind = result.kind
        return AssistantReply(
            self.responses.math_text(result, sentiment=sentiment),
            kind="math",
            meta={"math_kind": result.kind, "expression": result.expression},
        )

    def _plot_reply(self, text: str, context: ConversationContext) -> AssistantReply:
        result = self.math.plot(text, output_dir=self.plot_dir, theme=self.theme)
        context.last_plot_expression = result.expression
        context.last_math_expression = result.expression
        context.last_math_kind = "plot"
        return AssistantReply(
            self.responses.plot_text(result),
            kind="plot",
            image_path=result.plot_path,
            meta={"expression": result.expression},
        )

    # -- memory -----------------------------------------------------------
    def _memory_save(
        self,
        match: IntentMatch,
        context: ConversationContext,
        sentiment: str,
    ) -> AssistantReply:
        fact_text = match.entity("fact") or match.subject
        category = match.entity("category") or "general"
        saved = self.memory.save(fact_text, category=category)
        self._note_name(context, saved.fact.fact)
        return AssistantReply(
            self.responses.memory_saved(
                saved.fact, created=saved.created, sentiment=sentiment
            ),
            kind="memory",
            meta={"memory_id": saved.fact.id},
        )

    def _memory_forget(
        self,
        match: IntentMatch,
        context: ConversationContext,
        sentiment: str,
    ) -> AssistantReply:
        query = match.entity("query").strip()
        if not query or self.memory.is_ambiguous(query):
            facts = self.memory.all(limit=30)
            reason = (
                "That target is too generic to match safely."
                if query
                else "Tell me which fact to remove."
            )
            return AssistantReply(
                self.responses.memory_list(facts, sentiment=sentiment)
                + f"\n\n{reason} Use `forget 3` or `forget cheese`.",
                kind="memory",
            )
        removed = self.memory.forget(query)
        if removed and context.user_name:
            if any("name" in fact.fact.lower() for fact in removed):
                context.user_name = None
        return AssistantReply(
            self.responses.memory_forgotten(removed, sentiment=sentiment),
            kind="memory",
        )

    # -- documents --------------------------------------------------------
    def _active_document(self, context: ConversationContext) -> DocumentRecord | None:
        if context.active_document_id:
            record = self.db.get_document(context.active_document_id)
            if record is not None:
                return record
        documents = self.db.list_documents(limit=1)
        if documents:
            context.active_document_id = documents[0].id
            context.active_document_name = documents[0].name
            return documents[0]
        return None

    def _document_summary(
        self,
        context: ConversationContext,
        sentiment: str,
    ) -> AssistantReply:
        record = self._active_document(context)
        if record is None:
            return AssistantReply(
                "**No document is loaded.**\n\nOpen the **Documents** page, import a TXT or "
                "PDF file, then ask me to summarise it.",
                kind="document",
            )
        summary = self.documents.summarize(record.text, sentences=5)
        keywords = self.documents.keywords(record.text, limit=8)
        return AssistantReply(
            self.responses.document_summary(
                record, summary, keywords, sentiment=sentiment
            ),
            kind="document",
            meta={"document_id": record.id},
        )

    def _document_search(
        self,
        match: IntentMatch,
        context: ConversationContext,
        sentiment: str,
    ) -> AssistantReply:
        query = match.entity("query").strip()
        if not query:
            return AssistantReply(
                "What should I look for? Try `search the document for photosynthesis`.",
                kind="document",
            )
        record = self._active_document(context)
        if record is None:
            return AssistantReply(
                "**No document is loaded.** Import a file on the Documents page first.",
                kind="document",
            )
        matches = self.documents.search(record.text, query)
        return AssistantReply(
            self.responses.document_search(
                record, query, matches, sentiment=sentiment
            ),
            kind="document",
            meta={"document_id": record.id, "query": query},
        )

    def _document_question(
        self,
        match: IntentMatch,
        context: ConversationContext,
        sentiment: str,
    ) -> AssistantReply:
        """Answer a question across every imported document, with citations."""

        query = (match.entity("query") or match.subject).strip(" .?!")
        if not query:
            return AssistantReply(
                "**What should I look for?** Try `what do my documents say about budgets`.",
                kind="document",
            )

        records = self.db.list_documents(limit=MAX_CORPUS_DOCUMENTS)
        if not self.document_citations:
            return AssistantReply(
                self.responses.document_qa_disabled(documents=len(records)),
                kind="document",
            )
        if not records:
            return AssistantReply(
                "**No documents are loaded.**\n\nImport a TXT or PDF file on the "
                "**Documents** page, then ask again.",
                kind="document",
            )

        corpus = self.documents.corpus(
            CorpusDocument(record.id, record.name, record.kind, record.text)
            for record in records
        )
        passages = rank_passages(
            corpus,
            query,
            limit=3,
            boost_document_id=context.active_document_id,
        )
        if not passages:
            return AssistantReply(
                self.responses.document_answer_missing(query, documents=len(records)),
                kind="document",
            )
        return AssistantReply(
            self.responses.document_answer(
                query, passages, documents=len(records), sentiment=sentiment
            ),
            kind="document",
            meta={
                "query": query,
                "citations": [passage.citation for passage in passages],
            },
        )

    # -- knowledge --------------------------------------------------------
    def _knowledge_answer(
        self,
        entry: KnowledgeEntry,
        context: ConversationContext,
    ) -> AssistantReply:
        context.last_topic = entry.title
        context.seen_topics.add(entry.key)
        context.pending_choices.clear()
        context.pending_question = None
        related = [
            item
            for item in self.knowledge.entries
            if item.key != entry.key and set(item.tags) & set(entry.tags)
        ][:2]
        return AssistantReply(
            self.responses.knowledge_related(entry, related),
            kind="knowledge",
            meta={"topic": entry.key},
        )

    def _pending_choice(
        self,
        text: str,
        context: ConversationContext,
    ) -> KnowledgeEntry | None:
        if not context.pending_choices:
            return None
        clean = re.sub(r"[^a-z0-9 ]+", " ", text.lower())
        clean = re.sub(r"\s+", " ", clean).strip()
        if not clean:
            return None
        keys = list(context.pending_choices.values())
        if clean.isdigit():
            index = int(clean) - 1
            if 0 <= index < len(keys):
                return next(
                    (entry for entry in self.knowledge.entries if entry.key == keys[index]),
                    None,
                )
        for label, key in context.pending_choices.items():
            label_clean = re.sub(r"[^a-z0-9 ]+", " ", label.lower())
            label_clean = re.sub(r"\s+", " ", label_clean).strip()
            if clean == label_clean or (
                len(clean) >= 3 and (clean in label_clean or label_clean in clean)
            ):
                return next(
                    (entry for entry in self.knowledge.entries if entry.key == key),
                    None,
                )
        return None

    def _clarify_knowledge(
        self,
        question: str,
        resolution: LookupResult,
        context: ConversationContext,
    ) -> AssistantReply:
        entries = [
            entry
            for entry in (resolution.entry, *resolution.alternatives)
            if entry is not None
        ]
        context.pending_question = question
        context.pending_choices = {entry.title: entry.key for entry in entries}
        lines = [
            f"I found more than one plausible topic for **{question.strip()}**.",
            "",
        ]
        for index, entry in enumerate(entries, start=1):
            first_sentence = re.split(r"(?<=[.!?])\s+", entry.body)[0]
            lines.append(f"{index}. **{entry.title}** — {first_sentence}")
        lines.extend(["", "Reply with a number or the topic name."])
        return AssistantReply(
            "\n".join(lines),
            kind="clarification",
            meta={"choices": [entry.key for entry in entries]},
        )

    def _knowledge_reply(
        self,
        match: IntentMatch,
        context: ConversationContext,
        sentiment: str,
    ) -> AssistantReply:
        subject = match.entity("subject") or match.subject
        resolution = self.knowledge.resolve(subject)
        if resolution.entry is not None:
            if resolution.ambiguous:
                return self._clarify_knowledge(subject, resolution, context)
            return self._knowledge_answer(resolution.entry, context)

        card = self.facts.card(subject or match.subject)
        if card is not None:
            return AssistantReply(card, kind="knowledge", meta={"fact_card": True})

        facts = self.memory.recall(subject) if subject else []
        if facts:
            return AssistantReply(
                self.responses.memory_list(facts, query=subject, sentiment=sentiment),
                kind="memory",
            )

        suggestions = self.knowledge.suggestions(subject or match.subject, limit=3)
        return AssistantReply(
            self.responses.fallback(
                subject or match.subject,
                suggestions=suggestions,
                sentiment=sentiment,
            ),
            kind="fallback",
        )

    # -- runtime ----------------------------------------------------------
    def _time_reply(self) -> AssistantReply:
        now = datetime.now().astimezone()
        offset = now.strftime("%z")
        pretty_offset = f"UTC{offset[:3]}:{offset[3:]}" if offset else "local time"
        label = f"{now.strftime('%H:%M:%S')} ({pretty_offset})"
        return AssistantReply(
            f"**Time** — {label}\n\n{now.strftime('%A')}, {now.day} "
            f"{now.strftime('%B %Y')}",
            kind="runtime",
        )

    def _date_reply(self) -> AssistantReply:
        now = datetime.now().astimezone()
        return AssistantReply(
            f"**Date** — {now.strftime('%A')}, {now.day} {now.strftime('%B %Y')}\n\n"
            f"ISO format: `{now.date().isoformat()}`",
            kind="runtime",
        )

    def _follow_up(self, context: ConversationContext, sentiment: str) -> AssistantReply:
        if context.riddle_id:
            riddle = self.conversation.get_riddle(context.riddle_id)
            if riddle is not None:
                return AssistantReply(
                    self.responses.riddle_hint(
                        riddle.hint, attempts=context.riddle_attempts
                    ),
                    kind="riddle",
                )

        if context.last_assistant_intent == Intent.JOKE.value:
            return self._joke_reply(context, sentiment)

        if context.last_topic:
            entry = self.knowledge.lookup(context.last_topic)
            if entry is not None:
                related = [
                    item
                    for item in self.knowledge.entries
                    if item.key not in context.seen_topics
                    and item.key != entry.key
                    and set(item.tags) & set(entry.tags)
                ][:3]
                if related:
                    return self._knowledge_answer(related[0], context)
                return AssistantReply(
                    f"I've reached the edge of my **{entry.title}** cluster. "
                    "Try another topic name, or ask me for a different angle on this one.",
                    kind="text",
                )

        if context.last_math_expression:
            method = _METHOD_NOTES.get(
                context.last_math_kind or "",
                "SymPy evaluated it exactly; the steps above show each rule I applied.",
            )
            expression = context.last_math_expression
            return AssistantReply(
                f"**More on `{expression}`**\n\n{method}\n\n"
                f"Want a picture? Try `plot {expression}`.",
                kind="math",
            )

        if context.last_reply:
            return AssistantReply(
                "The previous answer is everything I have on that. "
                "If you want a different angle, name the specific part and I'll dig again.",
                kind="text",
            )

        return AssistantReply(self.conversation.follow_up_fallback(), kind="text")

    # -- riddles ----------------------------------------------------------
    def _joke_reply(
        self,
        context: ConversationContext,
        sentiment: str,
    ) -> AssistantReply:
        joke = self.conversation.joke(context.joke_ids)
        context.joke_ids.add(joke.id)
        context.last_joke_id = joke.id
        quip = self.personality.maybe_quip("joke", sentiment=sentiment, chance=0.3)
        body = self.conversation.format_joke(joke)
        return AssistantReply(
            f"{body}\n\n{quip}" if quip else body,
            kind="conversation",
            meta={"joke_id": joke.id},
        )

    # -- riddles ----------------------------------------------------------
    @staticmethod
    def _set_riddle(context: ConversationContext, riddle: Riddle) -> None:
        context.riddle_id = riddle.id
        context.riddle_question = riddle.question
        context.riddle_answer = riddle.solution
        context.riddle_attempts = 0

    @staticmethod
    def _clear_riddle(context: ConversationContext) -> None:
        context.riddle_id = None
        context.riddle_question = None
        context.riddle_answer = None
        context.riddle_attempts = 0

    def _riddle_interaction(
        self,
        text: str,
        match: IntentMatch,
        context: ConversationContext,
    ) -> AssistantReply | None:
        if not context.riddle_id:
            return None
        riddle = self.conversation.get_riddle(context.riddle_id)
        if riddle is None:
            self._clear_riddle(context)
            return None

        lowered = text.lower().strip()
        words = lowered.split()

        if re.search(r"\b(?:hint|clue|stuck)\b", lowered):
            context.riddle_attempts += 1
            return AssistantReply(
                self.responses.riddle_hint(
                    riddle.hint, attempts=context.riddle_attempts
                ),
                kind="riddle",
            )

        if re.search(
            r"\b(?:give up|what(?:'s| is) the answer|tell me the answer|"
            r"reveal the answer|solution)\b",
            lowered,
        ):
            self._clear_riddle(context)
            return AssistantReply(
                f"{self.conversation.riddle_reveal(riddle)}.\n\n"
                "Take the moral victory; I'm a rule engine.",
                kind="riddle",
            )

        # Only bare utterances count as guesses. Known questions keep working while
        # a riddle is pending instead of being treated as an answer. A solution
        # such as "Your name" may classify as identity, so check the guess before
        # intent eligibility rejects it.
        looks_like_question = bool(
            "?" in lowered
            or re.match(
                r"^(?:what|who|when|where|why|how|which|is|are|do|does|did|"
                r"can|could|would|will|tell|explain|define)\b",
                lowered,
            )
        )
        is_guess = len(words) <= 10 and not looks_like_question

        if is_guess and self.conversation.check_riddle_answer(text, riddle):
            self._clear_riddle(context)
            return AssistantReply(
                self.responses.riddle_correct(riddle.solution), kind="riddle"
            )

        eligible = match.intent is Intent.UNKNOWN and is_guess
        if not eligible:
            return None

        context.riddle_attempts += 1
        if context.riddle_attempts >= 3:
            self._clear_riddle(context)
            return AssistantReply(
                "Still not it. I'll put us both out of our misery:\n\n"
                f"{self.conversation.riddle_reveal(riddle)}.",
                kind="riddle",
            )
        return AssistantReply(
            self.responses.riddle_wrong(
                riddle.hint, attempts=context.riddle_attempts
            ),
            kind="riddle",
        )

    # -- commands ---------------------------------------------------------
    def _register_commands(self) -> None:
        def register(
            name: str,
            usage: str,
            description: str,
            handler,
            *,
            aliases: tuple[str, ...] = (),
            category: str = "general",
        ) -> None:
            self.commands.register(
                CommandSpec(
                    name=name,
                    usage=usage,
                    description=description,
                    aliases=aliases,
                    category=category,
                ),
                handler,
            )

        register("help", "/help", "List every command.", self._cmd_help, category="core")
        register("about", "/about", "What R-AGI is, and what it is not.", self._cmd_about, category="core")
        register("time", "/time", "Current local time.", self._cmd_time, category="core")
        register("date", "/date", "Today's date.", self._cmd_date, category="core")
        register(
            "math",
            "/math <expression>",
            "Evaluate, solve or differentiate an expression.",
            self._cmd_math,
            category="tools",
        )
        register(
            "history",
            "/history [count]",
            "Show recent messages in this conversation.",
            self._cmd_history,
            category="conversation",
        )
        register(
            "clear",
            "/clear",
            "Delete this conversation's messages.",
            self._cmd_clear,
            aliases=("reset",),
            category="conversation",
        )
        register(
            "remember",
            "/remember <fact>",
            "Save a fact to persistent memory.",
            self._cmd_remember,
            aliases=("save",),
            category="memory",
        )
        register(
            "recall",
            "/recall [query]",
            "List saved memories, optionally filtered.",
            self._cmd_recall,
            aliases=("memories",),
            category="memory",
        )
        register(
            "forget",
            "/forget <id or text>",
            "Remove a saved memory.",
            self._cmd_forget,
            category="memory",
        )
        register(
            "diagnostics",
            "/diagnostics",
            "Live system vitals and runtime statistics.",
            self._cmd_diagnostics,
            aliases=("sysinfo",),
            category="system",
        )
        register(
            "settings",
            "/settings",
            "Open the settings page.",
            self._cmd_settings,
            aliases=("prefs",),
            category="system",
        )
        register(
            "exit",
            "/exit",
            "Close R-AGI.",
            self._cmd_exit,
            aliases=("quit",),
            category="system",
        )

    def _handle_command(self, text: str) -> AssistantReply:
        result = self.commands.handle(text)
        if not result.handled:
            return AssistantReply("That didn't look like a command.")
        return AssistantReply(
            result.output,
            kind="error" if result.error else "command",
            action=result.action,
            payload=result.payload,
            persist=result.persist,
            meta=dict(result.meta),
        )

    def _cmd_help(self, arguments: str) -> CommandResult:
        return CommandResult(output=self.commands.help_text())

    def _cmd_about(self, arguments: str) -> CommandResult:
        return CommandResult(
            output=(
                f"**{config.APP_FULL_NAME} ({config.APP_NAME})**\n\n"
                f"Version {config.APP_VERSION} · build {config.APP_BUILD}\n\n"
                f"{config.APP_DESCRIPTION}\n\n"
                "- Built with Python, PySide6, SymPy, SQLite and Matplotlib.\n"
                "- No language model, no neural network, no cloud inference, no telemetry.\n"
                "- Everything runs offline and stays inside this project folder.\n\n"
                f"*{config.DISCLAIMER}*"
            )
        )

    def _cmd_time(self, arguments: str) -> CommandResult:
        return CommandResult(output=self._time_reply().text)

    def _cmd_date(self, arguments: str) -> CommandResult:
        return CommandResult(output=self._date_reply().text)

    def _cmd_math(self, arguments: str) -> CommandResult:
        if not arguments.strip():
            return CommandResult(
                output="Usage: `/math 2 + 2`, `/math solve 2x + 3 = 7` or `/math derivative of x^3`.",
                error=True,
            )
        try:
            result = self.math.calculate(arguments)
        except MathError as exc:
            return CommandResult(output=f"**Mathematics**\n\n{exc}", error=True)
        return CommandResult(
            output=self.responses.math_text(result, sentiment="neutral"),
            meta={"math_kind": result.kind},
        )

    def _cmd_history(self, arguments: str) -> CommandResult:
        conversation_id = self._current_conversation()
        if not conversation_id:
            return CommandResult(output="No active conversation.", error=True)
        limit = 10
        if arguments.strip():
            try:
                limit = max(1, min(50, int(arguments.strip())))
            except ValueError:
                return CommandResult(output="Usage: `/history 20`", error=True)
        messages = self.db.messages_for(conversation_id)
        if not messages:
            return CommandResult(output="This conversation is empty. A blank page, technically.")
        recent = messages[-limit:]
        lines = [f"**Last {len(recent)} message{'s' if len(recent) != 1 else ''}**", ""]
        for message in recent:
            speaker = "You" if message.role == "user" else "R-AGI"
            preview = re.sub(r"\s+", " ", message.content).strip()
            if len(preview) > 150:
                preview = preview[:149].rstrip() + "…"
            lines.append(f"- `{format_clock(message.created_at)}` **{speaker}** — {preview}")
        return CommandResult(output="\n".join(lines))

    def _cmd_clear(self, arguments: str) -> CommandResult:
        conversation_id = self._current_conversation()
        if not conversation_id:
            return CommandResult(output="No active conversation.", error=True)
        count = self.db.clear_messages(conversation_id)
        context = self.contexts.peek(conversation_id)
        if context is not None:
            context.clear()
        logger.info("Cleared %d messages in %s", count, conversation_id)
        return CommandResult(
            output=(
                f"Cleared **{count}** message{'s' if count != 1 else ''} from this conversation. "
                "Saved memories are untouched."
            ),
            action="clear_chat",
        )

    def _cmd_remember(self, arguments: str) -> CommandResult:
        fact = arguments.strip()
        if not fact:
            return CommandResult(
                output="Usage: `/remember I prefer metric units`", error=True
            )
        try:
            saved = self.memory.save(fact)
        except MemoryError as exc:
            return CommandResult(output=f"**Memory**\n\n{exc}", error=True)
        return CommandResult(
            output=self.responses.memory_saved(saved.fact, created=saved.created),
            meta={"memory_id": saved.fact.id},
        )

    def _cmd_recall(self, arguments: str) -> CommandResult:
        query = arguments.strip()
        facts = self.memory.recall(query or None)
        return CommandResult(output=self.responses.memory_list(facts, query=query))

    def _cmd_forget(self, arguments: str) -> CommandResult:
        query = arguments.strip()
        if not query:
            facts = self.memory.all(limit=30)
            return CommandResult(
                output=self.responses.memory_list(facts)
                + "\n\nUse `/forget 3` or `/forget that fact`."
            )
        removed = self.memory.forget(query)
        return CommandResult(output=self.responses.memory_forgotten(removed))

    def _cmd_diagnostics(self, arguments: str) -> CommandResult:
        snapshot = self.diagnostics.snapshot(self.db.stats())
        return CommandResult(
            output=self.responses.diagnostics_text(snapshot),
            action="open_diagnostics",
            payload=snapshot,
        )

    def _cmd_settings(self, arguments: str) -> CommandResult:
        return CommandResult(
            output="Opening settings. Themes, personality, voice and memory live there.",
            action="open_settings",
        )

    def _cmd_exit(self, arguments: str) -> CommandResult:
        return CommandResult(
            output="Closing R-AGI. Your conversations and memories stay on this machine.",
            action="exit",
            persist=False,
        )

    # -- helpers ----------------------------------------------------------
    def _current_conversation(self) -> str | None:
        return getattr(self._local, "conversation_id", None)

    def _ensure_title(self, conversation_id: str, first_message: str) -> None:
        conversation = self.db.get_conversation(conversation_id)
        if conversation is None:
            return
        if conversation.title not in {"New conversation", "Untitled conversation", ""}:
            return
        title = _make_title(first_message)
        if title:
            self.db.rename_conversation(conversation_id, title)

    def _saved_name(self) -> str | None:
        try:
            facts = self.db.search_memories("name", limit=10)
        except Exception:  # noqa: BLE001 - non-critical flourish
            return None
        for fact in facts:
            match = re.search(
                r"\bmy name is\s+([A-Za-z][A-Za-z'\-]{0,40})", fact.fact, re.IGNORECASE
            )
            if match:
                return match.group(1).strip(" .,!")
        return None

    @staticmethod
    def _note_name(context: ConversationContext, fact: str) -> None:
        match = re.search(
            r"\bmy name is\s+([A-Za-z][A-Za-z'\-]{0,40})", fact, re.IGNORECASE
        )
        if match:
            context.user_name = match.group(1).strip(" .,!")


_METHOD_NOTES: dict[str, str] = {
    "evaluate": (
        "I parsed the expression with SymPy and evaluated it using exact rational "
        "arithmetic. Decimal expansions appear only when they add information."
    ),
    "solve": (
        "I moved every term to one side, solved the resulting equation for the variable, "
        "then substituted each candidate back to verify it."
    ),
    "derivative": (
        "I differentiated term by term with the power rule and standard derivative rules. "
        "The sum of those pieces is the derivative."
    ),
    "integral": (
        "I integrated term by term and added the constant of integration. SymPy can return "
        "an unevaluated integral when no elementary antiderivative exists."
    ),
    "simplify": "I rewrote the expression in a simpler equivalent form.",
    "factor": "I factored the expression over the rationals.",
    "expand": "I distributed the products and powers.",
    "plot": (
        "I evaluated the expression across the requested interval, skipped non-real "
        "points, and rendered the result locally with Matplotlib."
    ),
}


def _make_title(text: str) -> str:
    clean = text.strip()
    if clean.startswith("/"):
        clean = clean[1:] + " command"
    clean = re.sub(r"```.*?```", " ", clean, flags=re.DOTALL)
    clean = re.sub(r"[*_`#>]+", "", clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    if not clean:
        return "New conversation"
    words = clean.split()
    title = " ".join(words[:8])
    if len(title) > 56:
        title = title[:55].rstrip() + "…"
    return title[:1].upper() + title[1:]


__all__ = ["Brain", "AssistantReply"]
