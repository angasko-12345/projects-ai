"""Unification over typed facts (U6).

Patterns use ``?name`` for a variable and plain strings for constants. The
matcher is deliberately tiny: one fact against one pattern, with no backtracking
across facts. Forward chaining supplies the combinations, and keeping unification
that small makes the cost of a rule set predictable.
"""

from __future__ import annotations

from engines.reasoning.model import TypedFact

__all__ = ["VARIABLE_PREFIX", "substitute", "unify"]

VARIABLE_PREFIX = "?"


def _is_variable(term: str) -> bool:
    return term.startswith(VARIABLE_PREFIX)


def unify(pattern: tuple[str, str, str], fact: TypedFact) -> dict[str, str] | None:
    """Bind ``?variables`` in ``pattern`` against ``fact``, or return None."""

    bindings: dict[str, str] = {}
    for pattern_term, fact_term in zip(
        pattern, (fact.subject, fact.attribute, fact.value), strict=True
    ):
        if _is_variable(pattern_term):
            name = pattern_term[len(VARIABLE_PREFIX) :]
            bound = bindings.get(name)
            if bound is not None and bound != fact_term:
                return None
            bindings[name] = fact_term
        elif pattern_term != fact_term:
            return None
    return bindings


def substitute(pattern: tuple[str, str, str], bindings: dict[str, str]) -> tuple[str, str, str]:
    """Fill a pattern's variables from a binding set."""

    filled: list[str] = []
    for term in pattern:
        if _is_variable(term):
            filled.append(bindings.get(term[len(VARIABLE_PREFIX) :], term))
        else:
            filled.append(term)
    return (filled[0], filled[1], filled[2])
