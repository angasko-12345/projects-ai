"""Tests for the typed mathematics layer (notation, dispatch and operations).

`tests/test_math.py` pins the arithmetic that existed before this layer; this
file pins the requests it could not express: inequalities, systems, limits,
number theory, statistics, matrices and substitution.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from core.intent import Intent, IntentClassifier
from engines.math_capabilities import CAPABILITIES, operations
from engines.math_notation import MathNotationError, parse_request, tokenize
from engines.mathematics import MathEngine, MathError


@pytest.fixture(scope="module")
def engine() -> MathEngine:
    return MathEngine()


# -- notation ---------------------------------------------------------------
def test_tokenizer_reads_relations_and_matrices() -> None:
    kinds = [token.kind for token in tokenize("[[1, 2], [3, 4]] <= 5")]
    assert "relation" in kinds
    assert [token.text for token in tokenize("1 + 2")][0] == "1"


def test_tokenizer_refuses_unknown_characters() -> None:
    with pytest.raises(MathNotationError):
        tokenize("2 @ 3")


def test_bracket_mismatch_of_any_kind_is_refused(engine: MathEngine) -> None:
    with pytest.raises(MathError):
        engine.calculate("(1 + 2]")


def test_request_classification_splits_a_system() -> None:
    request = parse_request("solve x + y = 3, x - y = 1")
    assert request.operation == "solve_system"
    assert request.equations == ("x + y = 3", "x - y = 1")


# -- inequalities ----------------------------------------------------------
def test_linear_inequality(engine: MathEngine) -> None:
    result = engine.calculate("evaluate 2x + 1 > 2")
    assert result.kind == "solve"
    assert result.answer == "x > 1/2"
    assert any(step.title == "Solution set" for step in result.steps)


def test_quadratic_inequality_is_an_interval(engine: MathEngine) -> None:
    result = engine.calculate("solve x^2 - 4 <= 0")
    assert result.answer == "-2 ≤ x ≤ 2"


def test_chained_inequality(engine: MathEngine) -> None:
    assert engine.calculate("1 < x < 3").answer == "1 < x < 3"


def test_not_equal_is_a_set_not_a_truth_value(engine: MathEngine) -> None:
    result = engine.calculate("x != 2")
    assert "∪" in result.answer
    assert "2" in result.answer


def test_constant_condition_is_still_verified(engine: MathEngine) -> None:
    assert engine.calculate("2 + 2 = 5").answer == "That statement is false."
    assert engine.calculate("solve 2 > 1").answer == "That statement is true."


# -- systems and calculus --------------------------------------------------
def test_system_of_equations(engine: MathEngine) -> None:
    result = engine.calculate("solve x + y = 3, x - y = 1")
    assert result.kind == "solve_system"
    assert result.answer == "x = 2, y = 1"


def test_limit(engine: MathEngine) -> None:
    result = engine.calculate("limit of sin(x)/x as x -> 0")
    assert result.kind == "limit"
    assert result.answer == "1"


def test_definite_integral_shows_the_antiderivative(engine: MathEngine) -> None:
    result = engine.calculate("integrate x^2 from 0 to 1")
    assert result.answer.startswith("1/3")
    assert any(step.title == "Antiderivative" for step in result.steps)


def test_definite_integral_of_a_transcendental(engine: MathEngine) -> None:
    assert engine.calculate("integrate 1/x from 1 to 2").answer.startswith("log(2)")


def test_substitution(engine: MathEngine) -> None:
    result = engine.calculate("evaluate 2x + 1 at x = 3")
    assert result.kind == "substitute"
    assert result.answer == "7"


def test_domain_and_range(engine: MathEngine) -> None:
    assert engine.calculate("domain of 1/x").answer == "(-∞, 0) ∪ (0, ∞)"
    assert engine.calculate("range of x^2").answer == "[0, ∞)"


# -- number theory ---------------------------------------------------------
@pytest.mark.parametrize(
    ("request_text", "expected"),
    [
        ("gcd of 12, 18, 24", "6"),
        ("lcm of 4, 6, 8", "24"),
        ("divisors of 28", "1, 2, 4, 7, 14, 28"),
        ("prime factors of 360", "2^3 * 3^2 * 5"),
        ("is 97 prime", "97 is prime."),
        ("is 91 prime", "91 is not prime."),
        ("17 mod 5", "2"),
    ],
)
def test_number_theory(engine: MathEngine, request_text: str, expected: str) -> None:
    assert engine.calculate(request_text).answer == expected


def test_non_integer_number_theory_is_refused(engine: MathEngine) -> None:
    with pytest.raises(MathError):
        engine.calculate("divisors of 2.5")


# -- statistics ------------------------------------------------------------
@pytest.mark.parametrize(
    ("request_text", "expected"),
    [
        ("mean of 4, 8, 15, 16, 23, 42", "18"),
        ("mean of 1, 2, 3, 4", "5/2"),
        ("median of 3, 1, 2", "2"),
        ("median of 1, 2, 3, 4", "5/2"),
        ("mode of 1, 2, 2, 3", "2"),
        ("mode of 1, 1, 2, 3, 3", "1, 3"),
        ("variance of 2, 4, 6", "8/3"),
        ("variance of 1, 2, 3, 4", "5/4"),
    ],
)
def test_statistics(engine: MathEngine, request_text: str, expected: str) -> None:
    answer = engine.calculate(request_text).answer
    assert answer == expected or answer.startswith(f"{expected} = ")


def test_standard_deviation_is_the_root_of_the_variance(engine: MathEngine) -> None:
    answer = engine.calculate("standard deviation of 2, 4, 6").answer
    assert answer.startswith("2*sqrt(6)/3 = ")


def test_mode_without_repeats(engine: MathEngine) -> None:
    assert engine.calculate("mode of 1, 2, 3").answer == "No value repeats."


def test_statistics_needs_numbers(engine: MathEngine) -> None:
    with pytest.raises(MathError):
        engine.calculate("mean of x, 2")


# -- matrices --------------------------------------------------------------
@pytest.mark.parametrize(
    ("request_text", "expected"),
    [
        ("determinant of [[1, 2], [3, 4]]", "-2"),
        ("determinant of [[2, 0], [0, 3]]", "6"),
        ("inverse of [[1, 2], [3, 4]]", "[[-2, 1], [3/2, -1/2]]"),
        ("inverse of [[1, 0], [0, 1]]", "[[1, 0], [0, 1]]"),
        ("transpose of [[1, 2], [3, 4]]", "[[1, 3], [2, 4]]"),
        ("rank of [[1, 2], [3, 4]]", "2"),
        ("eigenvalues of [[2, 0], [0, 3]]", "2, 3"),
    ],
)
def test_matrices(engine: MathEngine, request_text: str, expected: str) -> None:
    assert engine.calculate(request_text).answer == expected


def test_singular_matrix_has_no_inverse(engine: MathEngine) -> None:
    with pytest.raises(MathError):
        engine.calculate("inverse of [[1, 2], [2, 4]]")


def test_malformed_matrix_is_refused(engine: MathEngine) -> None:
    with pytest.raises(MathError):
        engine.calculate("determinant of [1, 2")


# -- comparison and approximation -----------------------------------------
def test_comparison_of_exact_and_decimal(engine: MathEngine) -> None:
    assert engine.calculate("compare 2^10 and 1000").answer == "1024 > 1000"
    assert engine.calculate("compare 1/3 and 0.33").answer == "1/3 > 0.33"


def test_comparison_needs_decidable_values(engine: MathEngine) -> None:
    with pytest.raises(MathError):
        engine.calculate("compare x and 2")


def test_approximation_digits(engine: MathEngine) -> None:
    assert engine.calculate("approximate pi to 5 digits").answer == "3.1416"
    assert engine.calculate("approximate sqrt(2) to 12 digits").answer == "1.41421356237"


# -- safety ----------------------------------------------------------------
@pytest.mark.parametrize(
    "payload",
    [
        "__import__('os').system('echo hi')",
        "open('secret.txt')",
        "import os",
        "lambda: 1",
        "9**9**9**9**9",
    ],
)
def test_relations_do_not_open_a_hole(engine: MathEngine, payload: str) -> None:
    with pytest.raises(MathError):
        engine.calculate(payload)


# -- intent routing --------------------------------------------------------
@pytest.mark.parametrize(
    "text",
    [
        "gcd of 12, 18",
        "mean of 4, 8, 15, 16, 23, 42",
        "determinant of [[1, 2], [3, 4]]",
        "is 97 prime",
        "17 mod 5",
        "evaluate 2x + 1 > 2",
        "x > 2",
    ],
)
def test_new_math_phrasings_are_routed_to_math(text: str) -> None:
    assert IntentClassifier().classify(text).intent is Intent.MATH


@pytest.mark.parametrize(
    "text",
    ["what does that mean", "the range of products we sell", "who is the prime minister"],
)
def test_prose_mentioning_math_words_stays_out_of_math(text: str) -> None:
    assert IntentClassifier().classify(text).intent is not Intent.MATH


# -- capability inventory --------------------------------------------------
def test_inventory_matches_the_dispatch_table() -> None:
    assert operations() == {
        "evaluate", "solve", "solve_system", "substitute", "derivative", "integral",
        "limit", "domain", "range", "simplify", "factor", "expand", "gcd", "lcm",
        "divisors", "factorint", "isprime", "mod", "mean", "median", "mode",
        "variance", "stdev", "determinant", "inverse", "eigenvalues", "transpose",
        "rank", "compare", "approximate", "plot",
    }


@pytest.mark.parametrize("capability", CAPABILITIES, ids=lambda item: item.operation)
def test_every_advertised_example_works(
    engine: MathEngine, capability, tmp_path: Path
) -> None:
    if capability.operation == "plot":
        result = engine.plot(capability.example, output_dir=tmp_path)
        assert result.plot_path is not None
        return
    result = engine.calculate(capability.example)
    assert result.answer
    assert result.steps


# -- regressions: ordinary expressions must not hit the size guards ---------
def test_two_separate_powers_are_not_chained_exponents(engine: MathEngine) -> None:
    """`2^10 + 3^5` has two powers side by side, not one nested inside the other."""

    assert engine.calculate("2^10 + 3^5").answer == "1267"


def test_two_symbolic_powers_are_not_refused(engine: MathEngine) -> None:
    result = engine.calculate("x^2 + y^2")
    assert "x" in result.answer and "y" in result.answer


def test_formatting_keeps_names_that_contain_oo(engine: MathEngine) -> None:
    """Only SymPy's infinity `oo` becomes ∞; `floor` must not become `fl∞r`."""

    assert engine.calculate("floor(x)").answer == "floor(x)"


def test_infinity_is_still_formatted_as_the_symbol(engine: MathEngine) -> None:
    assert engine.calculate("oo + 1").answer == "∞"


def test_nested_powers_are_still_refused(engine: MathEngine) -> None:
    """Narrowing the pre-check must not let a real exponent bomb through."""

    with pytest.raises(MathError):
        engine.calculate("2^(9^9)")
    with pytest.raises(MathError):
        engine.calculate("2^(3 + 9^9)")


def test_a_fractional_exponent_is_not_a_chained_exponent(engine: MathEngine) -> None:
    """`1/2` is an unevaluated division, not a power raised to a power."""

    assert engine.calculate("x^(1/2)").answer == "sqrt(x)"
    assert engine.calculate("x^(2/3)").answer == "x^(2/3)"
