"""Code page: read-only analysis of this project's Python source.

Everything shown here is produced by :mod:`features.codeintel`. The page itself
holds no findings: it runs the analyser, shows the report text it returned and
the counts it measured, so what the screen says is what the analysis said.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QLabel, QPlainTextEdit, QVBoxLayout, QWidget

import config
from design import tokens
from design.components import Badge, Card, PageHeader, PrimaryButton
from features.codeintel import CodeintelService
from features.codeintel.report import CodeReport

__all__ = ["CodePage"]


def _project_root() -> Path:
    return Path(config.__file__).resolve().parent


class CodePage(QWidget):
    """Architecture and risk report for the repository this app runs from."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        root: Path | None = None,
        service: CodeintelService | None = None,
    ) -> None:
        super().__init__(parent)
        self.service = service or CodeintelService(root or _project_root())
        self.report: CodeReport | None = None

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(
            tokens.SPACING["4xl"],
            tokens.SPACING["3xl"],
            tokens.SPACING["4xl"],
            tokens.SPACING["3xl"],
        )
        root_layout.setSpacing(tokens.SPACING["xl"])

        header = PageHeader(
            "Code",
            "A read-only analysis of this project's Python source: symbols, the "
            "import graph, its cycles, and findings marked definite or heuristic. "
            "The analyser never imports or executes the code it reads, and it "
            "writes only its own report under data/codeintel.",
            self,
        )
        self.module_badge = Badge("not analysed", header, tone="neutral")
        header.add_action(self.module_badge)
        root_layout.addWidget(header)

        controls = Card(self, padding="lg", spacing="md")
        row = QLabel(
            f"Repository: {self._label_for_root()}",
            controls,
        )
        row.setObjectName("MutedLabel")
        controls.add(row)

        self.analyse_button = PrimaryButton("Analyse this repository", controls)
        self.analyse_button.clicked.connect(self.analyse)
        controls.add(self.analyse_button)

        self.status = QLabel(
            "Nothing has been analysed yet. The analysis reads files only; it "
            "never runs them.",
            controls,
        )
        self.status.setObjectName("HintLabel")
        self.status.setWordWrap(True)
        controls.add(self.status)
        root_layout.addWidget(controls)

        report_card = Card(self, padding="lg", spacing="md")
        self.output = QPlainTextEdit(report_card)
        self.output.setObjectName("CodeReport")
        self.output.setReadOnly(True)
        self.output.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.output.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.output.setPlainText(
            "Press \u201cAnalyse this repository\u201d to build the report."
        )
        report_card.add(self.output, 1)
        root_layout.addWidget(report_card, 1)

    # -- behaviour --------------------------------------------------------
    def _label_for_root(self) -> str:
        try:
            return self.service.root.relative_to(_project_root()).as_posix() or "."
        except ValueError:  # pragma: no cover - a different repository
            return "(another repository)"

    def analyse(self) -> None:
        """Run the analysis, show its report and write it under data/codeintel."""

        self.analyse_button.setEnabled(False)
        self.status.setText("Analysing\u2026")
        try:
            report = self.service.analyze()
        except (OSError, ValueError) as error:
            self.status.setText(f"Analysis failed: {error}")
            self.analyse_button.setEnabled(True)
            return
        self.report = report
        counts = report.counts()
        self.module_badge.setText(f"{counts['modules']} modules")
        self.output.setPlainText(report.render())
        try:
            markdown, _structured = self.service.save(report)
        except (OSError, ValueError) as error:
            self.status.setText(f"Report shown, but not saved: {error}")
            self.analyse_button.setEnabled(True)
            return
        self.status.setText(
            f"{counts['modules']} modules, {counts['import_edges']} import edges, "
            f"{counts['cycles']} cycles, {counts['definite_findings']} definite and "
            f"{counts['heuristic_findings']} heuristic findings. Saved to "
            f"{self._label_for_root()}/{self._output_label(markdown)}."
        )
        self.analyse_button.setEnabled(True)

    def _output_label(self, path: Path) -> str:
        try:
            return path.relative_to(_project_root()).as_posix()
        except ValueError:  # pragma: no cover - an external output directory
            return path.name
