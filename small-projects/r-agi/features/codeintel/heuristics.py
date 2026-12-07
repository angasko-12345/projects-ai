"""Heuristics, each labelled as such.

A duplicate body is a fact about the source. "This function is dead", "this
module has no test" are judgements from names, so they are marked heuristic and
never presented as certainties. The report keeps the two apart.
"""

from __future__ import annotations

from dataclasses import dataclass

from features.codeintel.imports import ImportGraph
from features.codeintel.symbols import MIN_DUPLICATE_STATEMENTS, ModuleIndex

__all__ = ["Finding", "find", "missing_tests"]

#: Re-exported so callers do not have to reach into ``symbols`` for it.
_DUPLICATE_FLOOR = MIN_DUPLICATE_STATEMENTS


@dataclass(frozen=True, slots=True)
class Finding:
    """One observation about the repository."""

    kind: str
    certainty: str
    detail: str
    modules: tuple[str, ...] = ()
    symbols: tuple[str, ...] = ()


def duplicate_bodies(indexes: tuple[ModuleIndex, ...]) -> tuple[Finding, ...]:
    groups: dict[str, list[str]] = {}
    for index in indexes:
        for qualified, digest, statements in index.digests:
            if statements < _DUPLICATE_FLOOR:
                continue
            groups.setdefault(digest, []).append(qualified)
    findings: list[Finding] = []
    for digest, members in sorted(groups.items()):
        if len(members) < 2 or not digest:
            continue
        modules = tuple(sorted({member.split(":", 1)[0] for member in members}))
        findings.append(
            Finding(
                kind="duplicate_body",
                certainty="definite",
                detail=(
                    "identical normalised body in "
                    f"{len(members)} definitions: " + ", ".join(sorted(members))
                ),
                modules=modules,
                symbols=tuple(sorted(member.split(":", 1)[1] for member in members)),
            )
        )
    return tuple(findings)


def _referenced_elsewhere(name: str, module: str, indexes: tuple[ModuleIndex, ...]) -> bool:
    for other in indexes:
        if other.relative == module:
            continue
        if name in other.referenced_names or name in other.call_names:
            return True
        if any(imported.endswith(f".{name}") for imported in other.imports):
            return True
    return False


def dead_code_candidates(indexes: tuple[ModuleIndex, ...]) -> tuple[Finding, ...]:
    """Public definitions no other module names. Heuristic, never a deletion order."""

    findings: list[Finding] = []
    for index in indexes:
        if index.is_test:
            continue
        unused = [
            symbol.name
            for symbol in index.public_definitions()
            if not _referenced_elsewhere(symbol.name, index.relative, indexes)
        ]
        if not unused:
            continue
        findings.append(
            Finding(
                kind="dead_code_candidate",
                certainty="heuristic",
                detail=(
                    "no other module names these definitions (entry points, plugins "
                    "and dynamically dispatched names look the same): "
                    + ", ".join(sorted(unused))
                ),
                modules=(index.relative,),
                symbols=tuple(sorted(unused)),
            )
        )
    return tuple(findings)


def missing_tests(
    indexes: tuple[ModuleIndex, ...], graph: ImportGraph
) -> tuple[Finding, ...]:
    """Source modules that no test module imports, by the real import graph."""

    tests = [index for index in indexes if index.is_test]
    covered: set[str] = set()
    for test in tests:
        covered.update(graph.dependencies(test.relative))
        for name in test.imports:
            covered.add(name)
            covered.add(name.replace(".", "/") + ".py")
    findings: list[Finding] = []
    for index in indexes:
        if index.is_test or index.relative.endswith("__init__.py"):
            continue
        if index.relative in covered or index.package in covered:
            continue
        findings.append(
            Finding(
                kind="missing_test",
                certainty="heuristic",
                detail=(
                    "no test module imports this file; tests that exercise it "
                    "indirectly through another module are not visible here"
                ),
                modules=(index.relative,),
            )
        )
    return tuple(findings)


def find(
    indexes: tuple[ModuleIndex, ...], graph: ImportGraph
) -> tuple[Finding, ...]:
    """Every heuristic finding, in a stable order."""

    findings = [
        *duplicate_bodies(indexes),
        *dead_code_candidates(indexes),
        *missing_tests(indexes, graph),
    ]
    return tuple(sorted(findings, key=lambda finding: (finding.kind, finding.modules, finding.detail)))
