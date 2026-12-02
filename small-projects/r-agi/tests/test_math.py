"""Tests for the SymPy-backed mathematics engine."""

from __future__ import annotations

from pathlib import Path

import pytest

from engines.mathematics import MathEngine, MathError


@pytest.fixture(scope="module")
def engine() -> MathEngine:
    return MathEngine()


@pytest.mark.parametrize(
    ("request_text", "expected"),
    [
        ("2+2", "4"),
        ("what is 10 - 3", "7"),
        ("6*7", "42"),
        ("10 / 4", "5/2"),
        ("2^10", "1024"),
        ("sqrt(16)", "4"),
        ("cbrt(27)", "3"),
        ("5!", "120"),
        ("sin(pi/2)", "1"),
        ("cos(0)", "1"),
        ("log(100, 10)", "2"),
        ("ln(E)", "1"),
        ("1/3 + 1/6", "1/2"),
        ("20% of 50", "10"),
        ("-3^2", "-9"),
    ],
)
def test_evaluates(engine: MathEngine, request_text: str, expected: str) -> None:
    result = engine.calculate(request_text)
    # Exact rational answers also show a decimal form, e.g. "1/2 = 0.5".
    assert result.answer == expected or result.answer.startswith(f"{expected} = ")
    assert result.steps


def test_irrational_answer_includes_decimal(engine: MathEngine) -> None:
    result = engine.calculate("sqrt(2)")
    assert "sqrt(2)" in result.answer
    assert "1.414" in result.answer


def test_solves_linear_equation(engine: MathEngine) -> None:
    result = engine.calculate("solve 2x + 3 = 7 for x")
    assert result.answer == "x = 2"
    assert any(step.title == "Check" for step in result.steps)


def test_solves_quadratic(engine: MathEngine) -> None:
    result = engine.calculate("solve x^2 - 4 = 0")
    assert "x = -2" in result.answer
    assert "x = 2" in result.answer


def test_constant_equations(engine: MathEngine) -> None:
    assert "true" in engine.calculate("2 + 2 = 4").answer.lower()
    assert "false" in engine.calculate("2 + 2 = 5").answer.lower()


def test_derivative(engine: MathEngine) -> None:
    result = engine.calculate("derivative of x^3 + 2x")
    assert result.kind == "derivative"
    assert result.answer.replace(" ", "") == "3*x^2+2"
    assert any("Power rule" in step.title for step in result.steps)


def test_integral(engine: MathEngine) -> None:
    result = engine.calculate("integrate x^2 dx")
    assert result.kind == "integral"
    assert result.answer.replace(" ", "") == "x^3/3+C"


def test_simplify_factor_expand(engine: MathEngine) -> None:
    simplified = engine.calculate("simplify (x^2 - 1)/(x - 1)")
    assert simplified.answer.replace(" ", "") == "x+1"

    factored = engine.calculate("factor x^2 - 1")
    assert factored.answer.replace(" ", "") == "(x-1)*(x+1)"

    expanded = engine.calculate("expand (x + 1)^2")
    assert expanded.answer.replace(" ", "") == "x^2+2*x+1"


def test_plot_writes_png(engine: MathEngine, tmp_path: Path) -> None:
    result = engine.plot("plot sin(x) from -6 to 6", output_dir=tmp_path, theme="dark")
    assert result.kind == "plot"
    assert result.plot_path is not None
    path = Path(result.plot_path)
    assert path.exists()
    assert path.read_bytes().startswith(b"\x89PNG")
    assert path.stat().st_size > 2000


def test_plot_rejects_multiple_variables(engine: MathEngine, tmp_path: Path) -> None:
    with pytest.raises(MathError):
        engine.plot("plot x*y", output_dir=tmp_path)


@pytest.mark.parametrize(
    "payload",
    [
        "__import__('os').system('echo hi')",
        "open('secret.txt')",
        "lambda: 1",
        "import os",
        "x = [1, 2, 3]",
        "exec('print(1)')",
        "9**9**9**9**9",
    ],
)
def test_rejects_unsafe_or_excessive_input(engine: MathEngine, payload: str) -> None:
    with pytest.raises(MathError):
        engine.calculate(payload)


def test_empty_request_raises(engine: MathEngine) -> None:
    with pytest.raises(MathError):
        engine.calculate("solve")
