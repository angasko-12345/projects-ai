"""Bounded forward chaining (U6).

The loop stops at a fixed point, an iteration cap or the store's fact cap, and it
says which. Nothing is asserted that is not a :class:`Derivation` with premises,
so an answer can always be walked back to the rows it came from.
"""

from __future__ import annotations

from collections.abc import Iterable

from engines.reasoning.model import Derivation, Rule, TypedFact
from engines.reasoning.store import FactStore
from engines.reasoning.unify import substitute, unify

__all__ = ["Reasoner"]

#: Attributes that may hold more than one value per subject. Everything else is
#: treated as functional, which is what makes contradiction detection meaningful.
MULTI_VALUED = frozenset(
    {"part_of", "causes", "causes_indirectly", "related", "used_for", "broader", "narrower"}
)


class Reasoner:
    """Derive every fact the rule set implies, within the declared bounds."""

    def __init__(
        self,
        store: FactStore,
        rules: Iterable[Rule],
        *,
        max_iterations: int = 32,
        max_derivations: int = 4000,
    ) -> None:
        self.store = store
        self.rules = tuple(rules)
        self.max_iterations = max(1, int(max_iterations))
        self.max_derivations = max(1, int(max_derivations))
        self._derivations: list[Derivation] = []
        self._depth: dict[tuple[str, str, str], int] = {}
        self.iterations = 0
        self.truncated = False

    # -- public ----------------------------------------------------------
    def run(self) -> tuple[Derivation, ...]:
        if self._derivations:
            return tuple(self._derivations)
        for iteration in range(self.max_iterations):
            self.iterations = iteration + 1
            added = 0
            for rule in self.rules:
                added += self._apply(rule)
            if not added:
                return tuple(self._derivations)
            if self.store.truncated:
                # The fact ceiling was hit, so the fixed point was not reached.
                self.truncated = True
                return tuple(self._derivations)
            if len(self._derivations) >= self.max_derivations:
                self.truncated = True
                return tuple(self._derivations)
        self.truncated = True
        return tuple(self._derivations)

    @property
    def derivations(self) -> tuple[Derivation, ...]:
        return tuple(self._derivations)

    def depth_of(self, fact: TypedFact) -> int:
        return self._depth.get(fact.key(), 0)

    # -- rules -----------------------------------------------------------
    def _apply(self, rule: Rule) -> int:
        """One pass of a transitivity rule. Returns how many facts were added."""

        added = 0
        first_pattern = ("?a", rule.relation, "?b")
        second_pattern = ("?b", rule.relation, "?c")
        for first in self.store.triples(rule.relation):
            bindings = unify(first_pattern, first)
            if bindings is None:  # pragma: no cover - the pattern always matches
                continue
            for second in self.store.get(first.value, rule.relation):
                joined = unify(second_pattern, second)
                if joined is None:
                    continue
                if joined["b"] != bindings["b"]:
                    continue
                subject, attribute, value = substitute(
                    ("?a", rule.conclusion, "?c"),
                    {**bindings, "c": joined["c"]},
                )
                if subject == value:
                    # A cycle would otherwise "prove" that a thing is part of
                    # itself, which is not a useful conclusion.
                    continue
                conclusion = TypedFact(
                    subject=subject,
                    attribute=attribute,
                    value=value,
                    source=f"rule:{rule.id}",
                )
                depth = max(
                    self.depth_of(first), self.depth_of(second)
                ) + 1
                if self.store.add(conclusion):
                    self._depth[conclusion.key()] = depth
                    self._derivations.append(
                        Derivation(
                            rule=rule.id,
                            premises=(first, second),
                            conclusion=conclusion,
                            depth=depth,
                        )
                    )
                    added += 1
                    if len(self._derivations) >= self.max_derivations:
                        self.truncated = True
                        return added
                if self.store.truncated:
                    self.truncated = True
                    return added
        return added

    # -- integrity -------------------------------------------------------
    def contradictions(self) -> list[tuple[TypedFact, TypedFact]]:
        """Two different values for one functional attribute of one subject."""

        seen: dict[tuple[str, str], TypedFact] = {}
        clashes: list[tuple[TypedFact, TypedFact]] = []
        for fact in self.store.all():
            if fact.attribute in MULTI_VALUED:
                continue
            if fact.source.startswith("rule:"):
                continue
            key = (fact.subject, fact.attribute)
            previous = seen.get(key)
            if previous is None:
                seen[key] = fact
            elif previous.value != fact.value:
                clashes.append((previous, fact))
        return clashes
