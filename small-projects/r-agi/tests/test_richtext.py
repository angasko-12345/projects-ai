"""Tests for the small Markdown renderer used by chat bubbles."""

from __future__ import annotations

from design import tokens
from design.richtext import render_markdown_lite, strip_markdown


def test_multiplication_is_not_italicised() -> None:
    rendered = render_markdown_lite("Derivative: 3*x^2 + 2*x", tokens.DARK)
    assert "<i>" not in rendered
    assert "3*x^2" in rendered
    assert "2*x" in rendered


def test_whitespace_delimited_italics_still_work() -> None:
    rendered = render_markdown_lite("A *gentle* nudge.", tokens.DARK)
    assert "<i>gentle</i>" in rendered


def test_bold_code_and_newlines() -> None:
    rendered = render_markdown_lite("**Answer**\n```\n2+2\n```\nDone", tokens.DARK)
    assert "<b>Answer</b>" in rendered
    assert "2+2" in rendered
    assert "<br/>" in rendered


def test_strip_markdown_keeps_math_operators() -> None:
    assert strip_markdown("**Answer**\n\n`3*x^2`") == "Answer\n\n3*x^2"

