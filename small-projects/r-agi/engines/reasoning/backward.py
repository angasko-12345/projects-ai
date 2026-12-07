"""Goal-directed search over the same premises (backward chaining).

Forward chaining materialises every fact the rules imply. That is the right
default — the answers are then cheap to look up — but it is bounded, and when a
cap is hit the closure is incomplete. :class:`BackwardReasoner` starts from the
question instead: it proves one goal by finding the premises that would produce
it, recursing only along chains that can reach the goal.

The proof it returns is ordinary :class:`~engines.reasoning.model.Derivation`
objects, so an answer can cite a backward proof exactly like a forward one.
"""

from __future__ import annotations

from collections.abc import Iterable

from engines.reasoning.model import Derivation, Rule, TypedFact
from engines.reasoning.store import FactStore

__all__ = ["BackwardReasoner"]


class BackwardReasoner:
    """Prove one goal without materialising the whole closure."""

    def __init__(
        self,
        store: FactStore,
        rules: Iterable[Rule],
        *,
        max_depth: int = 8,
        max_steps: int = 256,
    ) -> None:
        self.store = store
        self.rules = tuple(rules)
        self.max_depth = max(1, int(max_depth))
        self.max_steps = max(1, int(max_steps))
        self.steps = 0

    def prove(self, subject: str, attribute: str, value: str) -> tuple[Derivation, ...] | None:
        """A proof of ``subject --attribute--> value``, or ``None``.

        ``None`` means "not established within the bounds", never "false".
        """

        self.steps = 0
        proof = self._prove(subject, attribute, value, depth=0, trail=frozenset())
        return None if proof is None else tuple(proof)

    # -- search ----------------------------------------------------------
    def _prove(
        self,
        subject: str,
        attribute: str,
        value: str,
        *,
        depth: int,
        trail: frozenset[tuple[str, str, str]],
    ) -> list[Derivation] | None:
        # A cycle must not "prove" that a thing is part of itself; forward
        # chaining refuses that conclusion, so the backward search does too.
        if subject == value:
            return None
        if depth > self.max_depth:
            return None
        self.steps += 1
        if self.steps > self.max_steps:
            return None

        key = (subject, attribute, value)
        if key in trail:
            return None
        trail = trail | {key}

        direct = next(
            (fact for fact in self.store.get(subject, attribute) if fact.value == value),
            None,
        )
        if direct is not None:
            return [
                Derivation(
                    rule=f"given.{attribute}",
                    premises=(direct,),
                    conclusion=direct,
                    depth=0,
                )
            ]

        for rule in self.rules:
            if rule.conclusion != attribute:
                continue
            for middle in self.store.get(subject, rule.relation):
                # A derivation of `subject R subject` is not a useful conclusion.
                if middle.value == value:
                    continue
                rest = self._prove(
                    middle.value,
                    rule.relation,
                    value,
                    depth=depth + 1,
                    trail=trail,
                )
                if rest is None:
                    continue
                conclusion = TypedFact(
                    subject=subject,
                    attribute=attribute,
                    value=value,
                    source=f"rule:{rule.id}",
                )
                return [
                    *rest,
                    Derivation(
                        rule=rule.id,
                        premises=(middle, rest[-1].conclusion),
                        conclusion=conclusion,
                        depth=depth + 1,
                    ),
                ]
        return None
