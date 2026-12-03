"""Per-turn stage timing.

One turn has visible stages: classify, dispatch (one route runs), persist. The
timer records how long each took and stores the numbers in
``AssistantReply.meta["timings"]`` as a diagnostic.

Two rules keep this honest:

* timings are **diagnostic only**. No unit test asserts a duration, and no
  behaviour reads these numbers. Latency lives in ``evaluation.benchmark``;
* an injected clock makes the arithmetic testable without waiting on a real one.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

__all__ = ["TurnTimer"]


class TurnTimer:
    """Measure the stages of one turn, in insertion order."""

    __slots__ = ("_clock", "_marks", "_start")

    def __init__(self, clock: Callable[[], float] = time.perf_counter) -> None:
        self._clock = clock
        self._start = clock()
        self._marks: list[tuple[str, float]] = []

    def mark(self, name: str) -> None:
        """Close the current stage and open ``name``."""

        self._marks.append((name, self._clock()))

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        yield
        self.mark(name)

    def timings(self) -> dict[str, float]:
        """Milliseconds per stage, plus ``total`` for the whole turn."""

        cursor = self._start
        measured: dict[str, float] = {}
        for name, at in self._marks:
            measured[name] = round((at - cursor) * 1000.0, 3)
            cursor = at
        measured["total"] = round((self._clock() - self._start) * 1000.0, 3)
        return measured

    @property
    def stages(self) -> tuple[str, ...]:
        return tuple(name for name, _at in self._marks)
