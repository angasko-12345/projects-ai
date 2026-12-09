"""PR 3 GUI surfaces: model field gating, inspector readiness, draft safety."""

from __future__ import annotations

import unittest
from dataclasses import replace

try:  # `discover -s tests` puts tests/ on sys.path; direct runs do not.
    from tests.qt_display import destroy, make_context, qt_app, requires_qt
    from tests.test_gui_qt import FakeController
except ModuleNotFoundError:
    from qt_display import destroy, make_context, qt_app, requires_qt
    from test_gui_qt import FakeController

REPOSITORY = "/work/demo-service"

PROFILES = [
    {
        "identifier": "codex",
        "display_name": "Codex",
        "availability": True,
        "metadata": {"model": "gpt-5-codex", "model_args_supported": True},
    },
    {
        "identifier": "hermes-agent",
        "display_name": "Hermes",
        "availability": True,
        "metadata": {"model_args_supported": False},
    },
]


@requires_qt
class NewTaskModelFieldTests(unittest.TestCase):
    def setUp(self):
        from agentops.gui.new_task import NewTaskDialog

        qt_app()
        self.dialog = NewTaskDialog(
            make_context(FakeController(), repository=REPOSITORY), initial_repository=REPOSITORY
        )
        self.dialog._on_agents(PROFILES)
        self.addCleanup(destroy, self.dialog)

    def test_field_is_enabled_only_for_an_explicit_agent(self):
        dialog = self.dialog
        self.assertFalse(dialog._model.isEnabled())
        self.assertEqual(dialog._model.placeholderText(), "Auto (agent default)")
        dialog._explicit.setChecked(True)
        dialog._agent_combo.setCurrentIndex(dialog._agent_combo.findData("codex"))
        self.assertTrue(dialog._model.isEnabled())
        self.assertEqual(dialog._model.placeholderText(), "gpt-5-codex")
        dialog._agent_combo.setCurrentIndex(dialog._agent_combo.findData("hermes-agent"))
        self.assertEqual(dialog._model.placeholderText(), "No model flag declared")
        dialog._auto.setChecked(True)
        self.assertFalse(dialog._model.isEnabled())
        self.assertEqual(dialog._model.placeholderText(), "Auto (agent default)")

    def test_values_and_draft_carry_the_model_only_when_pinned(self):
        dialog = self.dialog
        dialog._explicit.setChecked(True)
        dialog._agent_combo.setCurrentIndex(dialog._agent_combo.findData("codex"))
        dialog._model.setText("provider/model#variant")
        self.assertEqual(dialog.values()["model"], "provider/model#variant")
        self.assertEqual(dialog.draft_values()["model"], "provider/model#variant")
        dialog._auto.setChecked(True)
        self.assertIsNone(dialog.values()["model"])

    def test_model_error_keeps_the_draft_text(self):
        def refuse(*args, **kwargs):
            on_failed = kwargs.get("on_failed")
            if on_failed is not None:
                on_failed("Agent 'codex' does not declare a supported model flag.")
            return False

        dialog = self.dialog
        dialog.ctx = replace(dialog.ctx, start_task=refuse)
        dialog._description.setPlainText("important work")
        dialog._explicit.setChecked(True)
        dialog._agent_combo.setCurrentIndex(dialog._agent_combo.findData("codex"))
        dialog._model.setText("unsupported-model")
        dialog._attempt_start()
        self.assertEqual(dialog._description.toPlainText(), "important work")
        self.assertIn("does not declare a supported model flag", dialog._warning.text())


@requires_qt
class AgentInspectorModelTests(unittest.TestCase):
    def test_table_model_cell_shows_model_and_readiness(self):
        from agentops.gui.views.agents import _format_model

        self.assertEqual(
            _format_model({"model": "gpt-5-codex", "model_args_supported": True}),
            "gpt-5-codex",
        )
        self.assertEqual(
            _format_model({"model": "gpt-5-codex", "model_args_supported": False}),
            "gpt-5-codex (no flag)",
        )
        self.assertEqual(_format_model({"model_args_supported": True}), "default")
        self.assertEqual(_format_model({}), "default (no flag)")

    def test_detail_rows_are_truthful_and_read_only(self):
        from agentops.gui.detail import AgentDetailPanel

        self.assertEqual(AgentDetailPanel._model_of({"metadata": {"model": "sonnet"}}), "sonnet")
        self.assertEqual(AgentDetailPanel._model_of({"metadata": {}}), "agent default")
        self.assertEqual(
            AgentDetailPanel._model_flag_of({"metadata": {"model_args_supported": True}}),
            "supported",
        )
        self.assertEqual(AgentDetailPanel._model_flag_of({"metadata": {}}), "not declared")


if __name__ == "__main__":
    unittest.main()
