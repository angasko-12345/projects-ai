"""Non-Git GUI layer: mode badge, estimate confirmation, copy-back card."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:  # `discover -s tests` puts tests/ on sys.path; direct runs do not.
    from tests.qt_display import destroy, make_context, qt_app, requires_qt, wait, wait_until
    from tests.test_gui_qt import REPOSITORY, FakeController
except ModuleNotFoundError:
    from qt_display import destroy, make_context, qt_app, requires_qt, wait, wait_until
    from test_gui_qt import REPOSITORY, FakeController

PREVIEW = {
    "workflow_id": "wf-1",
    "mode": "nongit",
    "target": REPOSITORY,
    "sandbox_path": "C:/repo/.agentops/sandboxes/box-1/workspace",
    "sandbox_id": "box-1",
    "base_commit": "abc1234",
    "entries": [
        {"path": "src/app.py", "kind": "modified", "size": 42},
        {"path": "notes.txt", "kind": "added", "size": 5},
        {"path": "old.txt", "kind": "deleted", "size": None},
    ],
    "files_changed": ["src/app.py", "notes.txt", "old.txt"],
    "diff": "diff --git a/src/app.py b/src/app.py\n+hello\n",
    "diff_truncated": True,
    "skipped_symlinks": ["link-to-elsewhere"],
    "skipped_env_files": [".env", ".env.local"],
}


def _confirmation_error():
    from agentops.workspace import (
        PolicyDecision,
        PolicyTier,
        WorkspaceConfirmationRequired,
        WorkspaceEstimate,
    )

    target = Path(REPOSITORY)
    estimate = WorkspaceEstimate(
        target=target,
        total_bytes=12582912,
        file_count=617,
        top_level_listing=("src", "README.md", "notes.txt", "data.bin"),
    )
    decision = PolicyDecision(
        target=target,
        tier=PolicyTier.CONFIRMATION_REQUIRED,
        allowed=False,
        requires_confirmation=True,
        reasons=(
            f"target {target} is a scratch root ({target})",
            "estimated size 12582912 bytes exceeds the confirmation threshold of 10485760 bytes",
        ),
        estimate=estimate,
        top_level_listing=estimate.top_level_listing,
    )
    return WorkspaceConfirmationRequired("confirmation required", decision)


def _hard_refused_error():
    from agentops.workspace import (
        PolicyDecision,
        PolicyTier,
        WorkspaceEstimate,
        WorkspaceHardRefused,
    )

    target = Path(REPOSITORY)
    estimate = WorkspaceEstimate(
        target=target,
        total_bytes=60000000,
        file_count=3000,
        top_level_listing=("src", "big.bin"),
    )
    decision = PolicyDecision(
        target=target,
        tier=PolicyTier.HARD_REFUSE,
        allowed=False,
        requires_confirmation=False,
        reasons=("estimated size 60000000 bytes exceeds the hard limit of 52428800 bytes",),
        estimate=estimate,
        top_level_listing=estimate.top_level_listing,
    )
    return WorkspaceHardRefused("hard refused", decision)


def _hard_blocked_error():
    from agentops.workspace import PolicyDecision, PolicyTier, WorkspaceHardBlocked

    target = Path(REPOSITORY)
    decision = PolicyDecision(
        target=target,
        tier=PolicyTier.HARD_BLOCK,
        allowed=False,
        requires_confirmation=False,
        reasons=(f"target {target} is a drive root and is hard-blocked",),
        estimate=None,
        top_level_listing=("src",),
    )
    return WorkspaceHardBlocked("hard blocked", decision)


class WorkspaceModeControllerTests(unittest.TestCase):
    """The thin controller seam the badge reads (no Qt needed)."""

    def _controller(self):
        from agentops.config import AppConfig
        from agentops.gui_controller.controller import AgentOpsController

        return AgentOpsController(config=AppConfig({}, {}, (), max_attempts=1, concurrency=1))

    def test_git_and_nongit_temp_fixtures(self):
        controller = self._controller()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            git_repo = root / "repo"
            (git_repo / ".git").mkdir(parents=True)
            plain = root / "plain"
            plain.mkdir()

            git_info = controller.workspace_mode(git_repo)
            self.assertEqual(git_info["mode"], "git")
            self.assertEqual(Path(str(git_info["repository_root"])).resolve(), git_repo.resolve())

            inside = git_repo / "sub"
            inside.mkdir()
            self.assertEqual(controller.workspace_mode(inside)["mode"], "git")

            plain_info = controller.workspace_mode(plain)
            self.assertEqual(plain_info["mode"], "nongit")
            self.assertEqual(Path(str(plain_info["target"])).resolve(), plain.resolve())
            self.assertIsNone(plain_info["repository_root"])

    def test_default_target_and_empty(self):
        controller = self._controller()
        self.assertIsNone(controller.workspace_mode()["mode"])
        with tempfile.TemporaryDirectory() as tmp:
            plain = Path(tmp) / "plain"
            plain.mkdir()
            controller.set_target_directory(plain)
            self.assertEqual(controller.workspace_mode()["mode"], "nongit")


@requires_qt
class _WindowCase(unittest.TestCase):
    """MainWindow fixture mirroring test_gui_qt's shell tests."""

    def setUp(self):
        from agentops.gui.settings import AppSettings
        from agentops.gui.shell import MainWindow

        qt_app()
        self.controller = FakeController()
        settings = AppSettings()
        settings.touch_repository(REPOSITORY)
        self.window = MainWindow(self.controller, settings=settings)
        self.addCleanup(self._teardown)
        self.window.resize(1280, 800)
        self.window.show()
        wait(50)

    def _teardown(self):
        from PySide6.QtWidgets import QMessageBox

        with patch(
            "agentops.gui.shell.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes
        ):
            destroy(self.window)

    def _install_run_task(self, error, *, succeed_on_confirm=False):
        """Replace run_task with a recording stub raising ``error`` first."""
        calls: list[dict] = []
        original = self.controller.run_task

        def run_task(
            description,
            directory,
            callback,
            *,
            agent=None,
            verification_profile=None,
            confirm_nongit=False,
            confirm_copy_back=False,
        ):
            calls.append(
                {
                    "description": description,
                    "directory": directory,
                    "agent": agent,
                    "verification_profile": verification_profile,
                    "confirm_nongit": confirm_nongit,
                }
            )
            if confirm_nongit and succeed_on_confirm:
                return original(
                    description,
                    directory,
                    callback,
                    agent=agent,
                    verification_profile=verification_profile,
                    confirm_nongit=confirm_nongit,
                    confirm_copy_back=confirm_copy_back,
                )
            raise error

        self.controller.run_task = run_task  # type: ignore[method-assign]
        return calls


