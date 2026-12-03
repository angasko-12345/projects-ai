"""Tests for the turn timer (P1).

Timings are diagnostics, so the arithmetic is checked against an injected clock
and never against the wall clock (plan §7.6: no test reads a duration).
"""

from __future__ import annotations

from core.pipeline import TurnTimer


def test_timer_measures_each_stage_with_an_injected_clock() -> None:
    ticks = iter([0.0, 0.010, 0.035, 0.040])
    timer = TurnTimer(clock=lambda: next(ticks))

    timer.mark("classify")
    timer.mark("dispatch")
    timings = timer.timings()

    assert list(timings) == ["classify", "dispatch", "total"]
    assert timings["classify"] == 10.0
    assert timings["dispatch"] == 25.0
    assert timings["total"] == 40.0


def test_timer_records_stage_names_in_order() -> None:
    timer = TurnTimer(clock=lambda: 0.0)
    timer.mark("classify")
    with timer.stage("persist"):
        pass
    assert timer.stages == ("classify", "persist")


def test_a_fresh_timer_reports_only_the_total() -> None:
    timer = TurnTimer(clock=lambda: 0.0)
    assert timer.timings() == {"total": 0.0}
