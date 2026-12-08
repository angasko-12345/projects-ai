"""Regression tests for the Windows packaging temp-dir / integrity-label fixes.

``AgentOps.spec`` carried ``runtime_tmpdir=""``: PyInstaller embeds that as an
empty ``pyi-runtime-tmpdir`` option, the onefile bootloader resolves it to the
current working directory, overwrites ``TEMP``/``TMP``, and extracts ``_MEI*``
into the cwd (failing outright when the cwd is not writable at the exe's
integrity level). It must be ``None`` so the system temp directory is used.

A build tree under an explicit Low mandatory label also passes that label by
inheritance to ``dist/AgentOps.exe``; launching it runs the bootloader at Low
integrity, which cannot write up into a Medium system temp. The build script
therefore strips Low to Medium after building (fail-open), verified with a
fake ``icacls`` runner -- no real ACLs are touched here.

Smoke helpers exercised here are the pure seams (stable-window polling with a
fake finder/clock, tolerant temp-tree deletion with a fake rmtree).
"""

from __future__ import annotations

import ast
import importlib.util
import subprocess
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def load_script(name: str):
    """Import a ``scripts/*.py`` module (scripts/ is not a package)."""
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def spec_runtime_tmpdir(spec_path: Path):
    """Return the AST node for the ``runtime_tmpdir=`` keyword in ``EXE(...)``."""
    tree = ast.parse(spec_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "EXE":
            for keyword in node.keywords:
                if keyword.arg == "runtime_tmpdir":
                    return keyword.value
    return None


class SpecRuntimeTmpdirTests(unittest.TestCase):
    def test_release_spec_uses_none_not_empty_string(self):
        value = spec_runtime_tmpdir(ROOT / "AgentOps.spec")
        self.assertIsNotNone(value, "AgentOps.spec EXE() must set runtime_tmpdir")
        self.assertIsInstance(value, ast.Constant)
        self.assertIsNone(
            value.value,
            "runtime_tmpdir='' embeds an empty pyi-runtime-tmpdir option that "
            "extracts _MEI* into the cwd; None uses the system temp directory",
        )

    def test_debug_spec_also_uses_none(self):
        value = spec_runtime_tmpdir(ROOT / "AgentOpsDebug.spec")
        self.assertIsNotNone(value)
        self.assertIsInstance(value, ast.Constant)
        self.assertIsNone(value.value)


class _FakeRun:
    """Fake subprocess.run returning queued CompletedProcesses; records calls."""

    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def __call__(self, args, **_kwargs):
        self.calls.append(list(args))
        stdout = self.outputs.pop(0) if self.outputs else ""
        return subprocess.CompletedProcess(args, 0, stdout=stdout, stderr="")


class StripLowIntegrityLabelTests(unittest.TestCase):
    """The build post-step: Low -> Medium via icacls, fail-open."""

    def setUp(self):
        self.build = load_script("build_windows_exe")
        patcher = mock.patch.object(self.build.sys, "platform", "win32")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_strips_low_label_with_setintegritylevel_medium(self):
        fake = _FakeRun(
            [
                "x Mandatory Label\\Low Mandatory Level:(I)(NW)",
                "",
                "x Mandatory Label\\Medium Mandatory Level:(NW)",
            ]
        )
        exe = ROOT / "dist" / "AgentOps.exe"
        self.assertTrue(self.build.strip_low_integrity_label(exe, run=fake))
        self.assertEqual(fake.calls[1], ["icacls", str(exe), "/setintegritylevel", "Medium"])

    def test_no_strip_when_label_is_not_low(self):
        fake = _FakeRun(["x Mandatory Label\\Medium Mandatory Level:(NW)"])
        exe = ROOT / "dist" / "AgentOps.exe"
        self.assertTrue(self.build.strip_low_integrity_label(exe, run=fake))
        self.assertEqual(len(fake.calls), 1, "must not call icacls when nothing is Low")

    def test_strip_failure_is_fail_open_false_not_exception(self):
        def failing_run(args, **_kwargs):
            if "/setintegritylevel" in args:
                return subprocess.CompletedProcess(args, 1, stdout="", stderr="denied")
            return subprocess.CompletedProcess(
                args, 0, stdout="x Mandatory Label\\Low Mandatory Level:(I)(NW)", stderr=""
            )

        exe = ROOT / "dist" / "AgentOps.exe"
        self.assertFalse(self.build.strip_low_integrity_label(exe, run=failing_run))

    def test_mandatory_label_lines_filters_output(self):
        fake = _FakeRun(["a\nMandatory Label\\Low Mandatory Level:(I)(NW)\nb"])
        exe = ROOT / "dist" / "AgentOps.exe"
        lines = self.build.mandatory_label_lines(exe, run=fake)
        self.assertEqual(len(lines), 1)
        self.assertIn("Low Mandatory", lines[0])


class SmokeHelperTests(unittest.TestCase):
    def setUp(self):
        self.smoke = load_script("smoke_windows_exe")

    def test_environment_sets_temp_and_tmp(self):
        with mock.patch.dict("os.environ", {"TEMP": "C:/old-temp", "TMP": "C:/old-tmp"}):
            env = self.smoke.python_free_environment(Path("C:/appdata"), temp=Path("D:/tmp/x"))
        self.assertEqual(env["TEMP"], str(Path("D:/tmp/x")))
        self.assertEqual(env["TMP"], str(Path("D:/tmp/x")))
        self.assertEqual(env["APPDATA"], str(Path("C:/appdata")))

    def test_stable_window_waits_for_same_hwnd(self):
        # Transient hwnd 1 appears, is replaced by hwnd 2, which then persists.
        sequence = iter([None, 1, 1, 2, 2, 2, 2])
        clock = {"now": 0.0}

        def fake_find(_title, _exe):
            return next(sequence, 2)

        def fake_sleep(seconds):
            clock["now"] += seconds

        handle = self.smoke.wait_for_stable_window(
            "AgentOps.exe",
            timeout=30,
            stable_for=0.75,
            find=fake_find,
            sleep=fake_sleep,
            monotonic=lambda: clock["now"],
        )
        self.assertEqual(handle, 2)

    def test_remove_temp_tree_retries_then_succeeds(self):
        calls = {"count": 0}
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "ws"
            target.mkdir()

            def rmtree_ok_on_third(path):
                calls["count"] += 1
                if calls["count"] >= 3:
                    Path(path).rmdir()

            self.assertTrue(
                self.smoke.remove_temp_tree(
                    target, attempts=5, rmtree=rmtree_ok_on_third, sleep=lambda _s: None
                )
            )
            self.assertFalse(target.exists())

    def test_remove_temp_tree_never_raises_when_stuck(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "ws"
            target.mkdir()

            def stuck(_path):
                raise PermissionError("still locked")

            self.assertFalse(
                self.smoke.remove_temp_tree(target, attempts=2, rmtree=stuck, sleep=lambda _s: None)
            )


if __name__ == "__main__":
    unittest.main()