@requires_qt
class WorkspaceModeBadgeTests(_WindowCase):
    def test_badge_reflects_git_then_nongit_on_repo_switch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            git_repo = root / "repo"
            (git_repo / ".git").mkdir(parents=True)
            plain = root / "plain"
            plain.mkdir()

            self.window.set_repository(str(git_repo))
            self.window.navigate("workflows")
            wait(50)
            badge = self.window._workspace_badge
            self.assertEqual(badge.text(), "Git repository")
            self.assertTrue(badge.isVisible())

            self.window.set_repository(str(plain))
            wait(50)
            self.assertEqual(badge.text(), "Non-Git sandbox")
            self.assertTrue(badge.isVisible())

            self.window.set_repository(str(git_repo))
            self.assertEqual(badge.text(), "Git repository")

    def test_new_task_dialog_badge_follows_repository_text(self):
        from agentops.gui.new_task import NewTaskDialog

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            git_repo = root / "repo"
            (git_repo / ".git").mkdir(parents=True)
            plain = root / "plain"
            plain.mkdir()

            dialog = NewTaskDialog(make_context(FakeController(), repository=REPOSITORY))
            self.addCleanup(destroy, dialog)
            dialog._repository.setCurrentText(str(plain))
            self.assertEqual(dialog._workspace_badge.text(), "Non-Git sandbox")
            dialog._repository.setCurrentText(str(git_repo))
            self.assertEqual(dialog._workspace_badge.text(), "Git repository")


