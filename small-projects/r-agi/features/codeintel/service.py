"""The Codebase Archaeologist as a service: analyse a repository, write nothing else.

Read-only against the analysed tree. The only writes this service performs are
``report.md`` and ``report.json`` inside ``data/codeintel/``, and it refuses to
write anywhere else even if asked.
"""

from __future__ import annotations

from pathlib import Path

from features.codeintel.discover import discover
from features.codeintel.heuristics import find
from features.codeintel.imports import build_graph, find_cycles
from features.codeintel.relations import ambiguous_names, call_edges, structure
from features.codeintel.report import CodeReport, build_report, report_json
from features.codeintel.symbols import index_files

__all__ = ["CodeintelService", "OUTPUT_DIRECTORY"]

OUTPUT_DIRECTORY = Path("data") / "codeintel"


class CodeintelService:
    """One repository, analysed on demand."""

    def __init__(self, root: str | Path, *, output_directory: str | Path | None = None) -> None:
        self.root = Path(root).resolve()
        self.output_directory = (
            Path(output_directory)
            if output_directory is not None
            else self.root / OUTPUT_DIRECTORY
        )

    # -- analysis --------------------------------------------------------
    def analyze(self, root: str | Path | None = None, *, include_tests: bool = True) -> CodeReport:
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
        self._last_calls = call_edges(indexes)
        return report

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
