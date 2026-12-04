"""What a change to one module can reach.

Impact is the reverse closure of the import graph plus static call paths. It is
reported as a list, not a score: "these modules import this one" is checkable,
and a numeric blast radius invites trusting a number that was never measured.
"""

from __future__ import annotations

from dataclasses import dataclass

from features.codeintel.imports import ImportGraph
from features.codeintel.relations import CallEdge

__all__ = ["Impact", "impact_of"]


@dataclass(frozen=True, slots=True)
class Impact:
    module: str
    importers: tuple[str, ...] = ()
    transitive_importers: tuple[str, ...] = ()
    callers: tuple[str, ...] = ()

    @property
    def reach(self) -> int:
        return len(self.transitive_importers) + len(self.callers)


def impact_of(
    module: str,
    graph: ImportGraph,
    calls: tuple[CallEdge, ...] = (),
    *,
    limit: int = 200,
) -> Impact:
    """Every module that would have to be re-checked if ``module`` changed."""

    direct = graph.dependents(module)
    seen: set[str] = set()
    frontier = list(direct)
    while frontier and len(seen) < limit:
        current = frontier.pop(0)
        if current in seen or current == module:
            continue
        seen.add(current)
        frontier.extend(graph.dependents(current))
    callers = tuple(
        sorted({edge.caller for edge in calls if edge.callee == module} - seen - {module})
    )
    return Impact(
        module=module,
        importers=tuple(sorted(direct)),
        transitive_importers=tuple(sorted(seen - set(direct))),
        callers=callers,
    )
