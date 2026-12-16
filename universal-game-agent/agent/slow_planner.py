"""Tier 1 slow planner: propose, validate, retry, fall back.

Game-agnostic by construction. A ``planner`` extracts candidate tokens
from an observation, an ``encoder`` turns the chosen token into the
bridge's action type, and an optional ``MoveModel`` proposes tokens. The
agent imports no browser, no game and no Playwright; chess wiring lives in
``agent.chess_planner``.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeVar, runtime_checkable

ObsT = TypeVar("ObsT")
ActT = TypeVar("ActT")


class TerminalStateError(RuntimeError):
    """There is no candidate action left for this observation."""


class MoveModelError(RuntimeError):
    """A move model failed in a way the planner may recover from.

    ``reason`` is a short machine-readable category (``timeout``,
    ``HTTP 429``, ``empty-length``, ``parse-fail``, ...) that the planner
    copies into its trace so a fallback is never silent.
    """

    def __init__(self, message: str = "", reason: str = "model-error"):
        super().__init__(message)
        self.reason = str(reason) or "model-error"


def softmax_choice(
    values: Sequence[float],
    *,
    temperature: float = 0.5,
    rng: random.Random | None = None,
) -> int:
    """Sample one index with probability proportional to ``exp(value / temperature)``.

    A non-positive or non-finite ``temperature`` degrades to greedy argmax.
    Equal values always share probability mass, so this is the randomized
    tie-break used wherever a deterministic first-in-list pick used to win.
    """
    items = [float(value) for value in values]
    if not items:
        raise ValueError("values must be non-empty")
    pick = rng if rng is not None else random
    if not math.isfinite(float(temperature)) or float(temperature) <= 0:
        return max(range(len(items)), key=lambda index: items[index])
    positive_inf = [index for index, value in enumerate(items) if value == math.inf]
    if positive_inf:
        # +inf dominates every finite score; exp() would overflow, so sample
        # uniformly among the infinite entries instead.
        return positive_inf[pick.randrange(len(positive_inf))]
    finite = [value for value in items if math.isfinite(value)]
    if not finite:
        return pick.randrange(len(items))
    peak = max(finite)
    weights = [
        math.exp((value - peak) / float(temperature)) if math.isfinite(value) else 0.0
        for value in items
    ]
    total = math.fsum(weights)
    if total <= 0.0:
        return pick.randrange(len(items))
    draw = pick.random() * total
    cumulative = 0.0
    for index, weight in enumerate(weights):
        cumulative += weight
        if draw <= cumulative:
            return index
    return len(items) - 1


@dataclass(frozen=True)
class PlanContext:
    """Everything a model or fallback needs to choose one token."""

    candidates: tuple[str, ...]
    prompt: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        candidates = tuple(self.candidates)
        for token in candidates:
            if not isinstance(token, str) or not token:
                raise ValueError(f"candidates must be non-empty strings, got {token!r}")
        object.__setattr__(self, "candidates", candidates)
        if not isinstance(self.prompt, str):
            raise ValueError(f"prompt must be a string, got {type(self.prompt)}")
        if not isinstance(self.metadata, Mapping):
            raise ValueError(f"metadata must be a mapping, got {type(self.metadata)}")


@runtime_checkable
class MoveModel(Protocol):
    """A slow proposer (LLM, search, oracle) the planner may consult."""

    def propose(self, prompt: str, candidates: tuple[str, ...], attempt: int) -> str | None:
        """Return one candidate token, or None to give up on this attempt."""


@dataclass(frozen=True)
class PlanTrace:
    """What the last ``act`` call did; read by tests and the CLI."""

    source: str  # "model" | "fallback"
    token: str
    model_calls: int = 0
    rejected: tuple[str, ...] = ()
    fallback_reason: str | None = None  # why the model path gave up, when source == "fallback"


class SlowPlannerAgent:
    """One decision per ``act``: model first, bounded retries, then fallback."""

    def __init__(
        self,
        *,
        planner: Callable[[ObsT], PlanContext],
        encoder: Callable[[ObsT, str], ActT],
        model: MoveModel | None = None,
        fallback: Callable[[PlanContext, random.Random], str] | None = None,
        validator: Callable[[PlanContext, str], bool] | None = None,
        max_retries: int = 2,
        seed: int | None = None,
    ):
        if not callable(planner):
            raise ValueError("planner must be callable")
        if not callable(encoder):
            raise ValueError("encoder must be callable")
        if model is not None and not callable(getattr(model, "propose", None)):
            raise ValueError("model must expose propose(prompt, candidates, attempt)")
        if fallback is not None and not callable(fallback):
            raise ValueError("fallback must be callable or None")
        if validator is not None and not callable(validator):
            raise ValueError("validator must be callable or None")
        if isinstance(max_retries, bool) or not isinstance(max_retries, int) or max_retries < 0:
            raise ValueError(f"max_retries must be a non-negative int, got {max_retries!r}")
        if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
            raise ValueError(f"seed must be an int or None, got {seed!r}")
        self._planner = planner
        self._encoder = encoder
        self._model = model
        self._fallback = fallback
        self._validator = validator
        self.max_retries = max_retries
        self.seed = seed
        self._rng = random.Random(seed)
        self.last_trace: PlanTrace | None = None
        self.last_model_reason: str | None = None

    def reset(self) -> None:
        self._rng = random.Random(self.seed)
        self.last_trace = None
        self.last_model_reason = None

    def _accept(self, context: PlanContext, token: str) -> bool:
        if token not in context.candidates:
            return False
        return self._validator is None or bool(self._validator(context, token))

    def act(self, obs: ObsT) -> ActT:
        context = self._planner(obs)
        if not isinstance(context, PlanContext):
            raise TypeError(f"planner must return PlanContext, got {type(context)}")
        if not context.candidates:
            raise TerminalStateError("no candidate action for this observation")

        rejected: list[str] = []
        model_calls = 0
        self.last_model_reason = None
        if self._model is not None:
            for attempt in range(self.max_retries + 1):
                model_calls += 1
                try:
                    propose_context = getattr(self._model, "propose_context", None)
                    if callable(propose_context):
                        proposal = propose_context(context, attempt)
                    else:
                        proposal = self._model.propose(context.prompt, context.candidates, attempt)
                except MoveModelError as exc:
                    self.last_model_reason = getattr(exc, "reason", "model-error")
                    proposal = None
                if proposal is None:
                    if self.last_model_reason is None:
                        self.last_model_reason = "no-proposal"
                    continue
                token = str(proposal).strip()
                if self._accept(context, token):
                    try:
                        encoded = self._encoder(obs, token)
                    except ValueError:
                        rejected.append(token)
                        continue
                    self.last_trace = PlanTrace("model", token, model_calls, tuple(rejected))
                    return encoded
                rejected.append(token)

        if self._fallback is None:
            raise TerminalStateError("no model move accepted and no fallback configured")
        token = self._fallback(context, self._rng)
        if token not in context.candidates:
            raise ValueError(f"fallback proposed {token!r}, which is not a candidate")
        reason = self.last_model_reason or ("no-model" if self._model is None else "no-proposal")
        self.last_trace = PlanTrace(
            "fallback", token, model_calls, tuple(rejected), fallback_reason=reason
        )
        return self._encoder(obs, token)