@requires_qt
class EstimateConfirmationTests(_WindowCase):
    def test_confirm_retries_same_start_once_with_confirm_nongit(self):
        from PySide6.QtWidgets import QMessageBox

        self.window.navigate("workflows")
        wait(50)
        composer = self.window._views["workflows"]._composer
        calls = self._install_run_task(_confirmation_error(), succeed_on_confirm=True)
        composer._input.setPlainText("draft work")

        with patch(
            "agentops.gui.shell.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ) as question:
            composer._submit()
            self.assertTrue(wait_until(lambda: len(calls) >= 2))
            self.assertTrue(wait_until(lambda: composer._input.toPlainText() == ""))
        self.assertEqual(question.call_count, 1)
        _parent, title, body = question.call_args[0][:3]
        self.assertEqual(title, "Confirm non-Git sandbox")
        self.assertIn("617", body)
        self.assertIn("12582912", body)
        self.assertIn("scratch root", body)
        self.assertIn("README.md", body)
        self.assertIn("notes.txt", body)
        self.assertIn(
            "AgentOps will copy this folder to a throwaway sandbox and work there; "
            "your originals change only after you confirm copy-back.",
            body,
        )
        self.assertEqual(len(calls), 2)
        self.assertFalse(calls[0]["confirm_nongit"])
        self.assertTrue(calls[1]["confirm_nongit"])
        self.assertEqual(calls[0]["description"], calls[1]["description"])
        self.assertEqual(calls[0]["directory"], calls[1]["directory"])
        self.controller.finish_task()
        self.assertTrue(wait_until(lambda: not self.window._active))

    def test_cancel_keeps_composer_draft_and_starts_nothing(self):
        from PySide6.QtWidgets import QMessageBox

        self.window.navigate("workflows")
        wait(50)
        composer = self.window._views["workflows"]._composer
        calls = self._install_run_task(_confirmation_error())
        composer._input.setPlainText("do not lose me")

        with patch(
            "agentops.gui.shell.QMessageBox.question",
            return_value=QMessageBox.StandardButton.No,
        ) as question:
            composer._submit()
            self.assertTrue(wait_until(lambda: self.window._pending_start is None))
        wait(100)
        self.assertEqual(question.call_count, 1)
        self.assertEqual(len(calls), 1)
        self.assertFalse(calls[0]["confirm_nongit"])
        self.assertEqual(composer._input.toPlainText(), "do not lose me")
        self.assertFalse(self.window._active)

    def test_cancel_reopens_new_task_dialog_with_retained_draft(self):
        from PySide6.QtWidgets import QDialog, QMessageBox

        from agentops.gui.new_task import NewTaskDialog

        calls = self._install_run_task(_confirmation_error())
        seen_texts = []

        def fake_exec(dialog):
            seen_texts.append(dialog._description.toPlainText())
            if len(seen_texts) == 1:
                dialog._description.setPlainText("launch me")
                dialog._repository.setCurrentText(REPOSITORY)
                dialog._attempt_start()
            return QDialog.DialogCode.Rejected

        with (
            patch.object(NewTaskDialog, "exec", fake_exec),
            patch(
                "agentops.gui.shell.QMessageBox.question",
                return_value=QMessageBox.StandardButton.No,
            ),
        ):
            self.window.open_new_task()
            self.assertTrue(wait_until(lambda: len(seen_texts) == 2))
        self.assertEqual(seen_texts[1], "launch me")
        self.assertEqual(self.window._new_task_draft["description"], "launch me")
        self.assertEqual(len(calls), 1)

    def test_hard_refused_and_blocked_show_error_without_retry(self):
        from PySide6.QtWidgets import QMessageBox

        self.window.navigate("workflows")
        wait(50)
        composer = self.window._views["workflows"]._composer
        cases = (
            ("refused", _hard_refused_error(), ("60000000", "3000", "hard limit")),
            ("blocked", _hard_blocked_error(), ("drive root", "hard-blocked")),
        )
        for name, error, needles in cases:
            with self.subTest(name=name):
                calls = self._install_run_task(error)
                composer._input.setPlainText(f"draft {name}")
                with (
                    patch("agentops.gui.shell.QMessageBox.warning") as warning,
                    patch(
                        "agentops.gui.shell.QMessageBox.question",
                        return_value=QMessageBox.StandardButton.Yes,
                    ) as question,
                ):
                    composer._submit()
                    self.assertTrue(wait_until(lambda: self.window._pending_start is None))
                wait(50)
                self.assertEqual(question.call_count, 0)
                self.assertEqual(warning.call_count, 1)
                self.assertEqual(len(calls), 1)
                body = warning.call_args[0][2]
                for needle in needles:
                    self.assertIn(needle, body)
                self.assertIn("Nothing was copied and no task was started.", body)
                self.assertEqual(composer._input.toPlainText(), f"draft {name}")
                composer._input.clear()

    def test_ready_pending_result_toasts_and_shows_card(self):
        recorded: list[tuple[str, str, str]] = []
        original = self.window.toast

        def record(title, message="", kind="info"):
            recorded.append((str(title), str(message), str(kind)))
            original(title, message, kind)

        self.window.toast = record  # type: ignore[method-assign]
        self.window._on_operation_event(
            {
                "kind": "workflow-result",
                "workflow_id": "wf-1",
                "ready": True,
                "merged": False,
                "mode": "nongit",
                "copy_back_pending": True,
                "copy_back_preview": PREVIEW,
            }
        )
        self.assertTrue(
            wait_until(lambda: any(entry[0] == "Ready, copy-back pending" for entry in recorded))
        )
        view = self.window._views["workflows"]
        self.assertTrue(wait_until(lambda: view._copyback_card.isVisible()))
        self.assertIn("src/app.py", view._copyback_entries.toPlainText())


@requires_qt
class CopyBackCardTests(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.controller = FakeController()
        self.context = make_context(self.controller, repository=REPOSITORY)
        from agentops.gui.views.workflows import WorkflowsView

        self.view = WorkflowsView(self.context)
        self.view.resize(1200, 800)
        self.view.show()
        self.addCleanup(destroy, self.view)

    def _open_with_preview(self, preview=PREVIEW):
        self.controller.copy_back_preview_payload = dict(preview)
        self.view.refresh()
        self.assertTrue(
            wait_until(
                lambda: self.view._current_id == "wf-1" and self.view._copyback_card.isVisible()
            )
        )

    def _calls(self, name):
        return [call for call in self.controller.calls if call[0] == name]

    def test_card_shows_entries_diff_and_skipped_counts(self):
        self._open_with_preview()
        entries = self.view._copyback_entries.toPlainText()
        self.assertIn("modified", entries)
        self.assertIn("src/app.py", entries)
        self.assertIn("added", entries)
        self.assertIn("notes.txt", entries)
        self.assertIn("deleted", entries)
        self.assertIn("old.txt", entries)
        self.assertIn("+hello", self.view._copyback_diff.toPlainText())
        skipped = self.view._copyback_skipped.text()
        self.assertIn("1 symlink skipped", skipped)
        self.assertIn("2 .env files skipped", skipped)
        self.assertIn("Diff was truncated.", skipped)
        self.assertTrue(self.view._copyback_copy_btn.isEnabled())
        self.assertTrue(self.view._copyback_discard_btn.isEnabled())

    def test_event_preview_shows_card_even_without_controller_preview(self):
        self.view.refresh()
        self.assertTrue(wait_until(lambda: self.view._current_id == "wf-1"))
        wait(100)
        self.assertFalse(self.view._copyback_card.isVisible())
        self.view.on_operation_event(
            {
                "kind": "workflow-result",
                "workflow_id": "wf-1",
                "ready": True,
                "mode": "nongit",
                "copy_back_pending": True,
                "copy_back_preview": PREVIEW,
            }
        )
        self.assertTrue(wait_until(lambda: self.view._copyback_card.isVisible()))
        wait(150)
        self.assertTrue(self.view._copyback_card.isVisible())
        self.assertIn("src/app.py", self.view._copyback_entries.toPlainText())

    def test_copy_back_confirm_calls_controller_and_summarises(self):
        self._open_with_preview()
        with patch("agentops.gui.views.workflows._confirm", return_value=True) as confirm:
            self.view._copyback_copy_btn.click()
            self.assertTrue(wait_until(lambda: bool(self._calls("confirm_copy_back"))))
        _title, message = confirm.call_args[0][0], confirm.call_args[0][1]
        self.assertIn("3 files", message)
        self.assertIn("refused and listed", message)
        self.assertTrue(wait_until(lambda: self.view._copyback_result_label.isVisible()))
        summary = self.view._copyback_result_label.text()
        self.assertIn("2 files copied", summary)
        self.assertIn("1 file deleted", summary)
        self.assertIn("The sandbox was removed.", summary)
        self.assertFalse(self.view._copyback_actions.isVisible())

    def test_copy_back_cancel_calls_nothing(self):
        self._open_with_preview()
        with patch("agentops.gui.views.workflows._confirm", return_value=False):
            self.view._copyback_copy_btn.click()
        wait(100)
        self.assertEqual(self._calls("confirm_copy_back"), [])
        self.assertTrue(self.view._copyback_copy_btn.isEnabled())

    def test_copy_back_refused_summary_keeps_sandbox(self):
        self.controller.copy_back_result_payload = {
            "workflow_id": "wf-1",
            "mode": "nongit",
            "sandbox_removed": False,
            "sandbox": "C:/repo/.agentops/sandboxes/box-1",
            "copied": [],
            "deleted": [],
            "refused": [
                {
                    "path": "src/app.py",
                    "kind": "modified",
                    "reason": "target file changed since snapshot; copy refused",
                }
            ],
            "refused_files": ["src/app.py"],
        }
        self._open_with_preview()
        with patch("agentops.gui.views.workflows._confirm", return_value=True):
            self.view._copyback_copy_btn.click()
            self.assertTrue(wait_until(lambda: bool(self._calls("confirm_copy_back"))))
        self.assertTrue(wait_until(lambda: self.view._copyback_result_label.isVisible()))
        summary = self.view._copyback_result_label.text()
        self.assertIn("1 file refused", summary)
        self.assertIn("src/app.py", summary)
        self.assertIn("target file changed since snapshot", summary)
        self.assertIn("The sandbox was kept because some files were refused.", summary)
        self.assertTrue(self.view._copyback_copy_btn.isEnabled())

    def test_discard_confirm_calls_controller_and_summarises(self):
        self._open_with_preview()
        with patch("agentops.gui.views.workflows._confirm", return_value=True) as confirm:
            self.view._copyback_discard_btn.click()
            self.assertTrue(wait_until(lambda: bool(self._calls("discard_sandbox"))))
        message = confirm.call_args[0][1]
        self.assertIn("will not change", message)
        self.assertTrue(wait_until(lambda: self.view._copyback_result_label.isVisible()))
        summary = self.view._copyback_result_label.text()
        self.assertIn("Sandbox discarded.", summary)
        self.assertIn("Your original folder was not changed.", summary)

    def test_discard_cancel_calls_nothing(self):
        self._open_with_preview()
        with patch("agentops.gui.views.workflows._confirm", return_value=False):
            self.view._copyback_discard_btn.click()
        wait(100)
        self.assertEqual(self._calls("discard_sandbox"), [])


if __name__ == "__main__":
    unittest.main()
