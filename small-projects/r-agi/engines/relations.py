"""Answer relationship questions from the curated knowledge graph.

The graph in :mod:`engines.knowledge_graph` has existed since P3 and was used for
browsing only. This module turns it into an answer path for five shapes of
question:

    what causes X             what does X cause
    what is X part of         what is related to X
    how are X and Y connected

Everything here is deliberately conservative:

* Endpoints are resolved by **exact** key, title or alias. There is no fuzzy
  match, because a near-miss endpoint would let the answer invent an edge that
  does not exist - the one thing this engine must never do.
* Only curated edges are returned. Every hop is a row in the hand-written table,
  so an answer can be checked against the source by eye.
* Traversal is bounded, sorted and cycle-safe (``KnowledgeGraph.traverse``).
* When there is no edge, the engine refuses plainly instead of offering a
  vocabulary neighbour and calling it a relationship. Lexical neighbours in
  ``engines.knowledge_index`` are a browsing aid and stay out of answers.

The engine returns data (:class:`RelationAnswer`), never a chat reply, so it can
be tested without the router and reused by the reasoning engine later.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from engines.knowledge import KnowledgeEngine, KnowledgeEntry
from engines.knowledge_graph import Edge, KnowledgeGraph, Link

__all__ = [
    "RelationAnswer",
    "RelationHop",
    "RelationshipEngine",
    "MAX_RELATION_HOPS",
]

#: Most relationships one answer will list. A breadth-first walk over 162 edges
#: cannot run away, but a cap keeps the reply readable and the cost fixed.
MAX_RELATION_HOPS = 8

#: Deepest walk for a two-topic "how are they connected" question.
CONNECTION_DEPTH = 2

#: Question shapes, in the order they are tried. Each pattern captures the
#: endpoint phrase; ``direction`` says which way to read the edge.
_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "causes",
        re.compile(r"^what (?:does|do) (?P<subject>.+?) cause\b"),
        "out",
    ),
    (
        # "What is caused by X" asks for X's effects, so it reads outgoing edges;
        # "what causes X" asks for X's causes and reads incoming ones.
        "causes",
        re.compile(r"^what (?:is|are) caused by (?P<subject>.+?)$"),
        "out",
    ),
    (
        "causes",
        re.compile(r"^what causes (?P<subject>.+?)$"),
        "in",
    ),
    (
        "part_of",
        re.compile(r"^what (?:is|are) (?P<subject>.+?) (?:a )?part of$"),
        "out",
    ),
    (
        "part_of",
        re.compile(r"^what (?:is|are) part of (?P<subject>.+?)$"),
        "in",
    ),
    (
        "broader",
        re.compile(r"^what (?:is|are) (?P<subject>.+?) (?:an? )?(?:example|instance|kind) of$"),
        "out",
    ),
    (
        "used_for",
        re.compile(r"^what (?:is|are) (?P<subject>.+?) used for$"),
        "out",
    ),
    (
        "related",
        re.compile(r"^what (?:is|are) related to (?P<subject>.+?)$"),
        "out",
    ),
    (
        "related",
        re.compile(r"^what (?:relates|relate) to (?P<subject>.+?)$"),
        "out",
    ),
)

#: Two-topic shapes. ``(pattern, left_group, right_group)``.
_PAIR_PATTERNS: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (
        re.compile(r"^how (?:is|are) (?P<left>.+?) related to (?P<right>.+?)$"),
        "left",
        "right",
    ),
    (
        re.compile(r"^how (?:is|are) (?P<left>.+?) connected to (?P<right>.+?)$"),
        "left",
        "right",
    ),
    (
        re.compile(
            r"^how (?:is|are) (?P<left>.+?) and (?P<right>.+?) (?:connected|related)$"
        ),
        "left",
        "right",
    ),
    (
        re.compile(
            r"^what is the relationship between (?P<left>.+?) and (?P<right>.+?)$"
        ),
        "left",
        "right",
    ),
)

#: Leading articles and trailing punctuation are noise around a topic name.
_STRIP_LEAD = re.compile(r"^(?:the|a|an)\s+", re.IGNORECASE)
_STRIP_TAIL = re.compile(r"[\s?.!,;:]+$")


@dataclass(frozen=True, slots=True)
class RelationHop:
    """One returned relationship, with the edge that proves it."""

    relation: str
    key: str
    title: str
    depth: int = 1
    #: The curated row this hop came from, rendered for the answer's provenance.
    evidence: str = ""

    def describe(self) -> str:
        return f"{self.relation} → {self.title}"


@dataclass(frozen=True, slots=True)
class RelationAnswer:
    """A resolved relationship question.

    ``kind`` is one of:

    ``answers``
        Curated edges were found; ``hops`` lists them.
    ``none``
        The endpoints are real topics but no curated edge matches. This is a
        refusal, not a failure, and the text says so.
    ``unknown_topic``
        One endpoint is not a topic in the library at all.
    ``no_path``
        Both topics exist but the bounded walk found no connection.
    """

    kind: str
    question: str
    subject: KnowledgeEntry | None
    text: str
    hops: tuple[RelationHop, ...] = ()
    target: KnowledgeEntry | None = None
    #: Provenance label shown with the answer, e.g. ``curated · knowledge_graph``.
    source_label: str = "curated · knowledge_graph"
    meta: dict[str, object] = field(default_factory=dict)


def _clean(phrase: str) -> str:
    text = _STRIP_TAIL.sub("", (phrase or "").strip().lower())
    text = _STRIP_LEAD.sub("", text)
    return _STRIP_TAIL.sub("", text).strip()


class RelationshipEngine:
    """Deterministic answers to relationship questions over curated edges."""

    def __init__(
        self,
        graph: KnowledgeGraph,
        knowledge: KnowledgeEngine,
        *,
        enabled: bool = True,
    ) -> None:
        self.graph = graph
        self.knowledge = knowledge
        self.enabled = enabled
        self._index: dict[str, KnowledgeEntry] = {}
        for entry in knowledge.entries:
            for term in (entry.key, entry.title.lower(), *entry.aliases):
                cleaned = _clean(term)
                if cleaned:
                    self._index.setdefault(cleaned, entry)

    # -- endpoint resolution ---------------------------------------------
    def topic(self, phrase: str) -> KnowledgeEntry | None:
        """Exact key, title or alias only. Never fuzzy, never inferred."""

        cleaned = _clean(phrase)
        if not cleaned:
            return None
        return self._index.get(cleaned)

    # -- answering --------------------------------------------------------
    def answer(self, text: str) -> RelationAnswer | None:
        """Answer a relationship question, or ``None`` if it is not one.

        ``None`` means \"this is not a relationship question\" and lets the next
        route try. A recognised question always returns a
        :class:`RelationAnswer`, including refusals.
        """

        if not self.enabled:
            return None
        question = " ".join((text or "").lower().split())
        if not question:
            return None

        for pattern, left, right in _PAIR_PATTERNS:
            match = pattern.match(question)
            if match:
                return self._pair_answer(
                    text, match.group(left), match.group(right)
                )

        for relation, pattern, direction in _PATTERNS:
            match = pattern.match(question)
            if match:
                return self._single_answer(text, relation, direction, match.group("subject"))
        return None

    def _single_answer(
        self, question: str, relation: str, direction: str, phrase: str
    ) -> RelationAnswer:
        subject = self.topic(phrase)
        if subject is None:
            return RelationAnswer(
                "unknown_topic",
                question,
                None,
                f"I do not have a curated topic called \u201c{_clean(phrase)}\u201d, "
                "so I cannot answer that from the relationship table.",
                meta={"unresolved": _clean(phrase)},
            )

        hops = self._hops(subject.key, relation, direction)
        if not hops:
            return RelationAnswer(
                "none",
                question,
                subject,
                f"I have no curated relationship for that: nothing in "
                f"\u201c{subject.title}\u201d is recorded as {_label(relation)}.",
                meta={"relation": relation, "direction": direction},
            )

        headline = _headline(relation, direction, subject.title, len(hops))
        lines = [headline, ""]
        for index, hop in enumerate(hops, start=1):
            lines.append(f"{index}. **{hop.title}** \u2014 {hop.evidence}")
        answer = RelationAnswer(
            "answers",
            question,
            subject,
            "\n".join(lines),
            hops=hops,
            meta={
                "relation": relation,
                "direction": direction,
                "edges": [hop.evidence for hop in hops],
            },
        )
        return answer

    def _pair_answer(self, question: str, left_phrase: str, right_phrase: str) -> RelationAnswer:
        left = self.topic(left_phrase)
        missing = None
        if left is None:
            missing = left_phrase
        right = self.topic(right_phrase)
        if right is None:
            missing = right_phrase
        if missing is not None:
            return RelationAnswer(
                "unknown_topic",
                question,
                left,
                f"I do not have a curated topic called \u201c{_clean(missing)}\u201d, "
                "so I cannot trace a connection to it.",
                meta={"unresolved": _clean(missing)},
            )
        assert left is not None and right is not None

        path = self._shortest_path(left.key, right.key, CONNECTION_DEPTH)
        if path is None:
            return RelationAnswer(
                "no_path",
                question,
                left,
                f"I have no curated path between \u201c{left.title}\u201d and "
                f"\u201c{right.title}\u201d within {CONNECTION_DEPTH} hops. "
                "The two topics exist; the connection does not.",
                target=right,
                meta={"depth": CONNECTION_DEPTH},
            )

        hops, edges = path
        lines = [
            f"**{left.title} \u2192 {right.title}** ({len(hops)} hop"
            f"{'' if len(hops) == 1 else 's'}, curated \u00b7 knowledge_graph)",
            "",
        ]
        for index, hop in enumerate(hops, start=1):
            lines.append(f"{index}. {hop}")
        return RelationAnswer(
            "answers",
            question,
            left,
            "\n".join(lines),
            hops=tuple(
                RelationHop(
                    relation=relation,
                    key=key,
                    title=self._title(key),
                    depth=index + 1,
                    evidence=edge.describe(),
                )
                for index, (relation, key, edge) in enumerate(edges)
            ),
            target=right,
            meta={"edges": [edge.describe() for _, _, edge in edges]},
        )

    # -- graph helpers ----------------------------------------------------
    def _title(self, key: str) -> str:
        entry = self._index.get(key)
        return entry.title if entry is not None else key

    def _hops(self, key: str, relation: str, direction: str) -> tuple[RelationHop, ...]:
        """Curated hops for one direction, sorted and capped."""

        wanted = _wanted_relations(relation, direction)
        hops: list[RelationHop] = []
        for edge, endpoint in self._neighbours(key, direction):
            if edge.relation not in wanted:
                continue
            hops.append(
                RelationHop(
                    relation=edge.relation,
                    key=endpoint,
                    title=self._title(endpoint),
                    evidence=edge.describe(),
                )
            )
        hops.sort(key=lambda hop: (hop.title.lower(), hop.key))
        return tuple(hops[:MAX_RELATION_HOPS])

    def _neighbours(self, key: str, direction: str) -> list[tuple[Edge, str]]:
        """``(edge, other endpoint)`` pairs, read in the asked direction.

        ``out`` follows edges written with ``key`` as the source; ``in`` follows
        edges written with ``key`` as the target. ``related`` is the one symmetric
        type in the table, so it is read from both ends: "what is related to
        gravity" must find `black-hole related gravity`. Every other type is read
        strictly one way, because walking a `part_of` edge backwards is a
        different question ("what is part of X").
        """

        pairs: list[tuple[Edge, str]] = []
        for edge in self.graph.edges:
            symmetric = edge.relation == "related"
            if direction == "out":
                if edge.source == key:
                    pairs.append((edge, edge.target))
                elif symmetric and edge.target == key:
                    pairs.append((edge, edge.source))
            else:
                if edge.target == key:
                    pairs.append((edge, edge.source))
                elif symmetric and edge.source == key:
                    pairs.append((edge, edge.target))
        return pairs

    def _shortest_path(
        self, start: str, goal: str, max_depth: int
    ) -> tuple[list[str], list[tuple[str, str, Edge]]] | None:
        """Breadth-first path, deterministic, bounded, cycle-safe."""

        if start == goal:
            return [], []
        visited = {start}
        queue: list[tuple[str, list[str], list[tuple[str, str, Edge]]]] = [
            (start, [], [])
        ]
        while queue:
            current, steps, edges = queue.pop(0)
            if len(edges) >= max_depth:
                continue
            for link in self._links(current):
                if link.key in visited:
                    continue
                edge = self._edge_for(current, link)
                if edge is None:  # pragma: no cover - links come from edges
                    continue
                next_steps = [*steps, link.relation]
                next_edges = [*edges, (link.relation, link.key, edge)]
                if link.key == goal:
                    return next_steps, next_edges
                visited.add(link.key)
                queue.append((link.key, next_steps, next_edges))
        return None

    def _links(self, key: str) -> list[Link]:
        """Outgoing and incoming curated links, in a stable order."""

        return self.graph.links(key)

    def _edge_for(self, key: str, link: Link) -> Edge | None:
        for edge in self.graph.edges:
            if link.inverse:
                if edge.target == key and edge.source == link.key:
                    return edge
            elif edge.source == key and edge.target == link.key:
                return edge
        return None


def _wanted_relations(relation: str, direction: str) -> set[str]:
    """Which edge types answer the question, given how it was asked.

    "What is X part of" reads `part_of` and `narrower` (the same containment
    claim written from the other end). "What is part of X" reads only `part_of`,
    because there the edge direction is reversed.
    """

    if relation == "part_of":
        return {"part_of", "narrower"} if direction == "out" else {"part_of"}
    if relation == "broader":
        return {"broader"}
    if relation == "related":
        return {"related"}
    if relation == "used_for":
        return {"used_for"}
    return {"causes"}


def _label(relation: str) -> str:
    return {
        "causes": "caused by it",
        "part_of": "part of something larger",
        "broader": "a broader category",
        "related": "related to anything",
        "used_for": "used for anything",
    }[relation]


def _headline(relation: str, direction: str, title: str, count: int) -> str:
    if relation == "causes" and direction == "out":
        return f"**What {title} causes** ({count}, curated \u00b7 knowledge_graph)"
    if relation == "causes":
        return f"**What causes {title}** ({count}, curated \u00b7 knowledge_graph)"
    if relation == "part_of" and direction == "out":
        return f"**What {title} is part of** ({count}, curated \u00b7 knowledge_graph)"
    if relation == "part_of":
        return f"**What is part of {title}** ({count}, curated \u00b7 knowledge_graph)"
    if relation == "broader":
        return f"**Broader topics for {title}** ({count}, curated \u00b7 knowledge_graph)"
    if relation == "used_for":
        return f"**What {title} is used for** ({count}, curated \u00b7 knowledge_graph)"
    return f"**What is related to {title}** ({count}, curated \u00b7 knowledge_graph)"

