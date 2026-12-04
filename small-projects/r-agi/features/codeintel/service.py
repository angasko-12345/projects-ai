"""The Codebase Archaeologist as a service: analyse a repository, write nothing else.

Read-only against the analysed tree. The only writes this service performs are
``report.md`` and ``report.json`` inside ``data/codeintel/``, and it refuses to
write anywhere else even if asked.

The last analysis is kept in memory so the parts of the report that are per-module
(impact and proposed patches) can be asked for by name instead of being computed
only during the run and thrown away.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from features.codeintel.discover import discover
from features.codeintel.heuristics import Finding, find
from features.codeintel.impact import Impact, impact_of
from features.codeintel.imports import ImportGraph, build_graph, find_cycles
from features.codeintel.proposals import proposals_for
from features.codeintel.relations import CallEdge, ambiguous_names, call_edges, structure
from features.codeintel.report import CodeReport, build_report, report_json
from features.codeintel.symbols import ModuleIndex, index_files

__all__ = [
    "Analysis",
    "CodeintelService",
    "OUTPUT_DIRECTORY",
    "matching_modules",
]

OUTPUT_DIRECTORY = Path("data") / "codeintel"


def matching_modules(modules: Iterable[str], query: str) -> tuple[str, ...]:
    """The modules whose path contains ``query``, case-insensitively.

    An empty or blank query matches every module, so clearing the field restores
    the list the picker started with. Matching on the path keeps a search for
    ``core/`` from also listing a module merely named after it.
    """

    ordered = tuple(modules)
    needle = query.strip().lower()
    if not needle:
        return ordered
    return tuple(module for module in ordered if needle in module.lower())


@dataclass(frozen=True, slots=True)
class Analysis:
    """Everything one analysis produced, kept so callers can drill into it."""

    report: CodeReport
    indexes: tuple[ModuleIndex, ...] = ()
    graph: ImportGraph | None = None
    calls: tuple[CallEdge, ...] = ()

    def modules(self) -> tuple[str, ...]:
        return tuple(index.relative for index in self.indexes)

    def findings_for(self, module: str, *, kind: str | None = None) -> tuple[Finding, ...]:
        return tuple(
            finding
            for finding in self.report.findings
            if module in finding.modules and (kind is None or finding.kind == kind)
        )


class CodeintelService:
    """One repository, analysed on demand."""

    def __init__(self, root: str | Path, *, output_directory: str | Path | None = None) -> None:
        self.root = Path(root).resolve()
        self.output_directory = (
            Path(output_directory)
            if output_directory is not None
            else self.root / OUTPUT_DIRECTORY
        )
        self.last: Analysis | None = None

    # -- analysis --------------------------------------------------------
    def analyze(
        self, root: str | Path | None = None, *, include_tests: bool = True
    ) -> CodeReport:
        target = Path(root).resolve() if root is not None else self.root
        discovery = discover(target, include_tests=include_tests)
        indexes = index_files(discovery.modules)
        graph = build_graph(indexes)
        report = build_report(
            modules=structure(indexes),
            graph=graph,
            cycles=find_cycles(graph.edges),
            findings=find(indexes, graph),
            errors=tuple(
                (index.relative, index.error) for index in indexes if index.error
            ),
            ambiguous=ambiguous_names(indexes),
        )
        self.last = Analysis(
            report=report,
            indexes=indexes,
            graph=graph,
            calls=call_edges(indexes),
        )
        return report

    def ensure(self) -> Analysis:
        """Analyse once and reuse it, for callers that ask per turn.

        The chat path uses this so a request for patch text does not re-parse the
        repository every time. The Code page calls :meth:`analyze` directly, which
        is what makes its button a fresh look rather than a cached one.
        """

        if self.last is None:
            self.analyze()
        analysis = self.last
        assert analysis is not None  # analyze() always sets it
        return analysis

    # -- per-module views ------------------------------------------------
    def _require_analysis(self) -> Analysis:
        if self.last is None:
            raise ValueError("nothing has been analysed yet")
        return self.last

    def impact(self, module: str) -> Impact:
        """Who imports this module, directly and through other modules."""

        analysis = self._require_analysis()
        assert analysis.graph is not None
        return impact_of(module, analysis.graph, analysis.calls)

    def proposals(self, module: str | None = None, *, limit: int = 3) -> tuple[str, ...]:
        """Patch text for the dead-code candidates, and for nothing else.

        A duplicate body or a missing test needs a decision rather than a
        deletion, so those findings deliberately produce no patch here.
        """

        analysis = self._require_analysis()
        findings = tuple(
            finding
            for finding in analysis.report.findings
            if finding.kind == "dead_code_candidate"
            and (module is None or module in finding.modules)
        )
        return proposals_for(findings, analysis.indexes, limit=limit)

    # -- the only writes -------------------------------------------------
    def save(self, report: CodeReport) -> tuple[Path, Path]:
        """Write the report pair, and refuse any destination outside ``data/codeintel``."""

        directory = self.output_directory.resolve()
        if OUTPUT_DIRECTORY.as_posix() not in directory.as_posix():
            raise ValueError(
                f"refusing to write outside {OUTPUT_DIRECTORY.as_posix()}: {directory}"
            )
        directory.mkdir(parents=True, exist_ok=True)
        markdown = directory / "report.md"
        structured = directory / "report.json"
        markdown.write_text(report.render(), encoding="utf-8", newline="\n")
        structured.write_text(report_json(report), encoding="utf-8", newline="\n")
        return markdown, structured
