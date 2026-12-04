"""Deterministic reasoning over typed premises (U6).

Public surface: :class:`ReasoningEngine` answers a small set of question shapes
by derivation, and every answer carries the rule and the premises that produced
it. Nothing in this package imports Qt, the network or the interface.
"""

from __future__ import annotations

from engines.reasoning.engine import Reasoner
from engines.reasoning.explain import describe_derivation, trace_steps
from engines.reasoning.model import Derivation, NumericOrderRule, Rule, TypedFact
from engines.reasoning.query import ReasoningAnswer, ReasoningEngine
from engines.reasoning.store import FactStore
from engines.reasoning.unify import substitute, unify

__all__ = [
    "Derivation",
    "FactStore",
    "NumericOrderRule",
    "Reasoner",
    "ReasoningAnswer",
    "ReasoningEngine",
    "Rule",
    "TypedFact",
    "describe_derivation",
    "substitute",
    "trace_steps",
    "unify",
]
