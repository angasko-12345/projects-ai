"""The architecture and risk report, as deterministic text.

Every line is built from the index. There is no clock, no absolute path, no
environment detail and no random order, so two analyses of the same repository
state produce identical bytes -- which is asserted by a test rather than assumed.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from features.codeintel.heuristics import Finding
from features.codeintel.imports import ImportGraph, cycle_is_real
from features.codeintel.relations import ModuleStructure

__all__ = ["CodeReport", "build_report"]


@dataclass(frozen=True, slots=True)
class CodeReport:
    """One analysis, ready to render."""

    modules: tuple[ModuleStructure, ...] = ()
    cycles: tuple[tuple[str, ...], ...] = ()
    findings: tuple[Finding, ...] = ()
    unresolved: tuple[str, ...] = ()
    errors: tuple[tuple[str, str], ...] = ()
    edges: int = 0
    ambiguous: tuple[str, ...] = ()
    graph_edges: dict[str, tuple[str, ...]] = field(default_factory=dict, repr=False)

    # -- derived views ---------------------------------------------------
    def of_certainty(self, certainty: str) -> tuple[Finding, ...]:
        return tuple(finding for finding in self.findings if finding.certainty == certainty)

    def cycles_verified(self) -> bool:
        """Every reported cycle is a real walk in the import graph."""

        return all(
            cycle_is_real(cycle, self.graph_edges) for cycle in self.cycles
        )

    def counts(self) -> dict[str, int]:
        return {
            "modules": len(self.modules),
            "tests": sum(1 for module in self.modules if module.is_test),
            "definitions": sum(module.definition_count for module in self.modules),
            "import_edges": self.edges,
            "cycles": len(self.cycles),
            "definite_findings": len(self.of_certainty("definite")),
            "heuristic_findings": len(self.of_certainty("heuristic")),
            "unresolved_imports": len(self.unresolved),
            "parse_errors": len(self.errors),
        }

    # -- rendering -------------------------------------------------------
    def render(self) -> str:
        counts = self.counts()
        lines = [
            "# Codebase architecture report",
            "",
            "Read-only analysis of the repository's Python source. "
            "Nothing was imported or executed.",
            "",
            "## Overview",
            "",
            f"- modules analysed: {counts['modules']} ({counts['tests']} under tests/)",
            f"- top-level definitions: {counts['definitions']}",
            f"- in-repository import edges: {counts['import_edges']}",
            f"- import cycles: {counts['cycles']}",
            f"- definite findings: {counts['definite_findings']}",
            f"- heuristic findings: {counts['heuristic_findings']}",
            f"- unresolved in-repository imports: {counts['unresolved_imports']}",
            f"- files that did not parse: {counts['parse_errors']}",
            "",
            "## Import cycles",
            "",
        ]
        if not self.cycles:
            lines.append("None. The dependency graph is acyclic.")
        for index, cycle in enumerate(self.cycles, start=1):
            walk = " -> ".join(cycle) + f" -> {cycle[0]}"
            lines.append(f"{index}. `{walk}`")
        lines.extend(["", "## Definite findings", ""])
        definite = self.of_certainty("definite")
        if not definite:
            lines.append("None.")
        for finding in definite:
            lines.append(f"- **{finding.kind}** ({', '.join(finding.modules)}): {finding.detail}")
        lines.extend(["", "## Heuristic findings", ""])
        lines.append(
            "These are judgements from names and structure, not proofs: "
            "they are listed for a human to confirm."
        )
        lines.append("")
        heuristic = self.of_certainty("heuristic")
        if not heuristic:
            lines.append("None.")
        for finding in heuristic:
            lines.append(f"- **{finding.kind}** ({', '.join(finding.modules)}): {finding.detail}")
        lines.extend(["", "## Most depended-on modules", ""])
        ordered = sorted(
            self.modules,
            key=lambda module: (-module.definition_count, module.relative),
        )[:8]
        for module in ordered:
            lines.append(
                f"- `{module.relative}` - {module.definition_count} definitions"
            )
        lines.extend(["", "## Ambiguous public names", ""])
        lines.append(
            "A name defined in more than one module is not resolved into a call path."
        )
        lines.append("")
        if not self.ambiguous:
            lines.append("None.")
        else:
            lines.append(", ".join(f"`{name}`" for name in self.ambiguous))
        lines.extend(["", "## Unresolved in-repository imports", ""])
        if not self.unresolved:
            lines.append("None.")
        for item in self.unresolved:
            lines.append(f"- `{item}`")
        lines.extend(["", "## Files that did not parse", ""])
        if not self.errors:
            lines.append("None.")
        for relative, error in self.errors:
            lines.append(f"- `{relative}`: {error}")
        lines.append("")
        return "\n".join(lines)

    def as_dict(self) -> dict[str, object]:
        return {
            "counts": self.counts(),
            "cycles": [list(cycle) for cycle in self.cycles],
            "findings": [
                {
                    "kind": finding.kind,
                    "certainty": finding.certainty,
                    "modules": list(finding.modules),
                    "symbols": list(finding.symbols),
                    "detail": finding.detail,
                }
                for finding in self.findings
            ],
            "unresolved": list(self.unresolved),
            "errors": [list(error) for error in self.errors],
            "ambiguous": list(self.ambiguous),
        }

    def fingerprint(self) -> str:
        """A hash of the rendered report: the determinism check in one number."""

        return hashlib.sha256(self.render().encode("utf-8")).hexdigest()


def build_report(
    *,
    modules: tuple[ModuleStructure, ...],
    graph: ImportGraph,
    cycles: tuple[tuple[str, ...], ...],
    findings: tuple[Finding, ...],
    errors: tuple[tuple[str, str], ...] = (),
    ambiguous: tuple[str, ...] = (),
) -> CodeReport:
    return CodeReport(
        modules=tuple(sorted(modules, key=lambda module: module.relative)),
        cycles=cycles,
        findings=findings,
        unresolved=graph.unresolved,
        errors=tuple(sorted(errors)),
        edges=sum(len(targets) for targets in graph.edges.values()),
        ambiguous=ambiguous,
        graph_edges=dict(graph.edges),
    )


def report_json(report: CodeReport) -> str:
    return json.dumps(report.as_dict(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
