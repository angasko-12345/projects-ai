import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace

from agent_bridge.cli import main
from agent_bridge.compat import doctor

PRODUCT_ROOT = Path(__file__).resolve().parent.parent


def _temp_dir(test_case):
    tmp_root = Path(r"D:\tmp")
    kwargs = {"dir": str(tmp_root)} if tmp_root.is_dir() else {}
    tmp = tempfile.TemporaryDirectory(**kwargs)
    test_case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


def _fake_run(stdout="", stderr="", error=None):
    def run(args, **kwargs):
        if error is not None:
            raise error
        return SimpleNamespace(stdout=stdout, stderr=stderr)

    return run


def _agent(result, name):
    return next(agent for agent in result["agents"] if agent["name"] == name)


class CompatDoctorTests(unittest.TestCase):
    def test_found_with_version_parsed(self):
        home = _temp_dir(self)
        result = doctor(
            home=home,
            appdata=home / "Roaming",
            which_fn=lambda name: r"C:\fake\opencode.EXE",
            run_fn=_fake_run(stdout="opencode 1.18.33\nmore output\n"),
        )
        agent = _agent(result, "opencode")
        self.assertTrue(agent["found"])
        self.assertEqual(agent["binary_path"], "C:/fake/opencode.EXE")
        self.assertEqual(agent["resolved_path"], "C:/fake/opencode.EXE")
        self.assertFalse(agent["shim_resolved"])
        self.assertEqual(agent["version"], "1.18.33")
        self.assertEqual(agent["version_raw"], "opencode 1.18.33")
        self.assertIn("generated_at", result)

    def test_not_found_all_nulls_no_exception(self):
        home = _temp_dir(self)

        def run_must_not_be_called(args, **kwargs):
            raise AssertionError("probe must not run when binary is missing")

        result = doctor(
            home=home,
            appdata=home / "Roaming",
            which_fn=lambda name: None,
            run_fn=run_must_not_be_called,
        )
        self.assertEqual(
            [a["name"] for a in result["agents"]],
            [
                "opencode",
                "codex",
                "agy",
                "claude",
                "gemini",
                "cursor",
                "windsurf",
                "cline",
                "roo",
                "kilo",
                "goose",
                "copilot-cli",
                "copilot-vscode",
                "antigravity-ide",
                "aider",
            ],
        )
        for agent in result["agents"]:
            self.assertFalse(agent["found"], agent)
            self.assertIsNone(agent["binary_path"], agent)
            self.assertIsNone(agent["resolved_path"], agent)
            self.assertFalse(agent["shim_resolved"], agent)
            self.assertIsNone(agent["version"], agent)
            self.assertIsNone(agent["version_raw"], agent)

    def test_ps1_shim_resolves_to_sibling_cmd(self):
        home = _temp_dir(self)
        bin_dir = home / "bin"
        bin_dir.mkdir()
        ps1 = bin_dir / "opencode.ps1"
        cmd = bin_dir / "opencode.cmd"
        ps1.write_text("@echo off\n", encoding="utf-8")
        cmd.write_text("@echo off\n", encoding="utf-8")
        result = doctor(
            home=home,
            appdata=home / "Roaming",
            which_fn=lambda name: str(ps1),
            run_fn=_fake_run(stdout="1.18.33\n"),
        )
        agent = _agent(result, "opencode")
        self.assertEqual(agent["binary_path"], ps1.as_posix())
        self.assertEqual(agent["resolved_path"], cmd.as_posix())
        self.assertTrue(agent["shim_resolved"])

    def test_ps1_without_sibling_keeps_path_and_notes(self):
        home = _temp_dir(self)
        ps1 = home / "codex.ps1"
        ps1.write_text("@echo off\n", encoding="utf-8")
        result = doctor(
            home=home,
            appdata=home / "Roaming",
            which_fn=lambda name: str(ps1),
            run_fn=_fake_run(stdout="codex 0.1.0\n"),
        )
        agent = _agent(result, "codex")
        self.assertEqual(agent["resolved_path"], ps1.as_posix())
        self.assertFalse(agent["shim_resolved"])
        self.assertIn("ps1-shim-unresolved", agent["notes"])

    def test_run_oserror_gives_null_version_doctor_still_returns(self):
        home = _temp_dir(self)
        result = doctor(
            home=home,
            appdata=home / "Roaming",
            which_fn=lambda name: r"C:\fake\codex.exe",
            run_fn=_fake_run(error=OSError("boom")),
        )
        agent = _agent(result, "codex")
        self.assertTrue(agent["found"])
        self.assertIsNone(agent["version"])
        self.assertIsNone(agent["version_raw"])

    def test_opencode_version_floor_and_code_mode(self):
        home = _temp_dir(self)
        cases = [
            ("opencode 1.17.9", False, False),
            ("opencode 1.18.33", True, False),
            ("opencode 2.0.1", True, True),
        ]
        for stdout, floor_ok, is_2x in cases:
            with self.subTest(stdout=stdout):
                result = doctor(
                    home=home,
                    appdata=home / "Roaming",
                    which_fn=lambda name: r"C:\fake\opencode.exe",
                    run_fn=_fake_run(stdout=stdout + "\n"),
                )
                agent = _agent(result, "opencode")
                self.assertEqual(agent["version_floor_ok"], floor_ok)
                self.assertEqual(agent["code_mode"], "unknown")
                if is_2x:
                    self.assertIn("opencode-2x-detected", agent["notes"])
                else:
                    self.assertNotIn("opencode-2x-detected", agent["notes"])
                codex = _agent(result, "codex")
                self.assertIsNone(codex["version_floor_ok"])
                self.assertIsNone(codex["code_mode"])

    def test_config_candidates_exists_flags(self):
        home = _temp_dir(self)
        project = _temp_dir(self)
        seeded = home / ".config" / "opencode" / "opencode.json"
        seeded.parent.mkdir(parents=True)
        seeded.write_text("{}", encoding="utf-8")
        seeded_project = project / ".codex" / "config.toml"
        seeded_project.parent.mkdir(parents=True)
        seeded_project.write_text("", encoding="utf-8")

        result = doctor(
            home=home,
            project=project,
            appdata=home / "Roaming",
            which_fn=lambda name: None,
        )
        opencode = _agent(result, "opencode")
        by_path = {c["path"]: c for c in opencode["config_candidates"]}
        self.assertTrue(by_path[seeded.as_posix()]["exists"])
        self.assertEqual(by_path[seeded.as_posix()]["scope"], "user")
        jsonc = (home / ".config" / "opencode" / "opencode.jsonc").as_posix()
        self.assertFalse(by_path[jsonc]["exists"])
        project_candidates = [
            c for c in opencode["config_candidates"] if c["scope"] == "project"
        ]
        self.assertEqual(len(project_candidates), 4)

        codex = _agent(result, "codex")
        codex_by_path = {c["path"]: c for c in codex["config_candidates"]}
        self.assertTrue(codex_by_path[seeded_project.as_posix()]["exists"])

        agy = _agent(result, "agy")
        scopes = [c["scope"] for c in agy["config_candidates"]]
        self.assertIn("user-legacy-roaming", scopes)

    def test_project_candidates_omitted_without_project(self):
        home = _temp_dir(self)
        result = doctor(
            home=home, appdata=home / "Roaming", which_fn=lambda name: None
        )
        for agent in result["agents"]:
            self.assertTrue(
                all(c["scope"] != "project" for c in agent["config_candidates"]), agent
            )

    def test_doctor_creates_no_files(self):
        home = _temp_dir(self)
        project = _temp_dir(self)
        seeded = home / ".claude.json"
        seeded.write_text("{}", encoding="utf-8")

        def snapshot(root):
            return sorted(
                str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()
            )

        before_home = snapshot(home)
        before_project = snapshot(project)
        doctor(
            home=home,
            project=project,
            appdata=home / "Roaming",
            which_fn=lambda name: None,
        )
        self.assertEqual(snapshot(home), before_home)
        self.assertEqual(snapshot(project), before_project)

    def test_cli_unknown_agent_exits_1(self):
        err = io.StringIO()
        with redirect_stderr(err):
            code = main(["compat", "doctor", "--agent", "nope"])
        self.assertEqual(code, 1)
        self.assertIn("unknown agent", err.getvalue())

    def test_cli_smoke_subprocess(self):
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "agent_bridge",
                "compat",
                "doctor",
                "--agent",
                "opencode",
            ],
            cwd=str(PRODUCT_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(len(payload["agents"]), 1)
        self.assertEqual(payload["agents"][0]["name"], "opencode")


if __name__ == "__main__":
    unittest.main()
