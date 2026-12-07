"""Turn a derivation into an inspectable trace (U6 / U10 groundwork).

Every :class:`~core.answer.TraceStep` here is built from a real derivation: the
premises listed are the premise facts, the rule id is the rule that fired, and
the depth is the chaining depth. Nothing is paraphrased into a step that did not
happen.
"""

from __future__ import annotations

from engines.reasoning.model import Derivation

__all__ = ["describe_derivation", "trace_steps"]


def describe_derivation(derivation: Derivation) -> str:
    premises = " and ".join(derivation.premises_described())
    return f"{premises} ⇒ {derivation.conclusion.describe()}"


def trace_steps(derivations: list[Derivation] | tuple[Derivation, ...]):
    """``(label, detail, data)`` triples, one per derivation, best-first."""

    steps = []
    for derivation in derivations:
        steps.append(
            (
                derivation.rule,
                describe_derivation(derivation),
                {
                    "rule": derivation.rule,
                    "premises": list(derivation.premises_described()),
                    "conclusion": derivation.conclusion.describe(),
                    "depth": derivation.depth,
                },
            )
        )
    return steps
