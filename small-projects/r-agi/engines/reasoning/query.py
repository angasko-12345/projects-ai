"""Answer questions by deriving, not by looking up (U6).

The shapes this engine claims are the ones the fact table and the relationship
table deliberately do **not** answer:

* ``is X taller than Y`` - a yes/no comparison with both numbers shown. The fact
  engine answers "which is taller"; it has no yes/no phrasing.
* ``is X part of Y`` - follows a chain of curated ``part_of`` edges, which no
  single lookup can.
* ``does X cause Y`` - the same, over ``causes``.
* ``how many <kind> are there`` - an aggregation over the fact table.

Anything else returns ``None`` so the next route can answer, and a recognised
question with no premises returns a refusal instead of a guess.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from engines.facts import FactEngine
from engines.knowledge_graph import KnowledgeGraph
from engines.reasoning.backward import BackwardReasoner
from engines.reasoning.engine import Reasoner
from engines.reasoning.explain import describe_derivation
from engines.reasoning.model import Derivation, TypedFact
from engines.reasoning.rules_builtin import BUILT_IN_RULES, INDIRECT_CAUSES
from engines.reasoning.store import FactStore

__all__ = ["ReasoningAnswer", "ReasoningEngine"]

#: Adjective -> canonical attribute. Deliberately small: guessing that "bigger"
#: means area rather than diameter is how a wrong number gets stated confidently.
ADJECTIVES: dict[str, str] = {
    "taller": "height_m",
    "highest": "height_m",
    "longer": "length_km",
    "deeper": "depth_m",
    "older": "year",
}

_COMPARE = re.compile(
    r"^is (?P<a>.+?) (?:a |an )?(?P<adj>taller|longer|deeper|older) than (?P<b>.+?)$"
)
_PART_OF = re.compile(r"^is (?P<a>.+?) (?:a )?part of (?P<b>.+?)$")
_CAUSES = re.compile(
    r"^does (?P<a>.+?) (?:directly or indirectly )?(?:cause|lead to|result in) (?P<b>.+?)$"
)
_COUNT = re.compile(r"^how many (?P<kind>[a-z]+) are there$")

_ARTICLES = re.compile(r"^(?:the|a|an)\s+", re.IGNORECASE)
_TRIM = re.compile(r"[\s?.!,]+$")


@dataclass(frozen=True, slots=True)
class ReasoningAnswer:
    """One derived answer, its premises and its refusals.

    ``kind`` is ``derived``, ``refused`` (recognised but no premises) or
    ``unknown_entity`` (a named thing the tables do not have).
    """

    kind: str
    question: str
    text: str
    derivations: tuple[Derivation, ...] = ()
    source_kind: str = "rule"
    meta: dict[str, object] = field(default_factory=dict)

    @property
    def premises(self) -> tuple[str, ...]:
        described: list[str] = []
        for derivation in self.derivations:
            described.extend(derivation.premises_described())
        return tuple(dict.fromkeys(described))


def _clean(phrase: str) -> str:
    """Lowercase, drop a leading article, and treat a hyphen as a space.

    Topic keys are hyphenated (``plate-tectonics``) while people write them apart,
    so both forms have to resolve to the same thing or a real chain looks missing.
    """

    text = _TRIM.sub("", (phrase or "").strip().lower())
    text = _TRIM.sub("", _ARTICLES.sub("", text)).strip()
    return " ".join(text.replace("-", " ").split())


def _number(value: float) -> str:
    return f"{value:g}"


class ReasoningEngine:
    """A bounded derivation surface over the curated fact table and graph."""

    def __init__(
        self,
        graph: KnowledgeGraph,
        facts: FactEngine,
        *,
        enabled: bool = True,
        max_facts: int = 4000,
        max_iterations: int = 32,
    ) -> None:
        self.graph = graph
        self.facts = facts
        self.enabled = enabled
        # Two namespaces, deliberately separate: a fact entity is keyed by its
        # display name ("Mount Everest") and a topic by its graph key
        # ("mount-everest"). Collapsing them made a real curated edge look absent,
        # because the entity name was looked up where the key belonged.
        self._entities: dict[str, str] = {}
        self._topics: dict[str, str] = {}
        store = FactStore(max_facts=max_facts)
        for edge in graph.edges:
            store.add(
                TypedFact(edge.source, edge.relation, edge.target, source="knowledge_graph")
            )
        for entity in facts.entities:
            self._entities[_clean(entity.name)] = entity.name
            for term in entity.terms:
                self._entities.setdefault(_clean(term), entity.name)
            for attribute, value in entity.attributes:
                if isinstance(value, bool):
                    continue
                if isinstance(value, (int, float)):
                    store.add(
                        TypedFact(
                            entity.name,
                            attribute,
                            _number(float(value)),
                            numeric=float(value),
                            source="facts",
                        )
                    )
                else:
                    store.add(TypedFact(entity.name, attribute, str(value), source="facts"))
        for entry_key in graph.keys():
            self._topics[_clean(entry_key)] = entry_key
        self.reasoner = Reasoner(
            store, BUILT_IN_RULES, max_iterations=max_iterations
        )
        self.backward = BackwardReasoner(store, BUILT_IN_RULES)
        self.derivations = self.reasoner.run()
        self.store = store

    # -- public ----------------------------------------------------------
    def answer(self, text: str) -> ReasoningAnswer | None:
        if not self.enabled:
            return None
        question = " ".join((text or "").lower().split())
        if not question:
            return None

        match = _COMPARE.match(question)
        if match:
            return self._compare(question, match.group("a"), match.group("adj"), match.group("b"))
        match = _PART_OF.match(question)
        if match:
            return self._chain(question, match.group("a"), match.group("b"), "part_of")
        match = _CAUSES.match(question)
        if match:
            return self._chain(question, match.group("a"), match.group("b"), "causes")
        match = _COUNT.match(question)
        if match:
            return self._count(question, match.group("kind"))
        return None

    # -- introspection ---------------------------------------------------
    @property
    def contradictions(self) -> list[tuple[TypedFact, TypedFact]]:
        """Functional attributes holding two different values."""

        return self.reasoner.contradictions()

    def metrics(self) -> dict[str, int]:
        """Deterministic counts over the loaded knowledge and its closure."""

        return {
            "facts": len(self.store),
            "derivations": len(self.derivations),
            "contradictions": len(self.reasoner.contradictions()),
            "rules": len(BUILT_IN_RULES),
            "iterations": self.reasoner.iterations,
        }

    # -- shapes ----------------------------------------------------------
    def _entity(self, phrase: str) -> str | None:
        """A fact-table entity, for numeric questions."""

        return self._entities.get(_clean(phrase))

    def _topic(self, phrase: str) -> str | None:
        """A graph topic key, for chain questions. Preferred over an entity name."""

        cleaned = _clean(phrase)
        return self._topics.get(cleaned) or self._entities.get(cleaned)

    def _compare(self, question: str, left: str, adjective: str, right: str) -> ReasoningAnswer:
        attribute = ADJECTIVES.get(adjective)
        first, second = self._entity(left), self._entity(right)
        missing = left if first is None else (right if second is None else None)
        if missing is not None:
            return ReasoningAnswer(
                "unknown_entity",
                question,
                f"I have no stored facts for \u201c{_clean(missing)}\u201d, so I "
                "cannot compare it.",
            )
        assert first is not None and second is not None
        if attribute is None:  # pragma: no cover - the regex lists the adjectives
            return ReasoningAnswer("refused", question, "I cannot compare that property.")
        left_facts = [fact for fact in self.store.get(first, attribute) if fact.numeric is not None]
        right_facts = [
            fact for fact in self.store.get(second, attribute) if fact.numeric is not None
        ]
        if not left_facts or not right_facts:
            return ReasoningAnswer(
                "refused",
                question,
                f"I have no comparable **{attribute}** for both \u201c{first}\u201d and "
                f"\u201c{second}\u201d, so I will not guess.",
                meta={"attribute": attribute},
            )
        left_fact, right_fact = left_facts[0], right_facts[0]
        assert left_fact.numeric is not None and right_fact.numeric is not None
        clashes = [
            (first_fact, second_fact)
            for first_fact, second_fact in self.reasoner.contradictions()
            if {first_fact.subject, second_fact.subject} & {first, second}
            and {first_fact.attribute, second_fact.attribute} & {attribute}
        ]
        if clashes:
            evidence = "; ".join(
                f"`{a.describe()}` vs `{b.describe()}`" for a, b in clashes
            )
            return ReasoningAnswer(
                "refused",
                question,
                "**I can't answer that.** My stored facts disagree about this "
                f"property ({evidence}), so I won't pick one.",
                meta={"attribute": attribute, "contradictions": len(clashes)},
            )
        yes = left_fact.numeric > right_fact.numeric
        conclusion = TypedFact(first, "greater_than", second, source="rule:order")
        derivation = Derivation(
            rule=f"order.{attribute}",
            premises=(left_fact, right_fact),
            conclusion=conclusion,
        )
        verdict = "Yes" if yes else "No"
        detail = "is" if yes else "is not"
        text = (
            f"**{verdict}.** {first} {detail} {adjective} than {second}.\n\n"
            f"- {first}: {left_fact.value} ({attribute})\n"
            f"- {second}: {right_fact.value} ({attribute})\n"
            f"- rule `order.{attribute}` \u00b7 2 premises"
        )
        if not yes:
            text += "\n\n_Derived from the stored numbers, not from a preference._"
        return ReasoningAnswer(
            "derived",
            question,
            text,
            derivations=(derivation,),
            meta={
                "rule": derivation.rule,
                "premises": list(derivation.premises_described()),
                "conclusion": conclusion.describe(),
            },
        )

    def _chain(self, question: str, left: str, right: str, relation: str) -> ReasoningAnswer:
        start, goal = self._topic(left), self._topic(right)
        missing = left if start is None else (right if goal is None else None)
        if missing is not None:
            return ReasoningAnswer(
                "unknown_entity",
                question,
                f"I have no curated topic or entity called \u201c{_clean(missing)}\u201d, "
                f"so I cannot trace a {relation} chain to it.",
            )
        assert start is not None and goal is not None
        paths = self._paths(start, goal, relation)
        if not paths:
            # The forward closure may be truncated. Prove the goal on demand
            # along the chains that can actually reach it.
            goal_attribute = INDIRECT_CAUSES if relation == "causes" else relation
            proof = self.backward.prove(start, goal_attribute, goal)
            if proof:
                paths = [list(proof)]
        if not paths:
            return ReasoningAnswer(
                "refused",
                question,
                f"**I can't derive that.** There is no curated **{relation.replace('_', ' ')}** "
                f"chain from {start} to {goal}, so the answer is not established.",
                meta={"relation": relation},
            )

        chosen = paths[0]
        claim = (
            f"{start} causes {goal}"
            if relation == "causes"
            else f"{start} is part of {goal}"
        )
        premise_count = sum(len(step.premises) for step in chosen)
        lines = [
            f"**Yes.** {claim}, derived in {len(chosen)} step"
            f"{'' if len(chosen) == 1 else 's'} from {premise_count} "
            f"premise{'s' if premise_count != 1 else ''}.",
            "",
        ]
        for index, step in enumerate(chosen, start=1):
            lines.append(f"{index}. {describe_derivation(step)}")
        if len(paths) > 1:
            lines.append("")
            lines.append(f"_{len(paths)} distinct chains exist; the shortest is shown._")
        return ReasoningAnswer(
            "derived",
            question,
            "\n".join(lines),
            derivations=tuple(chosen),
            meta={
                "relation": relation,
                "rule": chosen[-1].rule,
                "premises": [d.premises_described() for d in chosen],
                "conclusion": chosen[-1].conclusion.describe(),
                "chains": len(paths),
            },
        )

    def _count(self, question: str, kind: str) -> ReasoningAnswer:
        singular = kind[:-3] + "y" if kind.endswith("ies") else kind.rstrip("s")
        members = [
            entity for entity in self.facts.entities if entity.kind == singular
        ]
        if not members:
            return ReasoningAnswer(
                "refused",
                question,
                f"I have no stored entities of the kind \u201c{kind}\u201d, so I cannot "
                "count them.",
            )
        names = sorted(member.name for member in members)
        text = (
            f"**{len(members)}** {kind} are in the table: "
            + ", ".join(names)
            + ".\n\n_Counted over the curated fact table, which is a sample, not a "
            "complete list._"
        )
        return ReasoningAnswer(
            "derived",
            question,
            text,
            meta={"count": len(members), "kind": singular},
        )

    # -- graph search ----------------------------------------------------
    def _paths(self, start: str, goal: str, relation: str, limit: int = 4) -> list[list[Derivation]]:
        """Shortest derivations connecting two entities, deterministic and bounded."""

        if start == goal:
            return []
        frontier: list[tuple[str, list[Derivation]]] = [(start, [])]
        seen = {start}
        found: list[list[Derivation]] = []
        while frontier and len(found) < limit:
            current, trail = frontier.pop(0)
            for derivation in self._outgoing(current, relation):
                if derivation.conclusion.value in seen:
                    continue
                step_trail = [*trail, derivation]
                if derivation.conclusion.value == goal:
                    found.append(step_trail)
                    continue
                seen.add(derivation.conclusion.value)
                frontier.append((derivation.conclusion.value, step_trail))
        found.sort(key=lambda items: (len(items), tuple(d.rule for d in items)))
        return found

    def _outgoing(self, subject: str, relation: str) -> list[Derivation]:
        derivations: list[Derivation] = []
        for derivation in self.reasoner.derivations:
            if (
                derivation.conclusion.subject == subject
                and derivation.conclusion.attribute == relation
            ):
                derivations.append(derivation)
        # Direct, curated edges are derivations of depth zero: premise and
        # conclusion are the same row, which is why they are cited as evidence.
        for fact in self.store.get(subject, relation):
            if fact.source.startswith("rule:"):
                continue
            derivations.append(
                Derivation(
                    rule=f"curated.{relation}",
                    premises=(fact,),
                    conclusion=fact,
                    depth=0,
                )
            )
        if relation == "causes":
            derived = [
                derivation
                for derivation in self.reasoner.derivations
                if derivation.conclusion.subject == subject
                and derivation.conclusion.attribute == INDIRECT_CAUSES
            ]
            derivations.extend(derived)
        derivations.sort(key=lambda item: (item.conclusion.value, item.rule))
        return derivations
