"""New Task dialog: repository, description, agent strategy, verification.

All option loading (agent profiles, verification profiles) goes through the
bridge; the dialog never touches the controller synchronously.  Start
launches through the context's ``start_task`` (the shell owns the async
confirmation and the in-memory draft); :meth:`values` and
:meth:`draft_values` report the collected state.
"""

from __future__ import annotations


from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from .tokens import DARK
from .views.base import AsyncMixin, ViewContext
from .widgets import Badge, agent_icon, divider, faint, ghost_button, label, muted

_WARNING = "A description and repository are required to start a task."


class NewTaskDialog(QDialog, AsyncMixin):
    """First-class task creation flow delegating to ``AgentOpsController``."""

    def __init__(
        self,
        context: ViewContext,
        parent: QWidget | None = None,
        initial_description: str = "",
        initial_agent: str | None = None,
        initial_repository: str = "",
        initial_verification: object = None,
        initial_explicit: bool = False,
        initial_model: str | None = None,
    ) -> None:
        self._initial_agent = str(initial_agent) if initial_agent else None
        self._initial_model = str(initial_model) if initial_model else None
        self._agent_models: dict[str, tuple[str | None, bool]] = {}
        # Set when the Start button's launch was accepted by the shell;
        # the shell clears its in-memory draft only once the workflow
        # itself confirms it started.
        self.started = False
        super().__init__(parent)
        self.ctx = context
        self._init_async(context.bridge)
        self.setWindowTitle("New Task")
        self.setModal(True)
        self.setMinimumSize(580, 520)

        layout = QVBoxLayout(self)
        # Tight spacing keeps the extra model row inside the 580x520 minimum.
        layout.setSpacing(DARK.space_sm)

        layout.addWidget(label("New Task", "title"))
        intro = muted(
            "AgentOps plans, implements, verifies, and reviews the change in an isolated worktree."
        )
        intro.setWordWrap(True)  # wider than the dialog's 580px minimum on one line
        layout.addWidget(intro)

        # -- repository ------------------------------------------------
        layout.addWidget(label("Repository", "subtitle"))
        repo_row = QHBoxLayout()
        self._repository = QComboBox()
        self._repository.setEditable(True)
        self._repository.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        settings = context.settings()
        paths = list(dict.fromkeys([settings.repository or "", *settings.recent_repositories]))
        for path in paths:
            if path:
                self._repository.addItem(path)
        if settings.repository:
            self._repository.setCurrentText(settings.repository)
        if str(initial_repository or "").strip():
            self._repository.setCurrentText(str(initial_repository).strip())
        repo_row.addWidget(self._repository, stretch=1)
        browse = ghost_button("Browse...")
        browse.clicked.connect(self._browse)
        repo_row.addWidget(browse)
        layout.addLayout(repo_row)
        # Workspace mode for the folder typed above (Git worktree vs
        # sandbox), synced from the same controller seam as the shell
        # badge whenever the repository text changes.
        self._workspace_badge = Badge("")
        self._workspace_badge.set_workspace_mode(None)
        self._workspace_badge.setAccessibleName("Workspace mode")
        mode_row = QHBoxLayout()
        mode_row.setContentsMargins(0, 0, 0, 0)
        mode_row.addWidget(self._workspace_badge, alignment=Qt.AlignmentFlag.AlignLeft)
        mode_row.addStretch(1)
        layout.addLayout(mode_row)

        # -- description ----------------------------------------------
        layout.addWidget(label("What should the agents do?", "subtitle"))
        self._description = QPlainTextEdit()
        self._description.setPlaceholderText(
            'Describe the outcome, e.g. "Fix the failing widget tests and update '
            'the README to match."'
        )
        self._description.setTabChangesFocus(True)
        self._description.setMinimumHeight(92)  # keeps the content within 520px tall
        if str(initial_description or "").strip():
            self._description.setPlainText(str(initial_description).strip())
        layout.addWidget(self._description)

        layout.addWidget(divider())

        # -- agent strategy --------------------------------------------
        layout.addWidget(label("Agent strategy", "subtitle"))
        self._auto = QRadioButton("Automatic routing (router picks per task role)")
        self._auto.setChecked(True)
        self._explicit = QRadioButton("Explicit agent (pin one agent to every role)")
        strategy_row = QHBoxLayout()
        strategy_column = QVBoxLayout()
        strategy_column.addWidget(self._auto)
        strategy_column.addWidget(self._explicit)
        strategy_row.addLayout(strategy_column)
        self._agent_combo = QComboBox()
        self._agent_combo.setEnabled(False)
        self._agent_combo.setMinimumWidth(200)  # leaves the radio labels their full width
        strategy_row.addWidget(self._agent_combo, alignment=Qt.AlignmentFlag.AlignTop)
        strategy_row.addStretch(1)
        layout.addLayout(strategy_row)
        model_row = QHBoxLayout()
        self._model = QLineEdit()
        self._model.setPlaceholderText("Auto (agent default)")
        self._model.setAccessibleName("Model override for the pinned agent")
        self._model.setToolTip(
            "Model for every role of this task. Only available with an explicitly "
            "pinned agent; leave empty to use that agent's configured default."
        )
        self._model.setEnabled(False)
        model_row.addWidget(self._model, stretch=1)
        layout.addLayout(model_row)
        self._auto.toggled.connect(self._sync_strategy)
        self._explicit.toggled.connect(self._sync_strategy)
        self._agent_combo.currentIndexChanged.connect(self._sync_model)
        if initial_explicit:
            self._explicit.setChecked(True)
        self._initial_verification = str(initial_verification) if initial_verification else None

        # -- verification ----------------------------------------------
        layout.addWidget(label("Verification profile", "subtitle"))
        verification_row = QHBoxLayout()
        self._verification = QComboBox()
        verification_row.addWidget(self._verification, stretch=1)
        self._verification_hint = faint("")
        verification_row.addWidget(self._verification_hint)
        layout.addLayout(verification_row)

        layout.addStretch(1)

        self._warning = QLabel(_WARNING)
        self._warning.setProperty("role", "subtitle")
        self._warning.setWordWrap(True)
        layout.addWidget(self._warning)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self._start = QPushButton("Start Task")
        self._start.setProperty("variant", "primary")
        self._start.setEnabled(False)
        self._start.clicked.connect(self._attempt_start)
        buttons.addWidget(self._start)
        layout.addLayout(buttons)

        self._description.textChanged.connect(self._sync_start)
        self._repository.currentTextChanged.connect(self._sync_start)
        self._sync_start()

    # -- option loading ----------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        controller = self.ctx.controller
        self.submit(
            "task-options",
            lambda: controller.task_options(),
            self._on_options,
        )
        self.submit(
            "agents",
            lambda: controller.list_agent_profiles(),
            self._on_agents,
        )

    def _on_options(self, options: object) -> None:
        if not isinstance(options, dict):
            return
        default = str(options.get("default_verification_profile") or "")
        profiles = [str(item) for item in options.get("verification_profiles") or ()]
        self._verification.clear()
        self._verification.addItem("Default (from config)", None)
        for profile in profiles:
            self._verification.addItem(profile, profile)
        if default and default in profiles:
            self._verification.setCurrentText(default)
        if self._initial_verification and self._initial_verification in profiles:
            self._verification.setCurrentText(self._initial_verification)
        self._verification_hint.setText(
            "Auto routing is enabled."
            if options.get("routing_enabled")
            else "Router disabled; the legacy selector will choose agents."
        )

    def _on_agents(self, profiles: object) -> None:
        if not isinstance(profiles, list):
            return
        self._agent_combo.clear()
        self._agent_models = {}
        for profile in profiles:
            identifier = str(profile.get("identifier") or "")
            display = str(profile.get("display_name") or identifier)
            metadata = profile.get("metadata")
            metadata = metadata if isinstance(metadata, dict) else {}
            self._agent_models[identifier] = (
                str(metadata.get("model") or "") or None,
                bool(metadata.get("model_args_supported")),
            )
            text = f"{display} ({identifier})"
            if not profile.get("availability"):
                text += " - unavailable"
            self._agent_combo.addItem(agent_icon(identifier, display), text, identifier)
        if self._initial_agent:
            index = self._agent_combo.findData(self._initial_agent)
            if index >= 0:
                self._agent_combo.setCurrentIndex(index)
                self._explicit.setChecked(True)
        if self._initial_model and self._explicit.isChecked():
            self._model.setText(self._initial_model)
            self._initial_model = None
        self._sync_model()

    # -- interaction ---------------------------------------------------
    def _browse(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Choose repository", self._repository.currentText() or ""
        )
        if chosen:
            self._repository.setCurrentText(chosen)

    def _sync_strategy(self, *_args: object) -> None:
        self._agent_combo.setEnabled(self._explicit.isChecked())
        self._sync_model()

    def _sync_model(self, *_args: object) -> None:
        """The model field exists only for an explicitly pinned agent."""
        pinned = self._explicit.isChecked()
        self._model.setEnabled(pinned)
        if not pinned:
            self._model.clear()
            self._model.setPlaceholderText("Auto (agent default)")
            return
        identifier = self._agent_combo.currentData()
        default, supported = self._agent_models.get(str(identifier or ""), (None, False))
        if not supported:
            self._model.setPlaceholderText("No model flag declared")
        elif default:
            self._model.setPlaceholderText(default)
        else:
            self._model.setPlaceholderText("Agent default")

    def _sync_start(self, *_args: object) -> None:
        has_description = bool(self._description.toPlainText().strip())
        has_repository = bool(self._repository.currentText().strip())
        valid = has_description and has_repository
        self._start.setEnabled(valid)
        self._warning.setVisible(not valid)
        self._sync_workspace_mode()

    def _sync_workspace_mode(self) -> None:
        """Refresh the mode badge for the repository text currently shown."""
        badge = getattr(self, "_workspace_badge", None)
        if badge is None:
            return
        mode: object = None
        method = getattr(self.ctx.controller, "workspace_mode", None)
        path = self._repository.currentText().strip()
        if callable(method) and path:
            try:
                info = method(path)
            except Exception:  # noqa: BLE001 - badge stays hidden on failure
                info = None
            if isinstance(info, dict):
                mode = info.get("mode")
            elif isinstance(info, str):
                mode = info
        badge.set_workspace_mode(mode)

    # -- starting --------------------------------------------------------
    def _attempt_start(self) -> None:
        """Launch through the context; stay open when the shell refuses.

        A synchronous refusal (validation, an operation already running)
        keeps the dialog open with every value intact and the reason in
        the warning line.  An accepted launch closes the dialog; the
        shell keeps the draft in memory until the workflow-started
        event confirms it, and reopens this dialog with the values if
        the launch then fails.
        """
        values = self.values()
        if not values["description"] or not values["repository"]:
            self._sync_start()
            return
        start = self.ctx.start_task
        if start is None:
            self._show_start_error("Task creation is not wired in this context.")
            return
        accepted = start(
            values["description"],
            values["repository"],
            values["agent"],
            values["verification_profile"],
            model=values["model"],
            on_started=self._on_start_confirmed,
            on_failed=self._on_start_failed,
            draft=self.draft_values(),
        )
        if accepted is False:
            return  # on_failed already put the reason in the warning line
        self.started = True
        self.accept()

    def _on_start_confirmed(self) -> None:
        """The workflow started; the shell clears the retained draft."""

    def _on_start_failed(self, message: str) -> None:
        try:
            self._show_start_error(str(message or "The task could not be started."))
        except RuntimeError:
            pass  # dialog already closed and deleted; shell reopened it

    def _show_start_error(self, message: str) -> None:
        self._warning.setText(message)
        self._warning.setVisible(True)

    def draft_values(self) -> dict[str, object]:
        """Every field, raw, for in-memory retention across closes."""
        values = self.values()
        return {
            "description": self._description.toPlainText(),
            "repository": values["repository"],
            "agent": values["agent"],
            "verification_profile": values["verification_profile"],
            "explicit": bool(self._explicit.isChecked()),
            "model": self._model.text(),
        }

    # -- result --------------------------------------------------------
    def values(self) -> dict[str, object]:
        """Collected dialog state for ``shell.start_task``."""
        agent = None
        if self._explicit.isChecked():
            agent = self._agent_combo.currentData()
        profile = self._verification.currentData()
        model = self._model.text().strip() if self._explicit.isChecked() else ""
        return {
            "description": self._description.toPlainText().strip(),
            "repository": self._repository.currentText().strip() or None,
            "agent": str(agent) if agent else None,
            "verification_profile": str(profile) if profile else None,
            "model": model or None,
        }
