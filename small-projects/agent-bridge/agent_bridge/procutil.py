"""Bounded subprocess helper shared by compat probes.

Only the compat probe/verify paths use this helper initially; other
subprocess callers (gitctx, launcher, tunnel) keep their own runners.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from typing import Any


def run_bounded(
    args: list[str],
    *,
    timeout: float,
    input_text: str | None = None,
    run_fn: Callable[..., Any] | None = None,
) -> Any:
    """Run ``args`` capturing text output, bounded by ``timeout`` seconds.

    Injected-runner protocols (both pre-existing compat conventions):

    - ``input_text`` given: ``run_fn(args, input_text, timeout)`` positional.
    - otherwise: ``run_fn(args, capture_output=True, text=True,
      timeout=timeout, shell=False)`` keyword style.

    With no runner, the matching ``subprocess.run`` call is made. Runner
    and subprocess exceptions propagate unchanged; callers keep their own
    failure handling.
    """
    if run_fn is not None:
        if input_text is not None:
            return run_fn(args, input_text, timeout)
        return run_fn(
            args, capture_output=True, text=True, timeout=timeout, shell=False
        )
    if input_text is not None:
        return subprocess.run(
            args,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
        )
    return subprocess.run(
        args, capture_output=True, text=True, timeout=timeout, shell=False
    )


__all__ = ["run_bounded"]
