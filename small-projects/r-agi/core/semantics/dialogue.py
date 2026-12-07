"""Dialogue state, reference resolution and conversation summaries.

The manager keeps per-conversation state on the context object (not in a global),
so two chats never share subjects. Resolution is explicit: every pronoun,
demonstrative and ellipsis is bound to a named subject or reported as ambiguous.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from core.semantics import lexicon
from core.semantics.resolve import EntityIndex
from core.semantics.types import (
    Ambiguity,
    Mention,
    Operation,
    Request,
    Requirement,
    ResolvedFrame,
    ResolvedRequest,
    SemanticFrame,
)

MAX_SUBJECTS = 4

_TOPIC_SWITCH_CUES: tuple[str, ...] = (
    "let's talk about",
    "lets talk about",
    "let's discuss",
    "lets discuss",
    "switch to",
    "switch topics to",
    "change topic to",
    "move on to",
    "new topic:",
)


@dataclass
class DialogueState:
    """Mutable per-conversation semantic state."""

    subjects: list[str] = field(default_factory=list)
    subject_kinds: dict[str, str] = field(default_factory=dict)
    last_operation: Operation | None = None
    last_requirements: tuple[Requirement, ...] = ()
    last_request: Request | None = None
    corrections: list[tuple[str, str]] = field(default_factory=list)
    goals: list[str] = field(default_factory=list)
    last_turn: str = ""

    def reset(self) -> None:
        self.subjects.clear()
        self.subject_kinds.clear()
        self.last_operation = None
        self.last_requirements = ()
        self.last_request = None
        self.corrections.clear()
        self.goals.clear()
        self.last_turn = ""


class DialogueManager:
    """Binds references and tracks what the conversation is about."""

    def __init__(self, index: EntityIndex) -> None:
        self.index = index

    # -- state -------------------------------------------------------------
    def state(self, context) -> DialogueState:
        existing = getattr(context, "dialogue", None)
        if isinstance(existing, DialogueState):
            return existing
        state = DialogueState()
        context.dialogue = state
        return state

    # -- resolution --------------------------------------------------------
    def resolve(self, frame: SemanticFrame, context) -> ResolvedFrame:
        state = self.state(context)
        if self.is_topic_switch(frame.text):
            # An explicit switch retires every previous subject.
            state.subjects.clear()
        correction = self._correction(frame)
        requests: list[ResolvedRequest] = []
        previous: tuple[Mention, ...] = ()

        for index, request in enumerate(frame.requests):
            subjects = list(request.subjects)
            operation = request.operation
            requirements = request.requirements
            inherited: Operation | None = None

            if correction is not None:
                state.corrections.append(
                    (state.subjects[-1] if state.subjects else "", correction)
                )
                # The corrected subject replaces whatever was active before.
                state.subjects.clear()
                subjects = [
                    Mention(text=correction, kind="entity", resolved=correction)
                ]

            if operation is Operation.FRAGMENT:
                inherited = state.last_operation or Operation.DESCRIBE
                operation = inherited
                explicit = [
                    mention
                    for mention in subjects
                    if mention.kind == "entity" and mention.resolved
                ]
                if explicit and not requirements:
                    if state.last_requirements:
                        # "and France?" keeps the attribute of the last answer.
                        requirements = state.last_requirements
                        subjects = explicit
                    elif inherited is Operation.COMPARE and state.subjects:
                        # "what about France?" after a comparison widens it.
                        operation = Operation.COMPARE
                        subjects = [
                            Mention(text=name, kind="entity", resolved=name)
                            for name in state.subjects[-2:]
                        ] + explicit
                    else:
                        operation = Operation.DESCRIBE
                        subjects = explicit
                else:
                    if not requirements:
                        requirements = state.last_requirements
                    if not subjects:
                        subjects = [
                            Mention(text=name, kind="entity", resolved=name)
                            for name in state.subjects[-2:]
                        ]
                if requirements and operation is Operation.DESCRIBE:
                    operation = Operation.ATTRIBUTE

            if operation in {
                Operation.CONVERT,
                Operation.CALCULATE,
                Operation.UNSUPPORTED,
            }:
                # These read from the previous result or from nothing at all; a
                # pronoun here does not refer to a named entity.
                bound, ambiguity = tuple(subjects), None
            else:
                bound, ambiguity = self._bind(subjects, state)
            if ambiguity is not None:
                return ResolvedFrame(
                    frame=frame,
                    ambiguity=replace(ambiguity, request_index=index),
                )

            if not bound and operation in {
                Operation.COMPARE,
                Operation.RANK,
                Operation.ATTRIBUTE,
                Operation.DESCRIBE,
            }:
                if previous:
                    bound = previous
                elif state.subjects:
                    bound = tuple(
                        Mention(text=name, kind="entity", resolved=name)
                        for name in state.subjects[-2:]
                    )

            resolved_request = replace(
                request,
                operation=operation,
                requirements=requirements,
                subjects=bound,
            )
            requests.append(
                ResolvedRequest(
                    request=resolved_request,
                    subjects=bound,
                    inherited_operation=inherited,
                    inherited_requirements=state.last_requirements if inherited else (),
                )
            )
            if bound:
                previous = bound

        return ResolvedFrame(frame=frame, requests=tuple(requests))

    def _bind(
        self, subjects: list[Mention], state: DialogueState
    ) -> tuple[tuple[Mention, ...], Ambiguity | None]:
        bound: list[Mention] = []
        for mention in subjects:
            if mention.kind == "entity" and mention.resolved:
                bound.append(mention)
                continue
            if mention.kind == "description":
                if mention.resolved:
                    bound.append(replace(mention, kind="entity"))
                    continue
                options = mention.candidates
                if len(options) == 1:
                    bound.append(
                        replace(mention, kind="entity", resolved=options[0], candidates=())
                    )
                    continue
                detail = (
                    f"I can narrow **{mention.text}** down, but {len(options)} of them "
                    "fit. Which one do you mean?"
                )
                return (), Ambiguity(0, "description", detail, tuple(options[:4]))
            if mention.kind in {"pronoun", "demonstrative"}:
                lowered = mention.text.lower()
                plural = lowered in lexicon.PLURAL_PRONOUNS or (
                    mention.kind == "demonstrative" and lowered in {"these", "those"}
                )
                recent = state.subjects[-2:]
                pool = recent if plural else state.subjects[-1:]
                if not pool:
                    return (), Ambiguity(
                        0,
                        "reference",
                        "I've lost track of what that refers to. Name it and I'll pick "
                        "the thread back up.",
                        (),
                    )
                if len(recent) > 1 and not plural:
                    return (), Ambiguity(
                        0,
                        "reference",
                        f"**{mention.text}** could mean either of the two things we were "
                        "just discussing.",
                        tuple(recent),
                    )
                for name in pool:
                    bound.append(
                        Mention(text=mention.text, kind="entity", resolved=name)
                    )
                continue
            bound.append(mention)
        return tuple(bound), None

    def _correction(self, frame: SemanticFrame) -> str | None:
        """Detect 'no, I meant Italy' and return the corrected subject."""

        lowered = frame.text.lower()
        if not any(cue in lowered for cue in lexicon.CORRECTION_CUES):
            return None
        mentions = [
            mention
            for request in frame.requests
            for mention in request.subjects
            if mention.kind == "entity" and mention.resolved
        ]
        if len(mentions) != 1:
            return None
        return mentions[0].resolved

    @staticmethod
    def is_topic_switch(text: str) -> bool:
        lowered = (text or "").lower()
        return any(cue in lowered for cue in _TOPIC_SWITCH_CUES)

    # -- observation -------------------------------------------------------
    def observe(self, resolved: ResolvedFrame, context) -> None:
        state = self.state(context)
        names: list[str] = []
        for request in resolved.requests:
            for mention in request.subjects:
                if mention.resolved and mention.resolved not in names:
                    names.append(mention.resolved)
        self._push(state, names)

        meaningful = next(
            (
                item.request
                for item in resolved.requests
                if item.request.operation not in {Operation.FRAGMENT, Operation.UNKNOWN}
                and (
                    any(mention.resolved for mention in item.request.subjects)
                    or item.request.operation
                    in {
                        Operation.CONVERT,
                        Operation.SEARCH_DOCUMENTS,
                        Operation.RECALL,
                        Operation.DIAGNOSTICS,
                    }
                )
            ),
            None,
        )
        if meaningful is not None:
            state.last_operation = meaningful.operation
            state.last_requirements = meaningful.requirements
            state.last_request = meaningful
            if (
                len(names) == 1
                and meaningful.operation
                in {Operation.DESCRIBE, Operation.EXPLAIN, Operation.ATTRIBUTE}
            ):
                # Talking about one thing narrows the topic: older subjects from a
                # previous comparison stop competing for "it".
                state.subjects = names[:1]
        state.last_turn = resolved.frame.text
        self._push_goal(state, names)

    def observe_legacy(self, text: str, reply, context) -> None:
        """Record subjects for turns answered by the older dispatch path."""

        state = self.state(context)
        if state.last_turn == text:
            return
        names = [
            term.key for term in self.index.find_all(text) if term.kind == "fact"
        ]
        meta = getattr(reply, "meta", {}) or {}
        topic = meta.get("topic")
        if not names and isinstance(topic, str):
            names.append(topic)
        state.last_turn = text
        if not names:
            return
        self._push(state, names[:2])
        operation = (
            Operation.DESCRIBE
            if meta.get("fact_card")
            else Operation.EXPLAIN
        )
        state.last_operation = operation
        state.last_requirements = ()
        state.last_request = Request(
            clause=text,
            operation=operation,
            subjects=tuple(
                Mention(text=name, kind="entity", resolved=name) for name in names[:2]
            ),
        )
        self._push_goal(state, names[:2])

    def remember(self, context, name: str, kind: str = "") -> None:
        state = self.state(context)
        self._push(state, [name])
        if kind:
            state.subject_kinds[name] = kind

    def reset(self, context) -> None:
        self.state(context).reset()

    # -- summaries ---------------------------------------------------------
    def summarize(self, context) -> str:
        state = self.state(context)
        questions = [turn.text for turn in context.turns if turn.role == "user"][-6:]
        if not questions:
            return "We haven't talked about anything yet."
        lines: list[str] = []
        for index, question in enumerate(questions, start=1):
            terms = [
                term.key
                for term in self.index.find_all(question)
                if term.kind in {"fact", "knowledge"}
            ]
            subject = ", ".join(dict.fromkeys(terms)) or question.strip()[:70]
            lines.append(f"{index}. You asked about {subject}.")
        goal = state.goals[-1] if state.goals else ""
        tail = f"\n\nLast thread: {goal}." if goal else ""
        return "**Conversation so far**\n\n" + "\n".join(lines) + tail

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def _push(state: DialogueState, names: list[str]) -> None:
        for name in names:
            if name in state.subjects:
                state.subjects.remove(name)
            state.subjects.append(name)
        state.subjects[:] = state.subjects[-MAX_SUBJECTS:]

    @staticmethod
    def _push_goal(state: DialogueState, names: list[str]) -> None:
        operation = state.last_operation.value if state.last_operation else "turn"
        subject = ", ".join(names[:2]) if names else "general"
        state.goals.append(f"{operation} {subject}".strip())
        state.goals[:] = state.goals[-5:]


__all__ = ["DialogueManager", "DialogueState"]

__all__ += []
