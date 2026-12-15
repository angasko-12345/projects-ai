"""Unit tests for the unified ``python -m agent.uga`` CLI surface."""

try:
    from . import _bootstrap  # noqa: F401 - sys.path bootstrap side effect
except ImportError:
    import _bootstrap  # noqa: F401

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from agent.uga import build_parser, main, normalize_url


def run_cli(argv):
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
        try:
            code = main(argv)
        except SystemExit as exc:
            code = exc.code
    return code, buffer.getvalue()


class TestNormalizeUrl(unittest.TestCase):
    def test_http_and_file_urls_pass_through(self):
        for url in (
            "https://www.2048.org/",
            "http://example.test/game",
            "file:///tmp/game.html",
            "about:blank",
        ):
            self.assertEqual(normalize_url(url), url)

    def test_existing_file_becomes_file_uri(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "game.html"
            path.write_text("<html></html>", encoding="utf-8")
            self.assertEqual(normalize_url(str(path)), path.resolve().as_uri())

    def test_bare_domain_gets_https(self):
        self.assertEqual(normalize_url("www.2048.org"), "https://www.2048.org")
        self.assertEqual(normalize_url("example.test/game"), "https://example.test/game")

    def test_missing_html_file_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                normalize_url(str(Path(tmp) / "missing.html"))

    def test_empty_value_rejected(self):
        for value in ("", "   ", None):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    normalize_url(value)


class TestParser(unittest.TestCase):
    def test_play_defaults(self):
        args = build_parser().parse_args(["play", "--url", "https://example.test"])
        self.assertEqual(args.command, "play")
        self.assertEqual(args.timeout, 60.0)
        self.assertEqual(args.steps, 20)
        self.assertEqual(args.tempo_checks, 2)
        self.assertEqual(args.tempo_check_ms, 750)
        self.assertFalse(args.headed)
        self.assertTrue(args.image)

    def test_play_accepts_timeout_and_no_image(self):
        args = build_parser().parse_args(
            ["play", "--url", "x", "--timeout", "12.5", "--no-image", "--channel", "msedge"]
        )
        self.assertEqual(args.timeout, 12.5)
        self.assertFalse(args.image)
        self.assertEqual(args.channel, "msedge")

    def test_play_rejects_bad_timeout(self):
        with self.assertRaises(SystemExit):
            build_parser().parse_args(["play", "--url", "x", "--timeout", "0"])

    def test_record_and_skills_parse(self):
        record = build_parser().parse_args(["record", "--url", "x", "--steps", "3"])
        self.assertEqual(record.steps, 3)
        self.assertTrue(record.headed)
        register = build_parser().parse_args(
            ["skills", "register", "--name", "demo", "--checkpoint", "x.pt"]
        )
        self.assertEqual(register.skills_command, "register")
        self.assertEqual(register.name, "demo")


class TestSkillsCommand(unittest.TestCase):
    def test_register_list_match_remove(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = str(Path(tmp) / "skills.json")
            code, out = run_cli(
                [
                    "skills",
                    "register",
                    "--registry",
                    registry,
                    "--name",
                    "demo",
                    "--checkpoint",
                    "checkpoints/demo.pt",
                    "--pattern",
                    "*demo*",
                    "--keys",
                    "ArrowLeft",
                    "--action-keys",
                    "",
                    "--action-keys",
                    "ArrowLeft",
                    "--action-name",
                    "NOOP",
                    "--action-name",
                    "LEFT",
                ]
            )
            self.assertEqual(code, 0, out)
            self.assertIn("registered", out)

            code, out = run_cli(["skills", "list", "--registry", registry])
            self.assertEqual(code, 0)
            self.assertIn("demo", out)
            self.assertIn("MISSING", out)

            code, out = run_cli(
                ["skills", "match", "--registry", registry, "--url", "https://example.test/demo"]
            )
            self.assertEqual(code, 0)
            self.assertIn("demo", out)

            code, out = run_cli(["skills", "remove", "--registry", registry, "--name", "demo"])
            self.assertEqual(code, 0)
            self.assertIn("removed", out)

            code, _ = run_cli(["skills", "remove", "--registry", registry, "--name", "demo"])
            self.assertEqual(code, 1)

    def test_match_without_skill_returns_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = run_cli(
                [
                    "skills",
                    "match",
                    "--registry",
                    str(Path(tmp) / "skills.json"),
                    "--url",
                    "https://example.test/nothing",
                ]
            )
        self.assertEqual(code, 1)
        self.assertIn("no skill matches", out)

    def test_malformed_registry_is_a_clean_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "skills.json"
            path.write_text("{nope", encoding="utf-8")
            code, out = run_cli(["skills", "list", "--registry", str(path)])
        self.assertEqual(code, 2)
        self.assertIn("error:", out)


if __name__ == "__main__":
    unittest.main()
