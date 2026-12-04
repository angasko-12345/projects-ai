"""The engine registry: discovery, validation and capability lookup.

The registry refuses to hold a descriptor it cannot check. Everything is
deterministic and ordered by engine id, so two runs over the same engines produce
the same listing.
"""

from __future__ import annotations

import re

from core.cognitive.contract import SUPPORTED_MODES, EngineDescriptor, EngineProtocol

__all__ = ["EngineRegistry", "RegistryError", "validate_descriptor"]

_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


class RegistryError(ValueError):
    """A descriptor or a registration that violates the contract."""


def validate_descriptor(descriptor: EngineDescriptor) -> list[str]:
    """Every problem with one descriptor, as plain sentences."""

    problems: list[str] = []
    if not descriptor.id.isidentifier():
        problems.append(f"id {descriptor.id!r} is not an identifier")
    if not _SEMVER.match(descriptor.version):
        problems.append(f"version {descriptor.version!r} is not major.minor.patch")
    if not descriptor.capabilities:
        problems.append("capabilities are empty")
    if len(set(descriptor.capabilities)) != len(descriptor.capabilities):
        problems.append("capabilities contain a duplicate")
    if not descriptor.accepts.strip():
        problems.append("accepts is empty")
    if not descriptor.returns.strip():
        problems.append("returns is empty")
    if not descriptor.modes:
        problems.append("modes are empty")
    for mode in descriptor.modes:
        if mode not in SUPPORTED_MODES:
            problems.append(f"mode {mode!r} is not one of {SUPPORTED_MODES}")
    for name, value in descriptor.limits.items():
        if isinstance(value, (int, float)) and value <= 0:
            problems.append(f"limit {name!r} must be positive")
    return problems


class EngineRegistry:
    """Descriptors plus the handlers that honour them."""

    def __init__(self) -> None:
        self._engines: dict[str, tuple[EngineDescriptor, EngineProtocol]] = {}

    def register(self, engine: EngineProtocol) -> EngineDescriptor:
        descriptor = engine.describe()
        problems = validate_descriptor(descriptor)
        if problems:
            raise RegistryError(f"{descriptor.id}: " + "; ".join(problems))
        if descriptor.id in self._engines:
            raise RegistryError(f"{descriptor.id} is already registered")
        self._engines[descriptor.id] = (descriptor, engine)
        return descriptor

    # -- reads -----------------------------------------------------------
    def ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._engines))

    def descriptors(self) -> tuple[EngineDescriptor, ...]:
        return tuple(self._engines[engine_id][0] for engine_id in self.ids())

    def descriptor(self, engine_id: str) -> EngineDescriptor | None:
        entry = self._engines.get(engine_id)
        return entry[0] if entry else None

    def engine(self, engine_id: str) -> EngineProtocol | None:
        entry = self._engines.get(engine_id)
        return entry[1] if entry else None

    def with_capability(self, capability: str) -> tuple[EngineDescriptor, ...]:
        return tuple(
            descriptor
            for descriptor in self.descriptors()
            if capability in descriptor.capabilities
        )

    def with_mode(self, mode: str) -> tuple[EngineDescriptor, ...]:
        return tuple(
            descriptor for descriptor in self.descriptors() if mode in descriptor.modes
        )

    def describe(self) -> list[dict[str, object]]:
        return [descriptor.to_dict() for descriptor in self.descriptors()]

    def __len__(self) -> int:
        return len(self._engines)
