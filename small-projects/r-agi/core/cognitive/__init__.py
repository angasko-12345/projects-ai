"""The cognitive scaffold (U11 groundwork): descriptors, registry, council, coordinator.

Orchestration only. It selects engines that declare a capability, runs them
bounded, and reports disagreement instead of voting on it. No engine here learns,
adapts or plans.
"""

from __future__ import annotations

from core.cognitive.contract import EngineDescriptor, EngineOutcome, EngineProtocol
from core.cognitive.coordinator import (
    Coordinator,
    CoordinationRequest,
    CoordinationResult,
    build_registry,
)
from core.cognitive.council import Council, CouncilVerdict, Disagreement
from core.cognitive.registry import EngineRegistry, RegistryError, validate_descriptor

__all__ = [
    "Coordinator",
    "CoordinationRequest",
    "CoordinationResult",
    "Council",
    "CouncilVerdict",
    "Disagreement",
    "EngineDescriptor",
    "EngineOutcome",
    "EngineProtocol",
    "EngineRegistry",
    "RegistryError",
    "build_registry",
    "validate_descriptor",
]
