"""Code page: read-only analysis of this project's Python source.

Everything shown here is produced by :mod:`features.codeintel`. The page itself
holds no findings: it runs the analyser, shows the report text it returned and
the counts it measured, so what the screen says is what the analysis said.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QComboBox,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

import config
from design import tokens
from design.components import Badge, Card, PageHeader, PrimaryButton, SearchField
from features.codeintel import CodeintelService
from features.codeintel.report import CodeReport
from features.codeintel.service import matching_modules
from interface.workers import TaskRunner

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
        runner: TaskRunner | None = None,
    ) -> None:
        super().__init__(parent)
        self.service = service or CodeintelService(root or _project_root())
        #: The analysis parses ~120 files, so it runs on the window's pool rather
        #: than in the click handler; the widgets are only touched when the result
        #: comes back through a queued connection.
        self.runner = runner or TaskRunner(self)
        self.report: CodeReport | None = None
        #: Every analysed module, kept whole so the filter narrows from the full
        #: list instead of from whatever the last query left behind.
        self._modules: tuple[str, ...] = ()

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

        inspect_card = Card(self, padding="lg", spacing="md")
        inspect_title = QLabel("Inspect a module", inspect_card)
        inspect_title.setObjectName("CardTitle")
        inspect_card.add(inspect_title)

        self.module_search = SearchField("Filter modules by path…", inspect_card)
        # Nothing to filter until a report exists, so the field says so by being
        # disabled rather than by doing nothing.
        self.module_search.setEnabled(False)
        self.module_search.text_changed.connect(self._filter_modules)
        inspect_card.add(self.module_search)

        self.module_choice = QComboBox(inspect_card)
        self.module_choice.setObjectName("KnowledgeList")
        self.module_choice.currentTextChanged.connect(self._inspect_module)
        inspect_card.add(self.module_choice)

        self.impact_label = QLabel(
            "Analyse the repository to see what a change reaches.", inspect_card
        )
        self.impact_label.setObjectName("MutedLabel")
        self.impact_label.setWordWrap(True)
        inspect_card.add(self.impact_label)

        patch_title = QLabel("Proposed patch (never applied)", inspect_card)
        patch_title.setObjectName("MutedLabel")
        inspect_card.add(patch_title)

        self.patch_view = QPlainTextEdit(inspect_card)
        self.patch_view.setObjectName("CodePatch")
        self.patch_view.setReadOnly(True)
        self.patch_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.patch_view.setFont(
            QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        )
        self.patch_view.setMaximumHeight(160)
        self.patch_view.setPlainText("")
        inspect_card.add(self.patch_view)
        root_layout.addWidget(inspect_card)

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
        """Start the analysis on the thread pool so the window stays responsive."""

        self.analyse_button.setEnabled(False)
        self.status.setText("Analysing\u2026 reads files only, never runs them.")
        self.runner.run(
            self._analyse_and_save,
            on_result=self._analysis_ready,
            on_error=self._analysis_failed,
        )

    def _analyse_and_save(self) -> tuple[CodeReport, str | None, str]:
        """The background job: analyse, then write the report pair.

        Both the parse and the write happen off the GUI thread. The service keeps
        the last analysis in memory, which is safe here because the button is
        disabled until this job reports back.
        """

        report = self.service.analyze()
        try:
            markdown, _structured = self.service.save(report)
        except (OSError, ValueError) as error:
            return report, None, str(error)
        return report, self._output_label(markdown), ""

    def _analysis_ready(self, payload: tuple[CodeReport, str | None, str]) -> None:
        report, saved_label, save_error = payload
        self.report = report
        counts = report.counts()
        self.module_badge.setText(f"{counts['modules']} modules")
        self.output.setPlainText(report.render())
        self.module_search.setEnabled(True)
        self._populate_modules()
        summary = (
            f"{counts['modules']} modules, {counts['import_edges']} import edges, "
            f"{counts['cycles']} cycles, {counts['definite_findings']} definite and "
            f"{counts['heuristic_findings']} heuristic findings."
        )
        if saved_label is None:
            self.status.setText(f"{summary} Report shown, but not saved: {save_error}")
        else:
            self.status.setText(f"{summary} Report saved to {saved_label}.")
        self.analyse_button.setEnabled(True)

    def _analysis_failed(self, message: str) -> None:
        self.status.setText(f"Analysis failed: {message}")
        self.analyse_button.setEnabled(True)

    def _populate_modules(self) -> None:
        """Offer every analysed module, starting on one with a patch to look at."""

        analysis = self.service.last
        if analysis is None:  # pragma: no cover - analyse sets it before this
            return
        modules = tuple(analysis.modules())
        self._modules = modules
        patched = [
            module
            for module in modules
            if analysis.findings_for(module, kind="dead_code_candidate")
        ]
        chosen = patched[0] if patched else (modules[0] if modules else "")
        self._fill_module_choice(modules, chosen)
        self._inspect_module(chosen)

    def _fill_module_choice(self, modules: tuple[str, ...], chosen: str) -> None:
        """Replace the picker's items, then select `chosen` if it is offered."""

        self.module_choice.blockSignals(True)
        self.module_choice.clear()
        self.module_choice.addItems(list(modules))
        if chosen:
            self.module_choice.setCurrentText(chosen)
        self.module_choice.blockSignals(False)

    def _filter_modules(self, query: str) -> None:
        """Offer only the modules whose path contains what was typed.

        The picker is the only list on the page, so filtering it also changes what
        the inspector below describes: keeping a still-visible selection preserves
        what the reader was looking at, and otherwise the first match is shown so
        the answer is never blank while matches exist.
        """

        if not self._modules:
            return
        matches = matching_modules(self._modules, query)
        current = self.module_choice.currentText()
        if not matches:
            self.module_choice.blockSignals(True)
            self.module_choice.clear()
            self.module_choice.blockSignals(False)
            self.impact_label.setText(
                f"No analysed module path contains \u201c{query.strip()}\u201d. "
                f"Clear the field to see all {len(self._modules)}."
            )
            self.patch_view.setPlainText("")
            return
        chosen = current if current in matches else matches[0]
        self._fill_module_choice(matches, chosen)
        if chosen != current:
            self._inspect_module(chosen)

    def _inspect_module(self, module: str) -> None:
        """Show what changing this module reaches, and any patch the analyser proposes."""

        if self.service.last is None or not module:
            self.impact_label.setText("Analyse the repository to see what a change reaches.")
            self.patch_view.setPlainText("")
            return
        impact = self.service.impact(module)
        direct = len(impact.importers)
        further = len(impact.transitive_importers)
        callers = len(impact.callers)
        if not (direct or further or callers):
            self.impact_label.setText(
                f"No module imports {module} and no resolved call reaches it, so a "
                "change here stays inside this file."
            )
        else:
            self.impact_label.setText(
                f"Changing {module} reaches {direct} direct importer(s), {further} "
                f"further importer(s) and {callers} resolved caller(s)."
            )
        patches = self.service.proposals(module)
        self.patch_view.setPlainText(
            "\n\n".join(patches)
            if patches
            else "No proposed patch for this module: nothing here looks like dead code."
        )

    def _output_label(self, path: Path) -> str:
        """Say where the report went without depending on where the app runs from."""

        for base in (_project_root(), self.service.root):
            try:
                return path.relative_to(base).as_posix()
            except ValueError:
                continue
        return f"{path.parent.name}/{path.name}"  # pragma: no cover - an unrelated directory
