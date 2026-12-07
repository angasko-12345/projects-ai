"""Pipeline: parse -> resolve -> execute -> compose.

The brain calls :meth:`SemanticPipeline.respond` as an extra route. The pipeline
claims a message only when its deterministic reading adds something the older
intent chain does not already handle; otherwise it returns ``None`` and the
existing dispatch runs unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.intent import Intent, IntentMatch
from core.semantics.capabilities import supported_summary
from core.semantics.compose import ResponseComposer
from core.semantics.dialogue import DialogueManager
from core.semantics.execute import SemanticExecutor, SemanticServices
from core.semantics.parser import SemanticParser
from core.semantics.resolve import EntityIndex
from core.semantics.types import (
    Ambiguity,
    Operation,
    OutputFormat,
    QuestionType,
    SemanticFrame,
    SourceRef,
    Status,
)
from engines.facts import FactEngine
from engines.knowledge import KnowledgeEngine

# Intents the established chain handles well. The semantic layer only takes them
# over when the message is genuinely more complex than a single known request.
_GUARDED_INTENTS: frozenset[Intent] = frozenset(
    {
        Intent.COMMAND,
        Intent.GREETING,
        Intent.FAREWELL,
        Intent.THANKS,
        Intent.APOLOGY,
        Intent.HOW_ARE_YOU,
        Intent.IDENTITY,
        Intent.CAPABILITIES,
        Intent.HELP,
        Intent.JOKE,
        Intent.RIDDLE,
        Intent.MATH,
        Intent.PLOT,
        Intent.MEMORY_SAVE,
        Intent.MEMORY_RECALL,
        Intent.MEMORY_FORGET,
        Intent.MEMORY_CLEAR,
        Intent.DOCUMENT_SUMMARY,
        Intent.DOCUMENT_SEARCH,
        Intent.DOCUMENT_QUESTION,
        Intent.TIME,
        Intent.DATE,
        Intent.DIAGNOSTICS,
        Intent.SMALLTALK,
        Intent.OPINION,
        Intent.COMPLIMENT,
        Intent.INSULT,
        Intent.FOLLOW_UP,
    }
)

_SIMPLE_OPERATIONS = {
    Operation.EXPLAIN,
    Operation.DESCRIBE,
    Operation.ATTRIBUTE,
}


@dataclass(slots=True)
class SemanticReply:
    """A composed answer plus the reply metadata the brain needs."""

    text: str
    kind: str = "knowledge"
    meta: dict[str, Any] = field(default_factory=dict)
    sources: tuple[SourceRef, ...] = ()


class SemanticPipeline:
    """Facade that owns parsing, dialogue, execution and composition."""

    def __init__(
        self,
        services: SemanticServices,
        *,
        facts: FactEngine,
        knowledge: KnowledgeEngine,
        documents: tuple[str, ...] = (),
    ) -> None:
        self.services = services
        self.index = EntityIndex(facts, knowledge, documents)
        self.parser = SemanticParser(self.index, facts)
        self.dialogue = DialogueManager(self.index)
        self.executor = SemanticExecutor(services)
        self.composer = ResponseComposer()

    # -- public API --------------------------------------------------------
    def respond(
        self, text: str, match: IntentMatch, context
    ) -> SemanticReply | None:
        frame = self.parser.parse(text)
        if not self._claims(frame, text, match, context):
            return None

        resolved = self.dialogue.resolve(frame, context)
        if resolved.ambiguity is not None:
            return self._clarify(resolved.ambiguity)

        outcomes = self.executor.execute(resolved, context)
        if not outcomes:
            return None
        self.dialogue.observe(resolved, context)
        return SemanticReply(
            text=self.composer.compose(outcomes),
            kind=self._kind(outcomes),
            meta={
                "semantic": True,
                "operations": [
                    outcome.request.operation.value for outcome in outcomes
                ],
                "statuses": [outcome.status.value for outcome in outcomes],
                "requests": len(outcomes),
            },
            # Provenance travels with the reply, not only into the composed
            # text: the brain persists these sources with the message.
            sources=tuple(
                dict.fromkeys(
                    source for outcome in outcomes for source in outcome.sources
                )
            ),
        )

    def observe(self, text: str, reply, context) -> None:
        """Record subjects for turns answered by the older dispatch path."""

        self.dialogue.observe_legacy(text, reply, context)

    def conversation_summary(self, context) -> str:
        return self.dialogue.summarize(context)

    def reset(self, context) -> None:
        self.dialogue.reset(context)

    # -- claiming ----------------------------------------------------------
    def _claims(
        self,
        frame: SemanticFrame,
        text: str,
        match: IntentMatch,
        context,
    ) -> bool:
        if frame.empty or frame.confidence < 0.3:
            return False

        # Saving or clearing memory is owned entirely by the memory handlers.
        if match.intent in {
            Intent.MEMORY_SAVE,
            Intent.MEMORY_CLEAR,
            Intent.MEMORY_FORGET,
            Intent.MEMORY_RECALL,
        }:
            return False

        first = frame.requests[0]
        if first.operation is Operation.UNSUPPORTED:
            opening = text.strip().lower().split()
            return bool(opening) and opening[0] == first.action_word

        if self._is_correction(text, frame):
            return True
        if self.dialogue.is_topic_switch(text) and frame.subjects:
            return True

        forced = self._forced(frame, context)
        if match.intent in _GUARDED_INTENTS:
            # A guarded intent is only taken over by structure the old chain
            # cannot express. An explicit output format does not qualify: the
            # route that owns the intent already produces that shape, and
            # letting the format rule win is what made "summarize the document"
            # bypass the documents handler and its citation setting.
            if not self._forced(frame, context, allow_format=False):
                return False
        if match.intent is Intent.KNOWLEDGE and not forced:
            return False
        if all(
            request.operation in _SIMPLE_OPERATIONS for request in frame.requests
        ) and not forced:
            return False
        return True

    def _forced(
        self, frame: SemanticFrame, context, *, allow_format: bool = True
    ) -> bool:
        """True when the message does something the old chain cannot.

        ``allow_format=False`` withholds the explicit-output-format reason, for
        intents whose own route already decides the shape.
        """

        if frame.multi:
            return True
        state = self.dialogue.state(context)
        for request in frame.requests:
            resolved = [
                mention.resolved for mention in request.subjects if mention.resolved
            ]
            if request.operation in {
                Operation.COMPARE,
                Operation.CONVERT,
                Operation.LIST,
                Operation.RECALL,
                Operation.UNSUPPORTED,
            }:
                return True
            if request.operation is Operation.RANK and len(resolved) >= 2:
                return True
            if len(resolved) >= 2:
                return True
            if allow_format and request.output is not OutputFormat.PROSE:
                return True
            if request.question_type is QuestionType.FRAGMENT:
                return True
            if request.operation is Operation.SUMMARIZE and request.detail == "conversation":
                return True
            reference = any(
                mention.kind in {"pronoun", "demonstrative", "description"}
                for mention in request.subjects
            )
            # A reference only forces a claim when there is something to bind it
            # to: "what time is it" is a clock question, not a fragment, and the
            # guarded-intent rule must be allowed to decline it.
            if reference and (state.subjects or resolved):
                return True
        return False

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def _is_correction(text: str, frame: SemanticFrame) -> bool:
        """A correction cue plus one named subject is a correction request."""

        from core.semantics import lexicon

        lowered = text.lower()
        if not any(cue in lowered for cue in lexicon.CORRECTION_CUES):
            return False
        mentions = [
            mention
            for request in frame.requests
            for mention in request.subjects
            if mention.kind == "entity" and mention.resolved
        ]
        return len(mentions) == 1

    @staticmethod
    def _clarify(ambiguity: Ambiguity) -> SemanticReply:
        composer = ResponseComposer()
        return SemanticReply(
            text=composer.clarify(ambiguity.detail, ambiguity.options),
            kind="clarification",
            meta={"semantic": True, "ambiguity": ambiguity.kind},
        )

    @staticmethod
    def _kind(outcomes) -> str:
        statuses = {outcome.status for outcome in outcomes}
        operations = {outcome.request.operation for outcome in outcomes}
        if statuses == {Status.OK}:
            if operations == {Operation.CALCULATE}:
                return "math"
            if operations == {Operation.CONVERT}:
                return "math"
            if operations == {Operation.SUMMARIZE} and all(
                outcome.request.detail == "conversation" for outcome in outcomes
            ):
                return "text"
            if operations & {Operation.SEARCH_DOCUMENTS, Operation.SUMMARIZE}:
                return "document"
            if operations == {Operation.RECALL}:
                return "memory"
            if operations == {Operation.DIAGNOSTICS}:
                return "diagnostics"
            return "knowledge"
        if Status.OK in statuses:
            return "knowledge"
        if operations == {Operation.UNSUPPORTED}:
            return "fallback"
        return "fallback"


def supported_capabilities() -> str:
    """Convenience for `what can you do` expansions."""

    return supported_summary()


__all__ = ["SemanticPipeline", "SemanticReply", "supported_capabilities"]
