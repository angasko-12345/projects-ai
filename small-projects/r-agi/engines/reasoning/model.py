"""Typed premises, rules and derivations for the reasoning engine (U6).

Nothing here is a language model. A :class:`TypedFact` is ``(subject, attribute,
value)``; a :class:`Rule` says how two facts with a declared relation produce a
third; a :class:`Derivation` records the rule and the exact premises that
produced one conclusion. A conclusion without a derivation does not exist.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Derivation", "NumericOrderRule", "Rule", "TypedFact"]


@dataclass(frozen=True, slots=True)
class TypedFact:
    """One premise: ``subject --attribute--> value``.

    ``numeric`` is set when the value is a number in a canonical unit, which is
    what the ordering rule needs. ``source`` names where the fact came from so an
    answer can cite it (``facts``, ``knowledge_graph`` or ``rule``).
    """

    subject: str
    attribute: str
    value: str
    numeric: float | None = None
    source: str = ""

    def key(self) -> tuple[str, str, str]:
        return (self.subject, self.attribute, self.value)

    def describe(self) -> str:
        return f"{self.subject} {self.attribute} {self.value}"


@dataclass(frozen=True, slots=True)
class Rule:
    """Transitivity over one relation: ``a R b`` and ``b R c`` give ``a R' c``."""

    id: str
    description: str
    relation: str
    conclusion: str


@dataclass(frozen=True, slots=True)
class NumericOrderRule:
    """Ordering over one numeric attribute: ``a.x > b.x`` gives ``a > b``."""

    id: str
    description: str
    attribute: str
    conclusion: str = "greater_than"


@dataclass(frozen=True, slots=True)
class Derivation:
    """One conclusion and everything needed to check it."""

    rule: str
    premises: tuple[TypedFact, ...]
    conclusion: TypedFact
    depth: int = 1

    def premises_described(self) -> tuple[str, ...]:
        return tuple(premise.describe() for premise in self.premises)
