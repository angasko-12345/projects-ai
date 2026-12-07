"""Tests for the engine-failure mapping (P1)."""

from __future__ import annotations

from core.errors import FAILURES, DomainFailure, classify, failure_reply
from core.memory import MemoryError
from engines.mathematics import MathError
from features.documents import DocumentError


def test_known_engine_failures_map_to_their_labels() -> None:
    assert classify(MathError("bad input")) == DomainFailure("Mathematics")
    assert classify(MemoryError("cannot save")) == DomainFailure("Memory")
    assert classify(DocumentError("cannot read")) == DomainFailure("Documents")


def test_an_unexpected_failure_is_not_classified() -> None:
    assert classify(RuntimeError("boom")) is None
    assert classify(ValueError("plain")) is None


def test_failure_reply_formats_the_label_and_the_detail() -> None:
    reply = failure_reply(MathError("that is not an expression"))
    assert reply is not None
    assert reply.text == "**Mathematics**\n\nthat is not an expression"
    assert reply.kind == "error"


def test_failure_reply_ignores_unexpected_errors() -> None:
    assert failure_reply(RuntimeError("boom")) is None


def test_every_registered_failure_is_a_real_exception_type() -> None:
    for error_type, failure in FAILURES:
        assert issubclass(error_type, BaseException)
        assert failure.label
