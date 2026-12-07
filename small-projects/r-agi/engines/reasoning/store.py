"""A finite fact base with indexes and hard caps (U6).

The store is the only mutable state in the reasoning engine. It refuses to grow
past ``max_facts`` rather than letting a rule set run away, and it records that
it refused, so an answer can say it was truncated instead of pretending the
result is complete.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from engines.reasoning.model import TypedFact

__all__ = ["FactStore"]


class FactStore:
    """Indexed premises with a hard ceiling."""

    def __init__(self, facts: Iterable[TypedFact] = (), *, max_facts: int = 4000) -> None:
        self.max_facts = max(1, int(max_facts))
        self._facts: dict[tuple[str, str, str], TypedFact] = {}
        self._by_subject_attribute: dict[
            tuple[str, str], list[TypedFact]
        ] = defaultdict(list)
        self._by_attribute_value: dict[tuple[str, str], list[TypedFact]] = defaultdict(
            list
        )
        self.truncated = False
        for fact in facts:
            self.add(fact)

    # -- writes ----------------------------------------------------------
    def add(self, fact: TypedFact) -> bool:
        """Add one fact. Returns True when it was new.

        The cap is checked before every insert; once it is hit the store refuses
        silently but sets :attr:`truncated`, so the caller can report an
        incomplete derivation set rather than an incorrect one.
        """

        key = fact.key()
        if key in self._facts:
            return False
        if len(self._facts) >= self.max_facts:
            self.truncated = True
            return False
        self._facts[key] = fact
        self._by_subject_attribute[(fact.subject, fact.attribute)].append(fact)
        self._by_attribute_value[(fact.attribute, fact.value)].append(fact)
        return True

    # -- reads -----------------------------------------------------------
    def get(self, subject: str, attribute: str) -> list[TypedFact]:
        return list(self._by_subject_attribute.get((subject, attribute), ()))

    def subjects(self, attribute: str, value: str) -> list[TypedFact]:
        return list(self._by_attribute_value.get((attribute, value), ()))

    def triples(self, relation: str) -> list[TypedFact]:
        """Every fact with this attribute, in a deterministic order."""

        return sorted(
            (fact for fact in self._facts.values() if fact.attribute == relation),
            key=lambda fact: (fact.subject, fact.value),
        )

    def attributes(self) -> list[str]:
        return sorted({fact.attribute for fact in self._facts.values()})

    def all(self) -> list[TypedFact]:
        return [self._facts[key] for key in sorted(self._facts)]

    def __len__(self) -> int:
        return len(self._facts)

    def __contains__(self, fact: object) -> bool:
        return isinstance(fact, TypedFact) and fact.key() in self._facts
