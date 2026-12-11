"""Explicit, inspectable turn routing.

The pre-P1 brain answered a turn with one 150-line ``if`` chain. The order of
those branches *is* the assistant's precedence rules - a pending clarification
beats a riddle, a riddle beats a fact, a fact beats the semantic pipeline - but
nothing in the code said so, and nothing stopped a new branch from being
inserted in the wrong place.

:class:`Router` keeps the same order as a tuple of :class:`Route` records. Each
route declares the intents it answers (an empty tuple means "always
considered"), so:

* the precedence is one readable list, and
* an intent that no route claims is a test failure instead of a silent fall
  through to the fallback.

Route order below is the pre-P1 branch order, verbatim. Handlers moved from
:class:`core.brain.Brain` without behaviour changes; the parity corpus in
``evaluation/datasets/parity.jsonl`` is what proves that.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

import config
from core.answer import AssistantReply, SourceRef, TraceStep
from core.compositional import split_clauses
from core.context import ContextStore, ConversationContext
from core.errors import RouteError
from core.feedback import FeedbackError
from core.intent import Intent, IntentClassifier, IntentMatch
from core.memory import MemoryError
from core.pipeline import TurnTimer
from core.response_engine import format_clock
from core.services import MAX_CORPUS_DOCUMENTS, Services
from database.database import DocumentRecord
from engines.commands import CommandResult, CommandSpec
from engines.conversation import Riddle
from engines.knowledge import KnowledgeEntry, LookupResult
from engines.math_notation import MathNotationError, parse_request
from engines.mathematics import MathError
from engines.reasoning.explain import trace_steps
from features.codeintel.query import patch_answer, patch_request
from features.documents import CorpusDocument, rank_passages

logger = logging.getLogger(__name__)

__all__ = ["Route", "Router", "Turn", "TurnHost"]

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

#: Intents answered by the "social openers" route, in intent-enum order.
_SOCIAL_OPEN = (
    Intent.GREETING,
    Intent.FAREWELL,
    Intent.THANKS,
    Intent.APOLOGY,
    Intent.HOW_ARE_YOU,
    Intent.IDENTITY,
    Intent.CAPABILITIES,
    Intent.HELP,
)

#: Intents answered by the "social replies" route.
_SOCIAL_REPLY = (
    Intent.OPINION,
    Intent.COMPLIMENT,
    Intent.INSULT,
    Intent.SMALLTALK,
)

#: Lead-ins a standalone knowledge clause may carry. Anything else (a bare
#: comparison verb such as "compare Germany", an imperative with operands)
#: is not a knowledge clause this layer may claim.
_COMPOSITIONAL_LEAD = re.compile(
    r"^(?:please\s+)?(?:tell\s+me\s+about|what\s+is|what's|who\s+is|"
    r"when\s+(?:did|was|is)|where\s+is|explain|describe|define)\s+(.+)$",
    re.IGNORECASE,
)
_COMPOSITIONAL_BARE = re.compile(r"^[^\W\d_][\w'’-]*(?: [\w'’-]+){0,3}$", re.UNICODE)


#: Whole-turn math operations whose operand list itself uses `and` or
#: commas ("mean of 4, 8 and 15", "compare 2^10 and 1000"): the joiner is
#: part of the operation, not a clause boundary, so these turns are never
#: decomposed. Matrix operations are safe to split (their commas sit at
#: bracket depth), and systems decline on their own because a lone system
#: equation cannot stand alone as a clause.
_COMPOSITIONAL_EXCLUDED_OPS = frozenset(
    {
        "compare",
        "gcd",
        "lcm",
        "mean",
        "median",
        "mode",
        "variance",
        "stdev",
    }
)


def _compositional_subject(clause: str) -> str | None:
    """The topic a knowledge clause is about, or ``None`` if it is not one.

    Only a question-shaped clause (``what is gravity``) or a bare topic
    (``gravity``) qualifies, so a fragment carved out of a comparison or a
    ranking can never be claimed as a knowledge clause.
    """

    text = clause.strip().rstrip("?!.")
    lead = _COMPOSITIONAL_LEAD.match(text)
    if lead:
        subject = lead.group(1).strip(" ?.!")
        return subject or None
    if _COMPOSITIONAL_BARE.fullmatch(text):
        return text
    return None


class TurnHost(Protocol):
    """The narrow surface the router needs from whoever owns the conversation."""

    @property
    def contexts(self) -> ContextStore: ...

    def current_conversation(self) -> str | None: ...


@dataclass(slots=True)
class Turn:
    """Everything the router may read about one user turn."""

    text: str
    match: IntentMatch
    context: ConversationContext
    route: str | None = None

    @property
    def sentiment(self) -> str:
        return self.match.sentiment

    @property
    def intent(self) -> Intent:
        return self.match.intent


@dataclass(frozen=True, slots=True)
class Route:
    """One step of the precedence list.

    ``intents`` empty means the route is always considered and decides for
    itself whether it applies (returning ``None`` to pass the turn on).
    """

    name: str
    description: str
    intents: tuple[Intent, ...]
    handler: Callable[[Turn], AssistantReply | None] = field(repr=False)

    def claims(self, intent: Intent) -> bool:
        return not self.intents or intent in self.intents


class Router:
    """Dispatch one turn along the declared routes, in order."""

    def __init__(self, services: Services, host: TurnHost) -> None:
        self.services = services
        self.host = host
        # Used only to classify individual clauses of a compound turn; the
        # turn itself was already classified by the brain.
        self._clause_intents = IntentClassifier()
        self.routes: tuple[Route, ...] = self._build_routes()
        self._register_commands()

    # -- public surface ---------------------------------------------------
    def dispatch(
        self, turn: Turn, timer: TurnTimer | None = None
    ) -> AssistantReply:
        """Return the first reply a route produces, or raise :class:`RouteError`."""

        for route in self.routes:
            if not route.claims(turn.intent):
                continue
            reply = route.handler(turn)
            if reply is None:
                continue
            turn.route = route.name
            if timer is not None:
                timer.mark(f"route.{route.name}")
            return reply
        raise RouteError(f"no route answered intent {turn.intent.value!r}")

    def describe(self) -> list[dict[str, Any]]:
        """The precedence table as data, for tests and the diagnostics page."""

        return [
            {
                "name": route.name,
                "description": route.description,
                "intents": [intent.value for intent in route.intents],
            }
            for route in self.routes
        ]

    def route_names(self) -> tuple[str, ...]:
        return tuple(route.name for route in self.routes)

    # -- the precedence table ---------------------------------------------
    def _build_routes(self) -> tuple[Route, ...]:
        return (
            Route(
                "pending_clarification",
                "Answer a pending 'which topic did you mean?' question.",
                (),
                self._route_pending_clarification,
            ),
            Route(
                "riddle",
                "Interpret a turn while a riddle is pending (hint, guess, reveal).",
                (),
                self._route_riddle,
            ),
            Route(
                "facts",
                "Answer directly from the structured fact tables.",
                (),
                self._route_facts,
            ),
            Route(
                "relations",
                "Walk curated typed edges: what causes, what is part of, how X and Y connect.",
                (),
                self._route_relations,
            ),
            Route(
                "reasoning",
                "Derive an answer from premises: yes/no comparisons and chains.",
                (),
                self._route_reasoning,
            ),
            Route(
                "patch",
                "Show the analyst's proposed patch for a module, without applying it.",
                (),
                self._route_patch,
            ),
            Route(
                "compositional",
                "Split ';'/'and'-joined clauses that each stand alone "
                "(at least one math clause); otherwise pass the turn on.",
                (),
                self._route_compositional,
            ),
            Route(
                "semantic",
                "Handle multi-part, comparative and follow-up requests.",
                (),
                self._route_semantic,
            ),
            Route(
                "command",
                "Run a slash command.",
                (Intent.COMMAND,),
                self._route_command,
            ),
            Route(
                "social",
                "Greetings, farewells, identity, capabilities and help.",
                _SOCIAL_OPEN,
                self._route_social,
            ),
            Route("joke", "Tell a joke.", (Intent.JOKE,), self._route_joke),
            Route(
                "riddle_start",
                "Start a riddle and store it in the conversation.",
                (Intent.RIDDLE,),
                self._route_riddle_start,
            ),
            Route(
                "math",
                "Evaluate, solve or simplify an expression.",
                (Intent.MATH,),
                self._route_math,
            ),
            Route(
                "plot",
                "Render an expression to a local image.",
                (Intent.PLOT,),
                self._route_plot,
            ),
            Route(
                "memory",
                "Save, list, forget or clear rememberable facts.",
                (
                    Intent.MEMORY_SAVE,
                    Intent.MEMORY_RECALL,
                    Intent.MEMORY_FORGET,
                    Intent.MEMORY_CLEAR,
                ),
                self._route_memory,
            ),
            Route(
                "documents",
                "Summarise, search or answer from imported documents.",
                (
                    Intent.DOCUMENT_SUMMARY,
                    Intent.DOCUMENT_SEARCH,
                    Intent.DOCUMENT_QUESTION,
                ),
                self._route_documents,
            ),
            Route(
                "knowledge",
                "Answer a curated knowledge-base topic.",
                (Intent.KNOWLEDGE,),
                self._route_knowledge,
            ),
            Route(
                "clock",
                "Report the current time or date.",
                (Intent.TIME, Intent.DATE),
                self._route_clock,
            ),
            Route(
                "diagnostics",
                "Report live system vitals.",
                (Intent.DIAGNOSTICS,),
                self._route_diagnostics,
            ),
            Route(
                "follow_up",
                "Continue the previous topic, joke, riddle or calculation.",
                (Intent.FOLLOW_UP,),
                self._route_follow_up,
            ),
            Route(
                "social_reply",
                "Opinions, compliments, insults and small talk.",
                _SOCIAL_REPLY,
                self._route_social_reply,
            ),
            Route(
                "fallback",
                "Last resort: a bare topic, a fact card, suggestions or an apology.",
                (),
                self._route_fallback,
            ),
        )

    # -- always-considered routes -----------------------------------------
    def _route_pending_clarification(self, turn: Turn) -> AssistantReply | None:
        context = turn.context
        if not context.pending_choices:
            return None
        if not turn.text.lstrip().startswith("/"):
            chosen = self._pending_choice(turn.text, context)
            if chosen is not None:
                return self._knowledge_answer(chosen, context)
        context.pending_choices.clear()
        context.pending_question = None
        return None

    def _route_riddle(self, turn: Turn) -> AssistantReply | None:
        return self._riddle_interaction(turn.text, turn.match, turn.context)

    def _route_facts(self, turn: Turn) -> AssistantReply | None:
        fact_reply = self.services.facts.answer(turn.text)
        if fact_reply is None:
            return None
        # Remember the subject so `any more?` can follow up on it later.
        fact_topic = self.services.facts.topic(turn.text)
        sources: tuple[SourceRef, ...] = ()
        if fact_topic:
            turn.context.last_topic = fact_topic
            turn.context.last_topic_source = "fact"
            sources = (SourceRef("fact", fact_topic),)
        else:
            # Comparisons name both entities, but topic() only resolves
            # attribute and ranking questions; recover the named entities
            # from the table they were actually answered from.
            sources = self._named_fact_sources(turn.text)
        return AssistantReply(
            fact_reply,
            kind="knowledge",
            meta={"fact_query": turn.text},
            sources=sources,
        )

    def _named_fact_sources(self, text: str) -> tuple[SourceRef, ...]:
        """Fact sources for table entities named in ``text``, in mention order."""

        lowered = text.lower()
        found: list[tuple[int, str]] = []
        for entity in self.services.facts.entities:
            positions = [
                match.start()
                for term in entity.terms
                if (match := re.search(rf"\b{re.escape(term.lower())}\b", lowered))
            ]
            if positions:
                found.append((min(positions), entity.name))
        found.sort()
        return tuple(SourceRef("fact", name) for _, name in found)

    def _route_relations(self, turn: Turn) -> AssistantReply | None:
        """Answer from the curated relationship table, or pass the turn on.

        Only curated edges are returned, so every hop can be checked against
        ``engines/knowledge_graph.py``. An endpoint that is not a topic, or a
        topic with no matching edge, is left to the ordinary knowledge route so
        the refusal keeps its usual wording instead of sounding like a graph
        error.
        """

        if not self.services.flags.get("relations", True):
            return None
        answer = self.services.relations.answer(turn.text)
        if answer is None or answer.kind == "unknown_topic":
            return None
        context = turn.context
        if answer.subject is not None:
            context.last_topic = answer.subject.title
            context.last_topic_source = "knowledge"
            context.seen_topics.add(answer.subject.key)
        sources: list[SourceRef] = []
        if answer.subject is not None:
            sources.append(
                SourceRef("knowledge", answer.subject.title, answer.subject.key)
            )
        for hop in answer.hops:
            sources.append(SourceRef("rule", hop.evidence, "knowledge_graph"))
        text = answer.text
        if answer.kind == "answers":
            text += (
                "\n\n_Curated edges only: every line above is a row in "
                "`engines/knowledge_graph.py`._"
            )
        return AssistantReply(
            text,
            kind="knowledge",
            meta={
                "relations": answer.kind,
                "edges": list(answer.meta.get("edges", [])),
            },
            sources=tuple(sources),
        )

    def _route_reasoning(self, turn: Turn) -> AssistantReply | None:
        """Answer a yes/no or chain question by derivation (U6).

        Only the shapes no other engine answers are claimed, and an unrecognised
        entity is handed back to the normal routes so the refusal keeps its
        usual wording.
        """

        if not self.services.flags.get("reasoning", True):
            return None
        answer = self.services.reasoning.answer(turn.text)
        if answer is None or answer.kind == "unknown_entity":
            return None
        text = answer.text
        sources: list[SourceRef] = [
            SourceRef("rule", derivation.rule, "reasoning")
            for derivation in answer.derivations
        ]
        for premise in answer.premises:
            sources.append(SourceRef("fact", premise, "reasoning"))
        trace = tuple(
            TraceStep(label=label, detail=detail, data=data)
            for label, detail, data in trace_steps(answer.derivations)
        )
        return AssistantReply(
            text,
            kind="knowledge",
            meta={
                "reasoning": answer.kind,
                "rule": answer.meta.get("rule"),
                "premises": list(answer.premises),
                "truncated": bool(getattr(self.services.reasoning.store, "truncated", False)),
            },
            sources=tuple(sources),
            trace=trace,
        )

    def _route_patch(self, turn: Turn) -> AssistantReply | None:
        """Answer a request for proposed patch text, read-only (Code analyst)."""

        request = patch_request(turn.text)
        if request is None:
            return None
        try:
            analysis = self.services.analyst.ensure()
        except (OSError, ValueError) as error:
            return AssistantReply(
                f"I could not read the repository to build a patch: {error}",
                kind="error",
                meta={"patch_applied": False},
            )
        answer = patch_answer(analysis, request)
        return AssistantReply(
            answer.text,
            kind="knowledge",
            meta={"patch_module": answer.module, "patch_applied": False},
        )

    def _route_compositional(self, turn: Turn) -> AssistantReply | None:
        """Answer a compound turn clause by clause, or pass it on untouched.

        Splitting rules live in :mod:`core.compositional`. This handler adds
        the answerability rule: every clause must be independently
        answerable as math, a fact lookup or a curated knowledge topic, and
        at least one clause must be math (pure knowledge pairs belong to the
        semantic pipeline). Clauses execute through the engines directly --
        never through ``Brain.respond`` -- so decomposition cannot recurse,
        and a clause that fails its trial answer declines the whole split
        back to the existing single-intent routes.
        """

        if turn.context.pending_choices:
            return None
        if turn.intent in {
            Intent.COMMAND,
            Intent.MEMORY_SAVE,
            Intent.MEMORY_RECALL,
            Intent.MEMORY_FORGET,
            Intent.MEMORY_CLEAR,
        }:
            return None
        clauses = split_clauses(turn.text)
        if clauses is None:
            return None
        # Whole-turn operations whose operand list itself uses `and`
        # (a comparison, a statistics list) are single requests, not clause
        # joins: leave them to their route.
        try:
            whole_operation = parse_request(turn.text).operation
        except MathNotationError:
            whole_operation = None
        if whole_operation in _COMPOSITIONAL_EXCLUDED_OPS:
            return None
        planned: list[tuple[str, str]] = []
        failed_clause: str | None = None
        for clause in clauses:
            kind = self._compositional_clause_kind(clause)
            if kind is None:
                failed_clause = failed_clause or clause
            else:
                planned.append((clause, kind))
        if failed_clause is not None:
            # A math turn with at least one answerable math clause and one
            # clause that cannot stand alone gets an honest refusal naming
            # the failing clause, instead of falling through to a route
            # that would mangle the operators. Systems (operation
            # `solve_system`) and operand-list operations never reach here:
            # the former falls through to the math route, the latter are
            # excluded above.
            if (
                turn.intent is Intent.MATH
                and whole_operation in {"solve", "evaluate"}
                and any(kind == "math" for _, kind in planned)
            ):
                try:
                    self.services.math.calculate(failed_clause)
                    reason = "it needs more information than it carries"
                except MathError as error:
                    reason = str(error)
                return AssistantReply(
                    f"**Mathematics**\n\nI can split that into separate "
                    f"parts, but **{failed_clause}** can't be answered on "
                    f"its own: {reason} Ask for each part separately, or "
                    "give the missing information.",
                    kind="error",
                    meta={
                        "compositional": True,
                        "compositional_failed_clause": failed_clause,
                    },
                    sources=tuple(
                        SourceRef("math", clause, kind)
                        for clause, kind in planned
                        if kind == "math"
                    ),
                )
            return None
        if not any(kind == "math" for _, kind in planned):
            return None

        replies: list[AssistantReply] = []
        sources: list[SourceRef] = []
        for clause, kind in planned:
            try:
                reply = self._compositional_clause_reply(clause, kind, turn)
            except Exception:  # noqa: BLE001 - a failed trial already passed; decline, never crash
                return None
            if reply is None:
                return None
            replies.append(reply)
            sources.extend(reply.sources)
        kinds = [kind for _, kind in planned]
        text = "\n\n".join(
            f"**Part {index} — {clause}**\n\n{reply.text}"
            for index, ((clause, _), reply) in enumerate(
                zip(planned, replies, strict=True), start=1
            )
        )
        return AssistantReply(
            text,
            kind="math" if all(kind == "math" for kind in kinds) else "knowledge",
            meta={
                "compositional": True,
                "clauses": list(clauses),
                "clause_kinds": kinds,
            },
            sources=tuple(dict.fromkeys(sources)),
        )

    def _compositional_clause_kind(self, clause: str) -> str | None:
        """Trial-classify one clause without mutating conversation state."""

        services = self.services
        if self._clause_intents.classify(clause).intent is Intent.MATH:
            try:
                services.math.calculate(clause)
            except MathError:
                return None
            return "math"
        if services.facts.answer(clause) is not None:
            return "fact"
        subject = _compositional_subject(clause)
        if subject:
            if services.facts.card_entity(subject) is not None:
                return "fact"
            resolution = services.knowledge.resolve(subject)
            if (
                resolution.entry is not None
                and not resolution.ambiguous
                and resolution.confidence >= 0.8
            ):
                return "knowledge"
        return None

    def _compositional_clause_reply(
        self, clause: str, kind: str, turn: Turn
    ) -> AssistantReply | None:
        """Execute one already-trialled clause through its existing engine."""

        services = self.services
        if kind == "math":
            return self._math_reply(clause, turn.sentiment, turn.context)
        if kind == "fact":
            fact_text = services.facts.answer(clause)
            topic = services.facts.topic(clause)
            if fact_text is None:
                subject = _compositional_subject(clause) or clause
                entity = services.facts.card_entity(subject)
                if entity is None:
                    return None
                fact_text = services.facts.describe(entity)
                topic = entity.name
            sources = (SourceRef("fact", topic),) if topic else ()
            if topic:
                turn.context.last_topic = topic
                turn.context.last_topic_source = "fact"
            return AssistantReply(
                fact_text,
                kind="knowledge",
                meta={"fact_query": clause},
                sources=sources,
            )
        subject = _compositional_subject(clause)
        if not subject:
            return None
        resolution = services.knowledge.resolve(subject)
        if resolution.entry is None or resolution.ambiguous:
            return None
        return self._knowledge_answer(resolution.entry, turn.context)

    def _route_semantic(self, turn: Turn) -> AssistantReply | None:
        semantic = self.services.semantics.respond(turn.text, turn.match, turn.context)
        if semantic is None:
            return None
        return AssistantReply(
            semantic.text,
            kind=semantic.kind,
            meta=semantic.meta,
            sources=semantic.sources,
        )

    def _route_fallback(self, turn: Turn) -> AssistantReply:
        text = turn.text
        sentiment = turn.sentiment
        suggestions = self.services.knowledge.suggestions(text, limit=3)
        bare_topic = self._bare_topic_reply(text, turn.context)
        if bare_topic is not None:
            return bare_topic
        card_entity = self.services.facts.card_entity(text)
        if card_entity is not None:
            return AssistantReply(
                self.services.facts.describe(card_entity),
                kind="knowledge",
                meta={"fact_card": True},
                sources=(SourceRef("fact", card_entity.name),),
            )
        # Nothing answered: keep the miss and the closest topics it offered, so
        # the library's gaps can be curated instead of forgotten.
        return self._refusal_reply(text, suggestions, turn.match.intent, sentiment)

    def _bare_topic_reply(
        self,
        text: str,
        context: ConversationContext,
    ) -> AssistantReply | None:
        """Answer a bare topic word such as `gravity` or `photosynthesis`."""

        # A bare topic is a short noun phrase, not a sentence: up to four words,
        # no question mark, no verb-led question. This is the path a topic name
        # such as "acids and bases" takes when no clarification is pending.
        if not re.fullmatch(
            r"[^\W\d_][\w'’-]*(?: [\w'’-]+){0,3}[.!?]?", text.strip(), re.UNICODE
        ):
            return None
        resolution = self.services.knowledge.resolve(text)
        if (
            resolution.entry is None
            or resolution.ambiguous
            or resolution.confidence < 0.8
        ):
            return None
        # A bare name the fact table owns is answered from the fact table: the
        # knowledge entry beside it only mentions the name.
        if not self.services.knowledge.is_exact(text):
            card_entity = self.services.facts.card_entity(text)
            if card_entity is not None:
                return AssistantReply(
                    self.services.facts.describe(card_entity),
                    kind="knowledge",
                    meta={"fact_card": True},
                    sources=(SourceRef("fact", card_entity.name),),
                )
        return self._knowledge_answer(resolution.entry, context)

    # -- intent routes -----------------------------------------------------
    def _route_command(self, turn: Turn) -> AssistantReply:
        return self._handle_command(turn.text)

    def _route_social(self, turn: Turn) -> AssistantReply:
        intent = turn.intent
        sentiment = turn.sentiment
        conversation = self.services.conversation
        if intent is Intent.GREETING:
            return AssistantReply(
                conversation.greeting(sentiment, self.services.saved_name()),
                kind="conversation",
            )
        if intent is Intent.FAREWELL:
            return AssistantReply(conversation.farewell(sentiment), kind="conversation")
        if intent is Intent.THANKS:
            return AssistantReply(conversation.thanks("positive"), kind="conversation")
        if intent is Intent.APOLOGY:
            return AssistantReply(conversation.apology(sentiment), kind="conversation")
        if intent is Intent.HOW_ARE_YOU:
            return AssistantReply(conversation.how_are_you(sentiment), kind="conversation")
        if intent is Intent.IDENTITY:
            return AssistantReply(conversation.identity(), kind="conversation")
        if intent is Intent.CAPABILITIES:
            return AssistantReply(conversation.capabilities(), kind="conversation")
        return AssistantReply(self.services.commands.help_text(), kind="command")

    def _route_joke(self, turn: Turn) -> AssistantReply:
        return self._joke_reply(turn.context, turn.sentiment)

    def _route_riddle_start(self, turn: Turn) -> AssistantReply:
        riddle = self.services.conversation.riddle()
        self.set_riddle(turn.context, riddle)
        return AssistantReply(
            "**A riddle**\n\n"
            f"{riddle.question}\n\n"
            "Reply with your answer — or ask for a hint if you'd rather negotiate.",
            kind="riddle",
            meta={"riddle_id": riddle.id},
        )

    def _route_math(self, turn: Turn) -> AssistantReply:
        return self._math_reply(turn.text, turn.sentiment, turn.context)

    def _route_plot(self, turn: Turn) -> AssistantReply:
        return self._plot_reply(turn.text, turn.context)

    def _route_memory(self, turn: Turn) -> AssistantReply:
        services = self.services
        sentiment = turn.sentiment
        intent = turn.intent
        if intent is Intent.MEMORY_SAVE:
            return self._memory_save(turn.match, turn.context, sentiment)
        if intent is Intent.MEMORY_RECALL:
            facts = services.memory.recall(turn.match.entity("query") or None)
            return AssistantReply(
                services.responses.memory_list(
                    facts, query=turn.match.entity("query"), sentiment=sentiment
                ),
                kind="memory",
            )
        if intent is Intent.MEMORY_FORGET:
            return self._memory_forget(turn.match, turn.context, sentiment)
        count = services.memory.clear()
        return AssistantReply(
            services.responses.memory_cleared(count, sentiment=sentiment), kind="memory"
        )

    def _route_documents(self, turn: Turn) -> AssistantReply:
        intent = turn.intent
        if intent is Intent.DOCUMENT_SUMMARY:
            return self._document_summary(turn.context, turn.sentiment)
        if intent is Intent.DOCUMENT_SEARCH:
            return self._document_search(turn.match, turn.context, turn.sentiment)
        return self._document_question(turn.match, turn.context, turn.sentiment)

    def _route_knowledge(self, turn: Turn) -> AssistantReply:
        return self._knowledge_reply(
            turn.match, turn.context, turn.sentiment, text=turn.text
        )

    def _route_clock(self, turn: Turn) -> AssistantReply:
        if turn.intent is Intent.TIME:
            return self._time_reply()
        return self._date_reply()

    def _route_diagnostics(self, turn: Turn) -> AssistantReply:
        snapshot = self.services.diagnostics.snapshot(self.services.database.stats())
        return AssistantReply(
            self.services.responses.diagnostics_text(snapshot),
            kind="diagnostics",
            payload=snapshot,
        )

    def _route_follow_up(self, turn: Turn) -> AssistantReply:
        return self._follow_up(turn.context, turn.sentiment)

    def _route_social_reply(self, turn: Turn) -> AssistantReply:
        conversation = self.services.conversation
        sentiment = turn.sentiment
        intent = turn.intent
        if intent is Intent.OPINION:
            return AssistantReply(
                conversation.opinion(turn.match.entity("subject"), sentiment),
                kind="conversation",
            )
        if intent is Intent.COMPLIMENT:
            return AssistantReply(conversation.compliment(sentiment), kind="conversation")
        if intent is Intent.INSULT:
            return AssistantReply(conversation.insult(), kind="conversation")
        return AssistantReply(
            conversation.smalltalk(turn.text, sentiment), kind="conversation"
        )

    # -- maths -------------------------------------------------------------
    def _math_reply(
        self,
        text: str,
        sentiment: str,
        context: ConversationContext,
    ) -> AssistantReply:
        result = self.services.math.calculate(text)
        context.last_math_expression = result.expression or text
        context.last_math_kind = result.kind
        return AssistantReply(
            self.services.responses.math_text(result, sentiment=sentiment),
            kind="math",
            meta={"math_kind": result.kind, "expression": result.expression},
            sources=(
                SourceRef("math", result.expression or text, result.kind),
            ),
        )

    def _plot_reply(self, text: str, context: ConversationContext) -> AssistantReply:
        result = self.services.math.plot(
            text, output_dir=self.services.plot_dir, theme=self.services.theme
        )
        context.last_plot_expression = result.expression
        context.last_math_expression = result.expression
        context.last_math_kind = "plot"
        return AssistantReply(
            self.services.responses.plot_text(result),
            kind="plot",
            image_path=result.plot_path,
            meta={"expression": result.expression},
            sources=(
                SourceRef("math", result.expression or text, result.kind),
            ),
        )

    # -- memory ------------------------------------------------------------
    def _memory_save(
        self,
        match: IntentMatch,
        context: ConversationContext,
        sentiment: str,
    ) -> AssistantReply:
        fact_text = match.entity("fact") or match.subject
        category = match.entity("category") or "general"
        saved = self.services.memory.save(fact_text, category=category)
        self.services.note_name(context, saved.fact.fact)
        return AssistantReply(
            self.services.responses.memory_saved(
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
        memory = self.services.memory
        query = match.entity("query").strip()
        if not query or memory.is_ambiguous(query):
            facts = memory.all(limit=30)
            reason = (
                "That target is too generic to match safely."
                if query
                else "Tell me which fact to remove."
            )
            return AssistantReply(
                self.services.responses.memory_list(facts, sentiment=sentiment)
                + f"\n\n{reason} Use `forget 3` or `forget cheese`.",
                kind="memory",
            )
        removed = memory.forget(query)
        if removed and context.user_name:
            if any("name" in fact.fact.lower() for fact in removed):
                context.user_name = None
        return AssistantReply(
            self.services.responses.memory_forgotten(removed, sentiment=sentiment),
            kind="memory",
        )

    # -- documents ---------------------------------------------------------
    def _active_document(self, context: ConversationContext) -> DocumentRecord | None:
        return self.services.active_document(self.services.database, context)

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
        summary = self.services.documents.summarize(record.text, sentences=5)
        keywords = self.services.documents.keywords(record.text, limit=8)
        return AssistantReply(
            self.services.responses.document_summary(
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
        matches = self.services.documents.search(record.text, query)
        return AssistantReply(
            self.services.responses.document_search(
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

        services = self.services
        query = (match.entity("query") or match.subject).strip(" .?!")
        if not query:
            return AssistantReply(
                "**What should I look for?** Try `what do my documents say about budgets`.",
                kind="document",
            )

        records = services.database.list_documents(limit=MAX_CORPUS_DOCUMENTS)
        if not services.document_citations:
            return AssistantReply(
                services.responses.document_qa_disabled(documents=len(records)),
                kind="document",
            )
        if not records:
            return AssistantReply(
                "**No documents are loaded.**\n\nImport a TXT or PDF file on the "
                "**Documents** page, then ask again.",
                kind="document",
            )

        corpus = services.documents.corpus(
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
                services.responses.document_answer_missing(
                    query, documents=len(records)
                ),
                kind="document",
            )
        text = services.responses.document_answer(
            query, passages, documents=len(records), sentiment=sentiment
        )
        total_documents = services.database.document_count()
        if total_documents > len(records):
            # Never imply a full-corpus search when the ceiling cut it short.
            text += (
                f"\n\nI searched the {len(records)} most recent of my "
                f"{total_documents} documents. Remove old ones on the "
                "**Documents** page to widen the search."
            )
        return AssistantReply(
            text,
            kind="document",
            meta={
                "query": query,
                "citations": [passage.citation for passage in passages],
                "documents_searched": len(records),
                "documents_total": total_documents,
            },
            # One source per cited passage; the locator mirrors the citation
            # rule (PDFs cite their page, text files their line) and the score
            # is the ranking score that passage was cited with.
            sources=tuple(
                SourceRef(
                    "document",
                    passage.document_name,
                    locator=(
                        f"page {passage.page}"
                        if passage.document_kind == "pdf"
                        else f"line {passage.line}"
                    ),
                    score=passage.score,
                )
                for passage in passages
            ),
        )

    # -- knowledge ---------------------------------------------------------
    def _knowledge_answer(
        self,
        entry: KnowledgeEntry,
        context: ConversationContext,
    ) -> AssistantReply:
        knowledge = self.services.knowledge
        context.last_topic = entry.title
        context.last_topic_source = "knowledge"
        context.seen_topics.add(entry.key)
        context.pending_choices.clear()
        context.pending_question = None
        # Curated relationships first: an authored edge says the two topics are
        # actually connected, where sharing a tag only says they are both science.
        by_key = {item.key: item for item in knowledge.entries}
        related = [
            by_key[link.key]
            for link in self.services.graph.links(entry.key)
            if link.relation in {"related", "broader", "narrower"} and link.key in by_key
        ][:2]
        if not related:
            related = [
                item
                for item in knowledge.entries
                if item.key != entry.key and set(item.tags) & set(entry.tags)
            ][:2]
        return AssistantReply(
            self.services.responses.knowledge_related(entry, related),
            kind="knowledge",
            meta={"topic": entry.key},
            sources=(SourceRef("knowledge", entry.title, entry.key),),
        )

    def _pending_choice(
        self,
        text: str,
        context: ConversationContext,
    ) -> KnowledgeEntry | None:
        entries = self.services.knowledge.entries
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
                    (entry for entry in entries if entry.key == keys[index]),
                    None,
                )
        for label, key in context.pending_choices.items():
            label_clean = re.sub(r"[^a-z0-9 ]+", " ", label.lower())
            label_clean = re.sub(r"\s+", " ", label_clean).strip()
            if clean == label_clean or (
                len(clean) >= 3 and (clean in label_clean or label_clean in clean)
            ):
                return next(
                    (entry for entry in entries if entry.key == key),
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
        *,
        text: str | None = None,
    ) -> AssistantReply:
        services = self.services
        subject = match.entity("subject") or match.subject
        resolution = services.knowledge.resolve(subject)
        # A name that belongs to the fact table is answered from the fact table.
        # The knowledge entry next to it only *mentions* the name ("Germany" used
        # to be answered with The Berlin Wall because its body says Germany); an
        # exact topic name such as "Mars" is still the topic's own answer.
        if resolution.entry is not None and not services.knowledge.is_exact(subject):
            card_entity = services.facts.card_entity(subject or match.subject)
            if card_entity is not None:
                return AssistantReply(
                    services.facts.describe(card_entity),
                    kind="knowledge",
                    meta={"fact_card": True},
                    sources=(SourceRef("fact", card_entity.name),),
                )
        if resolution.entry is not None:
            if resolution.ambiguous:
                return self._clarify_knowledge(subject, resolution, context)
            return self._knowledge_answer(resolution.entry, context)

        card_entity = services.facts.card_entity(subject or match.subject)
        if card_entity is not None:
            return AssistantReply(
                services.facts.describe(card_entity),
                kind="knowledge",
                meta={"fact_card": True},
                sources=(SourceRef("fact", card_entity.name),),
            )

        facts = services.memory.recall(subject) if subject else []
        if facts:
            return AssistantReply(
                services.responses.memory_list(
                    facts, query=subject, sentiment=sentiment
                ),
                kind="memory",
            )

        # Uncovered ordinary questions are refused here, not by the last-resort
        # route, so this path has to queue the miss too.
        return self._refusal_reply(
            # The queue keeps what the user typed, not the subject the intent
            # extractor left behind.
            text or subject or match.subject,
            services.knowledge.suggestions(subject or match.subject, limit=3),
            Intent.KNOWLEDGE,
            sentiment,
            # The reply names the subject the suggestions were computed for,
            # as the fallback always has; only the queue needs the raw text.
            display=subject or match.subject,
        )

    def _refusal_reply(
        self,
        text: str,
        suggestions: Sequence[str],
        intent: Intent,
        sentiment: str,
        *,
        display: str | None = None,
    ) -> AssistantReply:
        """The one place an uncovered question is refused and queued.

        Both the last-resort route and the knowledge route answer with this
        wording; recording in only one of them left the Gaps page empty for the
        questions users actually type. ``text`` is what the queue keeps;
        ``display`` is what the reply echoes when the two differ.
        """

        self.services.gaps.record(
            text, intent=intent.value, suggestions=suggestions
        )
        return AssistantReply(
            self.services.responses.fallback(
                display or text, suggestions=suggestions, sentiment=sentiment
            ),
            kind="fallback",
        )

    # -- runtime -----------------------------------------------------------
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
        services = self.services
        if context.riddle_id:
            riddle = services.conversation.get_riddle(context.riddle_id)
            if riddle is not None:
                return AssistantReply(
                    services.responses.riddle_hint(
                        riddle.hint, attempts=context.riddle_attempts
                    ),
                    kind="riddle",
                )

        if context.last_assistant_intent == Intent.JOKE.value:
            return self._joke_reply(context, sentiment)

        if context.last_topic and context.last_topic_source == "fact":
            entity = services.facts.card_entity(context.last_topic)
            if entity is not None:
                return AssistantReply(
                    services.facts.describe(entity),
                    kind="knowledge",
                    sources=(SourceRef("fact", entity.name),),
                )

        if context.last_topic:
            entry = services.knowledge.lookup(context.last_topic)
            if entry is not None:
                related = [
                    item
                    for item in services.knowledge.entries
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

        if context.last_topic:
            entity = services.facts.card_entity(context.last_topic)
            if entity is not None:
                return AssistantReply(
                    services.facts.describe(entity),
                    kind="knowledge",
                    sources=(SourceRef("fact", entity.name),),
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

        return AssistantReply(
            services.conversation.follow_up_fallback(), kind="text"
        )

    # -- jokes and riddles -------------------------------------------------
    def _joke_reply(
        self,
        context: ConversationContext,
        sentiment: str,
    ) -> AssistantReply:
        services = self.services
        joke = services.conversation.joke(context.joke_ids)
        context.joke_ids.add(joke.id)
        context.last_joke_id = joke.id
        quip = services.personality.maybe_quip("joke", sentiment=sentiment, chance=0.3)
        body = services.conversation.format_joke(joke)
        return AssistantReply(
            f"{body}\n\n{quip}" if quip else body,
            kind="conversation",
            meta={"joke_id": joke.id},
        )

    @staticmethod
    def set_riddle(context: ConversationContext, riddle: Riddle) -> None:
        context.riddle_id = riddle.id
        context.riddle_question = riddle.question
        context.riddle_answer = riddle.solution
        context.riddle_attempts = 0

    @staticmethod
    def clear_riddle(context: ConversationContext) -> None:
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
        services = self.services
        if not context.riddle_id:
            return None
        riddle = services.conversation.get_riddle(context.riddle_id)
        if riddle is None:
            self.clear_riddle(context)
            return None

        lowered = text.lower().strip()
        words = lowered.split()

        if re.search(r"\b(?:hint|clue|stuck)\b", lowered):
            context.riddle_attempts += 1
            return AssistantReply(
                services.responses.riddle_hint(
                    riddle.hint, attempts=context.riddle_attempts
                ),
                kind="riddle",
            )

        giving_up = re.search(
            r"\b(?:give up|what(?:'s| is) the answer|tell me the answer|"
            r"reveal the answer|solution)\b",
            lowered,
        )
        # "I won't give up" is the opposite of a surrender, so don't reveal yet.
        refuses = re.search(
            r"\b(?:won'?t|will not|don'?t|do not|never|not going to|refuse to)\s+"
            r"(?:give up|quit)",
            lowered,
        )
        if giving_up and not refuses:
            self.clear_riddle(context)
            return AssistantReply(
                f"{services.conversation.riddle_reveal(riddle)}.\n\n"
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
        # An accepted answer wins outright, even when the same words are also a
        # topic title: "a table" answers the riddle and is also a library topic,
        # and the riddle keeps precedence.
        if (
            len(words) <= 10
            and not looks_like_question
            and services.conversation.check_riddle_answer(text, riddle)
        ):
            self.clear_riddle(context)
            return AssistantReply(
                services.responses.riddle_correct(riddle.solution), kind="riddle"
            )

        # A well-known topic word ("photosynthesis", "gravity") is a question,
        # not a riddle guess, even though it looks like a bare phrase.
        resolution = services.knowledge.resolve(text) if len(words) <= 3 else None
        is_topic = bool(
            resolution is not None
            and resolution.entry is not None
            and not resolution.ambiguous
            and resolution.confidence >= 0.8
        )
        is_guess = len(words) <= 10 and not looks_like_question and not is_topic

        eligible = match.intent is Intent.UNKNOWN and is_guess
        if not eligible:
            return None

        context.riddle_attempts += 1
        if context.riddle_attempts >= 3:
            self.clear_riddle(context)
            return AssistantReply(
                "Still not it. I'll put us both out of our misery:\n\n"
                f"{services.conversation.riddle_reveal(riddle)}.",
                kind="riddle",
            )
        return AssistantReply(
            services.responses.riddle_wrong(
                riddle.hint, attempts=context.riddle_attempts
            ),
            kind="riddle",
        )

    # -- commands ----------------------------------------------------------
    def _register_commands(self) -> None:
        def register(
            name: str,
            usage: str,
            description: str,
            handler: Callable[[str], CommandResult],
            *,
            aliases: tuple[str, ...] = (),
            category: str = "general",
            hidden: bool = False,
        ) -> None:
            self.services.commands.register(
                CommandSpec(
                    name=name,
                    usage=usage,
                    description=description,
                    aliases=aliases,
                    category=category,
                    hidden=hidden,
                ),
                handler,
            )

        register(
            "help", "/help", "List every command.", self._cmd_help, category="core"
        )
        register(
            "feedback",
            "/feedback <correct|incorrect|partially correct> [note]",
            "Record a verdict about the last answer, for review. It never changes an answer.",
            self._cmd_feedback,
            category="core",
            hidden=True,
        )
        register(
            "about",
            "/about",
            "What R-AGI is, and what it is not.",
            self._cmd_about,
            category="core",
        )
        register(
            "time", "/time", "Current local time.", self._cmd_time, category="core"
        )
        register(
            "date", "/date", "Today's date.", self._cmd_date, category="core"
        )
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
        result = self.services.commands.handle(text)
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
        return CommandResult(output=self.services.commands.help_text())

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
                output=(
                    "Usage: `/math 2 + 2`, `/math solve 2x + 3 = 7` or "
                    "`/math derivative of x^3`."
                ),
                error=True,
            )
        try:
            result = self.services.math.calculate(arguments)
        except MathError as exc:
            return CommandResult(output=f"**Mathematics**\n\n{exc}", error=True)
        return CommandResult(
            output=self.services.responses.math_text(result, sentiment="neutral"),
            meta={"math_kind": result.kind},
        )

    def _cmd_history(self, arguments: str) -> CommandResult:
        conversation_id = self.host.current_conversation()
        if not conversation_id:
            return CommandResult(output="No active conversation.", error=True)
        limit = 10
        if arguments.strip():
            try:
                limit = max(1, min(50, int(arguments.strip())))
            except ValueError:
                return CommandResult(output="Usage: `/history 20`", error=True)
        messages = self.services.database.messages_for(conversation_id)
        if not messages:
            return CommandResult(
                output="This conversation is empty. A blank page, technically."
            )
        recent = messages[-limit:]
        lines = [f"**Last {len(recent)} message{'s' if len(recent) != 1 else ''}**", ""]
        for message in recent:
            speaker = "You" if message.role == "user" else "R-AGI"
            preview = re.sub(r"\s+", " ", message.content).strip()
            if len(preview) > 150:
                preview = preview[:149].rstrip() + "…"
            lines.append(
                f"- `{format_clock(message.created_at)}` **{speaker}** — {preview}"
            )
        return CommandResult(output="\n".join(lines))

    def _cmd_clear(self, arguments: str) -> CommandResult:
        conversation_id = self.host.current_conversation()
        if not conversation_id:
            return CommandResult(output="No active conversation.", error=True)
        count = self.services.database.clear_messages(conversation_id)
        context = self.host.contexts.peek(conversation_id)
        if context is not None:
            context.clear()
        logger.info("Cleared %d messages in %s", count, conversation_id)
        return CommandResult(
            output=(
                f"Cleared **{count}** message{'s' if count != 1 else ''} from this "
                "conversation. Saved memories are untouched."
            ),
            action="clear_chat",
        )

    def _cmd_feedback(self, arguments: str) -> CommandResult:
        """Record a verdict about the previous answer.

        Write-only: the row goes to ``feedback`` for the Knowledge page's review
        list and no answer path ever reads it back, so a correction cannot change
        what the assistant says. That separation is asserted by test.
        """

        raw = arguments.strip()
        if not raw:
            return CommandResult(
                output=(
                    "**Feedback**\n\nUsage: `/feedback correct`, "
                    "`/feedback incorrect`, or `/feedback partially correct`, "
                    "optionally followed by a note.\n\nFeedback is stored for "
                    "review and never changes an answer."
                ),
                error=True,
            )
        verdict, _, note = raw.partition(" ")
        if verdict.lower() == "partially" and note.lower().startswith("correct"):
            verdict = "partially_correct"
            note = note[len("correct") :].strip()
        conversation = self.host.current_conversation() or ""
        context = self.host.contexts.get(conversation)
        try:
            record = self.services.feedback.record(
                conversation,
                verdict,
                question=context.last_question or "",
                target_key=context.last_topic or "",
                note=note,
            )
        except FeedbackError as exc:
            return CommandResult(output=f"**Feedback**\n\n{exc}", error=True)
        subject = f" for **{context.last_topic}**" if context.last_topic else ""
        return CommandResult(
            output=(
                f"Recorded **{record.verdict.replace('_', ' ')}** feedback{subject}. "
                "It is stored for review and does not change any answer."
            ),
            meta={"feedback_id": record.id, "verdict": record.verdict},
        )

    def _cmd_remember(self, arguments: str) -> CommandResult:
        fact = arguments.strip()
        if not fact:
            return CommandResult(
                output="Usage: `/remember I prefer metric units`", error=True
            )
        try:
            saved = self.services.memory.save(fact)
        except MemoryError as exc:
            return CommandResult(output=f"**Memory**\n\n{exc}", error=True)
        return CommandResult(
            output=self.services.responses.memory_saved(
                saved.fact, created=saved.created
            ),
            meta={"memory_id": saved.fact.id},
        )

    def _cmd_recall(self, arguments: str) -> CommandResult:
        query = arguments.strip()
        facts = self.services.memory.recall(query or None)
        return CommandResult(
            output=self.services.responses.memory_list(facts, query=query)
        )

    def _cmd_forget(self, arguments: str) -> CommandResult:
        query = arguments.strip()
        if not query:
            facts = self.services.memory.all(limit=30)
            return CommandResult(
                output=self.services.responses.memory_list(facts)
                + "\n\nUse `/forget 3` or `/forget that fact`."
            )
        removed = self.services.memory.forget(query)
        return CommandResult(output=self.services.responses.memory_forgotten(removed))

    def _cmd_diagnostics(self, arguments: str) -> CommandResult:
        snapshot = self.services.diagnostics.snapshot(self.services.database.stats())
        return CommandResult(
            output=self.services.responses.diagnostics_text(snapshot),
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
