"""Structure and static call paths.

A call path is reported only when the callee name is defined exactly once in the
analysed repository, so "unique match" is the resolution rule and an ambiguous
name is reported as ambiguous rather than guessed.
"""

from __future__ import annotations

from dataclasses import dataclass

from features.codeintel.symbols import ModuleIndex

__all__ = ["CallEdge", "ModuleStructure", "call_edges", "structure"]


@dataclass(frozen=True, slots=True)
class ModuleStructure:
    relative: str
    package: str
    is_test: bool
    classes: tuple[str, ...] = ()
    functions: tuple[str, ...] = ()
    public_functions: tuple[str, ...] = ()
    docstring: str = ""

    @property
    def definition_count(self) -> int:
        return len(self.classes) + len(self.functions)


@dataclass(frozen=True, slots=True)
class CallEdge:
    caller: str
    callee: str
    name: str


def structure(indexes: tuple[ModuleIndex, ...]) -> tuple[ModuleStructure, ...]:
    rows: list[ModuleStructure] = []
    for index in indexes:
        classes = tuple(
            symbol.name for symbol in index.symbols if symbol.kind == "class"
        )
        functions = tuple(
            symbol.name
            for symbol in index.symbols
            if symbol.kind == "function"
        )
        public = tuple(
            symbol.name
            for symbol in index.symbols
            if symbol.kind == "function" and symbol.is_public
        )
        rows.append(
            ModuleStructure(
                relative=index.relative,
                package=index.package,
                is_test=index.is_test,
                classes=classes,
                functions=functions,
                public_functions=public,
                docstring=index.docstring,
            )
        )
    return tuple(rows)


def call_edges(indexes: tuple[ModuleIndex, ...]) -> tuple[CallEdge, ...]:
    """Static call paths between modules, resolved only on a unique name."""

    definitions: dict[str, list[str]] = {}
    for index in indexes:
        for symbol in index.public_definitions():
            definitions.setdefault(symbol.name, []).append(index.relative)

    edges: set[CallEdge] = set()
    for index in indexes:
        for name in index.call_names:
            owners = definitions.get(name)
            if not owners or len(owners) != 1:
                continue
            callee = owners[0]
            if callee == index.relative:
                continue
            edges.add(CallEdge(caller=index.relative, callee=callee, name=name))
    return tuple(sorted(edges, key=lambda edge: (edge.caller, edge.callee, edge.name)))


def ambiguous_names(indexes: tuple[ModuleIndex, ...]) -> tuple[str, ...]:
    """Public names defined in more than one module: resolution stops here."""

    counts: dict[str, int] = {}
    for index in indexes:
        for symbol in index.public_definitions():
            counts[symbol.name] = counts.get(symbol.name, 0) + 1
    return tuple(sorted(name for name, count in counts.items() if count > 1))
