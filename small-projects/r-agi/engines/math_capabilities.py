"""The mathematics engine's advertised capabilities, in one checkable place.

The dispatch table in :mod:`engines.mathematics` decides *how* a request is
answered; this module states *what* is answered. Keeping the inventory separate
means the documentation, the evaluation dataset and the tests can all assert
against the same list instead of drifting from it.

Every capability names the :class:`engines.math_notation.MathRequest` operation it
produces, one input that reaches it, and whether the answer is exact.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["CAPABILITIES", "Capability", "capability_for", "operations"]


@dataclass(frozen=True, slots=True)
class Capability:
    """One operation the engine performs, with a working example."""

    operation: str
    title: str
    example: str
    exact: bool
    note: str = ""


CAPABILITIES: tuple[Capability, ...] = (
    Capability("evaluate", "Arithmetic and functions", "sqrt(2) + 1/3", True,
               "Rationals, powers, roots, logs, trigonometry, factorials."),
    Capability("solve", "Equations and inequalities", "evaluate 2x + 1 > 2", True,
               "One unknown, including chained comparisons."),
    Capability("solve_system", "Simultaneous equations", "solve x + y = 3, x - y = 1", True,
               "Linear and polynomial systems with one solution set."),
    Capability("substitute", "Substitution", "evaluate 2x + 1 at x = 3", True),
    Capability("derivative", "Differentiation", "derivative of x^3 + 2x", True),
    Capability("integral", "Integration", "integrate x^2 from 0 to 1", True,
               "Indefinite and definite; exact antiderivatives only."),
    Capability("limit", "Limits", "limit of sin(x)/x as x -> 0", True),
    Capability("domain", "Domain", "domain of 1/x", True),
    Capability("range", "Range", "range of x^2", True),
    Capability("simplify", "Simplification", "simplify (x^2 - 1)/(x - 1)", True),
    Capability("factor", "Factorisation", "factor x^2 - 1", True),
    Capability("expand", "Expansion", "expand (x + 1)^2", True),
    Capability("gcd", "Greatest common divisor", "gcd of 12, 18", True),
    Capability("lcm", "Least common multiple", "lcm of 4, 6", True),
    Capability("divisors", "Divisors", "divisors of 36", True),
    Capability("factorint", "Prime factorisation", "prime factors of 360", True),
    Capability("isprime", "Primality", "is 97 prime", True),
    Capability("mod", "Remainder", "17 mod 5", True),
    Capability("mean", "Mean", "mean of 4, 8, 15, 16, 23, 42", True),
    Capability("median", "Median", "median of 3, 1, 2", True),
    Capability("mode", "Mode", "mode of 1, 2, 2, 3", True),
    Capability("variance", "Variance", "variance of 2, 4, 6", True,
               "Population variance of the listed values."),
    Capability("stdev", "Standard deviation", "standard deviation of 2, 4, 6", True,
               "Square root of the population variance."),
    Capability("determinant", "Determinant", "determinant of [[1, 2], [3, 4]]", True),
    Capability("inverse", "Matrix inverse", "inverse of [[1, 2], [3, 4]]", True),
    Capability("eigenvalues", "Eigenvalues", "eigenvalues of [[2, 0], [0, 3]]", True),
    Capability("transpose", "Transpose", "transpose of [[1, 2], [3, 4]]", True),
    Capability("rank", "Rank", "rank of [[1, 2], [3, 4]]", True),
    Capability("compare", "Comparison", "compare 2^10 and 1000", True),
    Capability("approximate", "Decimal approximation", "approximate pi to 5 digits", False,
               "The only operation that returns a rounded decimal on purpose."),
    Capability("plot", "Plotting", "plot sin(x) from -6 to 6", False,
               "Renders a PNG locally with Matplotlib."),
)

_BY_OPERATION = {item.operation: item for item in CAPABILITIES}


def operations() -> frozenset[str]:
    """Every operation name the inventory claims."""

    return frozenset(_BY_OPERATION)


def capability_for(operation: str) -> Capability | None:
    """The capability behind one operation, or ``None`` if it is not claimed."""

    return _BY_OPERATION.get(operation)
