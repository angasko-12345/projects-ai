"""The in-repository import graph and its cycles.

Only edges between modules that are actually in the analysed set are recorded;
an import of the standard library is not an edge and not a finding. Every cycle
this module reports is a walk over ``edges``, so a report can be checked by
re-walking it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from features.codeintel.symbols import ModuleIndex

__all__ = ["ImportGraph", "build_graph", "find_cycles"]


@dataclass(frozen=True, slots=True)
class ImportGraph:
    """Adjacency of in-repo imports, both directions."""

    edges: dict[str, tuple[str, ...]] = field(default_factory=dict)
    imported_by: dict[str, tuple[str, ...]] = field(default_factory=dict)
    unresolved: tuple[str, ...] = ()

    def nodes(self) -> tuple[str, ...]:
        return tuple(sorted(self.edges))

    def dependencies(self, module: str) -> tuple[str, ...]:
        return self.edges.get(module, ())

    def dependents(self, module: str) -> tuple[str, ...]:
        return self.imported_by.get(module, ())


def _resolve(candidate: str, packages: dict[str, str]) -> str | None:
    """Map an imported dotted name onto the module that actually provides it."""

    name = candidate
    while name:
        if name in packages:
            return packages[name]
        if "." not in name:
            return None
        name = name.rsplit(".", 1)[0]
    return None


def build_graph(indexes: tuple[ModuleIndex, ...]) -> ImportGraph:
    packages = {index.package: index.relative for index in indexes if index.package}
    edges: dict[str, set[str]] = {index.relative: set() for index in indexes}
    unresolved: set[str] = set()
    for index in indexes:
        for candidate in index.imports:
            if candidate.startswith("."):
                continue
            target = _resolve(candidate, packages)
            if target is None:
                if candidate.split(".")[0] in {pkg.split(".")[0] for pkg in packages}:
                    unresolved.add(f"{index.relative} -> {candidate}")
                continue
            if target != index.relative:
                edges[index.relative].add(target)
    reverse: dict[str, set[str]] = {index.relative: set() for index in indexes}
    for source, targets in edges.items():
        for target in targets:
            reverse[target].add(source)
    return ImportGraph(
        edges={key: tuple(sorted(value)) for key, value in sorted(edges.items())},
        imported_by={key: tuple(sorted(value)) for key, value in sorted(reverse.items())},
        unresolved=tuple(sorted(unresolved)),
    )


def find_cycles(edges: dict[str, tuple[str, ...]]) -> tuple[tuple[str, ...], ...]:
    """Every elementary cycle, canonicalised, deduplicated and sorted.

    Depth-first search with an explicit path, which is what makes the reported
    cycle a real walk rather than a guess from strongly-connected components.
    """

    found: set[tuple[str, ...]] = set()

    def walk(node: str, path: list[str], on_path: set[str]) -> None:
        for neighbour in edges.get(node, ()):
            if neighbour in on_path:
                loop = path[path.index(neighbour) :]
                if len(loop) > 1:
                    smallest = min(range(len(loop)), key=loop.__getitem__)
                    rotated = loop[smallest:] + loop[:smallest]
                    found.add(tuple(rotated))
                continue
            path.append(neighbour)
            on_path.add(neighbour)
            walk(neighbour, path, on_path)
            on_path.discard(neighbour)
            path.pop()

    for start in sorted(edges):
        walk(start, [start], {start})
    return tuple(sorted(found))


def cycle_is_real(cycle: tuple[str, ...], edges: dict[str, tuple[str, ...]]) -> bool:
    """True when every consecutive pair in the cycle is an edge."""

    if len(cycle) < 2:
        return False
    for index, node in enumerate(cycle):
        neighbour = cycle[(index + 1) % len(cycle)]
        if neighbour not in edges.get(node, ()):
            return False
    return True
