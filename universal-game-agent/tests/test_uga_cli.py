"""Unit tests for the unified ``python -m agent.uga`` CLI surface."""

import tests._bootstrap  # noqa: F401

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from agent import uga_config
from agent.uga import (
    DEFAULT_VLM_API_BASE,
    _strip_wrapping_quotes,
    build_parser,
    main,
    normalize_url,
)
from interface.abort import UserAbortError
from interface.guard import AntiCheatRefusal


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


class TestMenuHelpers(unittest.TestCase):
    def test_strip_wrapping_quotes(self):
        self.assertEqual(_strip_wrapping_quotes('"C:\\a b\\g.html"'), "C:\\a b\\g.html")
        self.assertEqual(_strip_wrapping_quotes("'x y'"), "x y")
        self.assertEqual(_strip_wrapping_quotes("  plain  "), "plain")
        self.assertEqual(_strip_wrapping_quotes("\"mismatch'"), "\"mismatch'")
        self.assertEqual(_strip_wrapping_quotes('"'), '"')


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


class _FakeAbort:
    def __init__(self, fire_on_poll=None):
        self.poll_calls = 0
        self._fire_on_poll = fire_on_poll

    def poll(self):
        self.poll_calls += 1
        return self._fire_on_poll is not None and self.poll_calls >= self._fire_on_poll

    def check(self):
        if self.poll():
            raise UserAbortError("aborted by Ctrl+F12")


class _FakeEnv:
    def __init__(self):
        self.url = "https://example.test/game"
        self.title = "Fake Game"
        self.dom_state = {"title": "Fake Game", "text": ""}
        self.supports_dom = False
        self.released = False
        self.closed = False
        self.steps_taken = 0
        self._obs = SimpleNamespace(
            frame=None,
            dom_state=dict(self.dom_state),
            url=self.url,
            step=0,
            ts_ms=0.0,
        )

    def reset(self):
        return self._obs

    def observe(self):
        return self._obs

    def step(self, action):
        self.steps_taken += 1
        self._obs.step += 1
        return self._obs

    def execute(self, action):
        return None

    def wait(self, milliseconds):
        return None

    def release_all(self):
        self.released = True

    def close(self):
        self.closed = True


class _FakeExplorer:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.acted = 0

    def reset(self):
        return None

    def act(self, obs):
        self.acted += 1
        return SimpleNamespace(keys=("ArrowLeft",))

    def describe(self):
        return {"acted": self.acted}


def _fake_onboard_report():
    return SimpleNamespace(
        playfield=None,
        focused=False,
        focus_mode="none",
        controls=SimpleNamespace(
            family=SimpleNamespace(value="keys"),
            keys=("ArrowLeft",),
            canvas_grid=4,
            reason="fake",
        ),
        tempo=SimpleNamespace(tempo="turn_based", window_ms=0, deltas=(), source="frame"),
        notes=(),
        ocr_text=(),
    )


def _fake_patches(env, abort, explorer_factory=None):
    stack = contextlib.ExitStack()
    captures = {}

    def _make_desktop(window, args):
        captures["desktop_window"] = window
        captures["desktop_args"] = args
        return env

    def _make_browser(url, args):
        captures["browser_url"] = url
        captures["browser_args"] = args
        return env

    def _make_explorer(args, abort_arg, ocr_arg):
        captures["explorer_args"] = args
        captures["explorer_abort"] = abort_arg
        captures["explorer_ocr"] = ocr_arg
        explorer = _FakeExplorer(abort=abort_arg, ocr=ocr_arg)
        captures["explorer"] = explorer
        return explorer

    factory = explorer_factory if explorer_factory is not None else _make_explorer
    captures["desktop_env"] = stack.enter_context(
        patch("agent.uga._make_desktop_env", side_effect=_make_desktop)
    )
    captures["browser_env"] = stack.enter_context(
        patch("agent.uga._make_browser_env", side_effect=_make_browser)
    )
    captures["explorer_factory"] = stack.enter_context(
        patch("agent.uga._make_explorer", side_effect=factory)
    )
    captures["make_abort"] = stack.enter_context(patch("agent.uga._make_abort", return_value=abort))
    captures["guard"] = stack.enter_context(
        patch("agent.uga._guard_target", return_value=MagicMock(allowed=True))
    )
    captures["model_factory"] = stack.enter_context(
        patch("agent.uga._model_from_args", return_value=None)
    )
    captures["onboard"] = stack.enter_context(
        patch("agent.uga.onboard", return_value=_fake_onboard_report())
    )
    return stack, captures


class TestInteractiveLauncher(unittest.TestCase):
    def test_quit_q_launches_nothing(self):
        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("builtins.input", side_effect=["q"]),
            patch("agent.uga._make_browser_env") as browser_mock,
            patch("agent.uga._make_desktop_env") as desktop_mock,
            patch("agent.uga._make_explorer") as explorer_mock,
        ):
            code, out = run_cli([])
        self.assertEqual(code, 0)
        self.assertIn("uga - universal game agent", out)
        self.assertIn("[1] Pick open window", out)
        self.assertIn("[2] Browser URL or local file", out)
        self.assertIn("[3] Recent targets", out)
        self.assertIn("current: zero", out)
        self.assertIn("Press Enter to play, q to quit.", out)
        browser_mock.assert_not_called()
        desktop_mock.assert_not_called()
        explorer_mock.assert_not_called()

    def test_play_interactive_flag_launches_menu(self):
        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("builtins.input", side_effect=["q"]),
        ):
            code, out = run_cli(["play", "--interactive"])
        self.assertEqual(code, 0)
        self.assertIn("uga - universal game agent", out)

    def test_mode_change_persists_in_temp_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            with (
                patch.dict(os.environ, {"UGA_CONFIG": str(config_path)}),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["4", "", "", "q"]),
            ):
                code, out = run_cli([])
            self.assertEqual(code, 0, out)
            self.assertEqual(uga_config.load(config_path).mode, "allow-vlm")

    def test_recent_selection_launches_stored_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            cfg = uga_config.UgaConfig(
                recent=[
                    {
                        "kind": "url",
                        "value": "https://example.test/recent",
                        "ts_ms": 1,
                    }
                ]
            )
            uga_config.save(cfg, config_path)
            env = _FakeEnv()
            stack, captures = _fake_patches(env, _FakeAbort())
            with (
                stack,
                patch.dict(os.environ, {"UGA_CONFIG": str(config_path)}),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["3", "1", ""]),
                patch("agent.uga._list_windows", return_value=[]),
            ):
                code, out = run_cli([])
            self.assertEqual(code, 0, out)
            self.assertEqual(captures["browser_url"], "https://example.test/recent")
            self.assertGreaterEqual(captures["explorer"].acted, 1)

    def test_enter_to_play_with_picked_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            env = _FakeEnv()
            stack, captures = _fake_patches(env, _FakeAbort())
            with (
                stack,
                patch.dict(os.environ, {"UGA_CONFIG": str(config_path)}),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["1", "1", ""]),
                patch("agent.uga._list_windows", return_value=[(4242, "My Game")]),
            ):
                code, out = run_cli([])
            self.assertEqual(code, 0, out)
            self.assertEqual(captures["desktop_window"], "My Game")
            guard_call = captures["guard"].call_args
            self.assertEqual(guard_call.args[0], "My Game")
            self.assertEqual(guard_call.args[1], 4242)
            self.assertIn("route: zero-llm -> AdaptiveExplorerAgent (no model, no network)", out)

    def test_enter_to_play_with_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            env = _FakeEnv()
            stack, captures = _fake_patches(env, _FakeAbort())
            with (
                stack,
                patch.dict(os.environ, {"UGA_CONFIG": str(config_path)}),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["2", "https://example.test/game", ""]),
            ):
                code, out = run_cli([])
            self.assertEqual(code, 0, out)
            self.assertEqual(captures["browser_url"], "https://example.test/game")
            self.assertGreaterEqual(captures["explorer"].acted, 1)

    def test_menu_shows_target_and_mode_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            with (
                patch.dict(os.environ, {"UGA_CONFIG": str(config_path)}),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["2", "https://example.test/game", "n", "q"]),
            ):
                code, out = run_cli([])
            self.assertEqual(code, 0, out)
            self.assertIn("Target: (none)  |  Mode: zero", out)
            self.assertIn("Target: url: https://example.test/game  |  Mode: zero", out)

    def test_choice_two_strips_copy_as_path_quotes(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            game = Path(tmp) / "Nations Chess.html"
            game.write_text("<html></html>", encoding="utf-8")
            env = _FakeEnv()
            stack, captures = _fake_patches(env, _FakeAbort())
            with (
                stack,
                patch.dict(os.environ, {"UGA_CONFIG": str(config_path)}),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["2", f'"{game}"', ""]),
            ):
                code, out = run_cli([])
            self.assertEqual(code, 0, out)
            self.assertEqual(captures["browser_url"], game.resolve().as_uri())

    def test_launch_now_n_stays_in_menu(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            env = _FakeEnv()
            stack, captures = _fake_patches(env, _FakeAbort())
            with (
                stack,
                patch.dict(os.environ, {"UGA_CONFIG": str(config_path)}),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["2", "https://example.test/game", "n", "q"]),
            ):
                code, out = run_cli([])
            self.assertEqual(code, 0, out)
            self.assertNotIn("browser_url", captures)
            self.assertEqual(out.count("Target: url: https://example.test/game"), 1)

    def test_mode_vlm_prompts_for_missing_model_config_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            with (
                patch.dict(
                    os.environ,
                    {"UGA_CONFIG": str(config_path), "OPENAI_API_KEY": "sk-secret"},
                    clear=True,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["4", "", "gemma-4-31b-it", "q"]),
            ):
                code, out = run_cli([])
            self.assertEqual(code, 0, out)
            cfg = uga_config.load(config_path)
            self.assertEqual(cfg.api_base, DEFAULT_VLM_API_BASE)
            self.assertEqual(cfg.model_name, "gemma-4-31b-it")
            self.assertIn("OPENAI_API_KEY detected", out)
            self.assertNotIn("sk-secret", out)

    def test_mode_vlm_reports_missing_api_key_without_prompting_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            uga_config.save(
                uga_config.UgaConfig(
                    mode="zero", api_base="https://example.test/v1", model_name="m"
                ),
                config_path,
            )
            with (
                patch.dict(os.environ, {"UGA_CONFIG": str(config_path)}, clear=True),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["4", "q"]),
            ):
                code, out = run_cli([])
            self.assertEqual(code, 0, out)
            self.assertIn("api key: none detected", out)
            self.assertNotIn("API base [", out)

    def test_three_invalid_inputs_exit_two(self):
        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("builtins.input", side_effect=["9", "x", "?"]),
        ):
            code, out = run_cli([])
        self.assertEqual(code, 2)
        self.assertIn("too many invalid inputs", out)

    def test_non_tty_main_exits_two_without_prompting(self):
        with patch("sys.stdin.isatty", return_value=False), patch("builtins.input") as input_mock:
            code, out = run_cli([])
        self.assertEqual(code, 2)
        input_mock.assert_not_called()
        self.assertIn("usage:", out)


class TestPlayModesAbortGuardOcr(unittest.TestCase):
    def test_guard_refusal_exits_three(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            env = _FakeEnv()
            stack, captures = _fake_patches(env, _FakeAbort())
            with (
                stack,
                patch(
                    "agent.uga._guard_target",
                    side_effect=AntiCheatRefusal("refusing to attach (test)"),
                ),
            ):
                code, out = run_cli(
                    [
                        "play",
                        "--window",
                        "Valorant",
                        "--config",
                        str(config_path),
                    ]
                )
            self.assertEqual(code, 3)
            self.assertIn("error: refusing to attach (test)", out)
            captures["desktop_env"].assert_not_called()

    def test_abort_on_step_two_exits_130_and_releases_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            env = _FakeEnv()
            stack, captures = _fake_patches(env, _FakeAbort(fire_on_poll=2))
            with stack:
                code, out = run_cli(
                    [
                        "play",
                        "--url",
                        "https://example.test/game",
                        "--config",
                        str(config_path),
                        "--mode",
                        "zero",
                        "--steps",
                        "5",
                    ]
                )
            self.assertEqual(code, 130, out)
            self.assertIn("aborted by Ctrl+F12", out)
            self.assertTrue(env.released)
            self.assertTrue(env.closed)
            self.assertEqual(env.steps_taken, 1)
            self.assertEqual(captures["explorer"].acted, 1)

    def test_mode_zero_never_touches_model_factory(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            env = _FakeEnv()
            stack, captures = _fake_patches(env, _FakeAbort())
            with stack:
                code, out = run_cli(
                    [
                        "play",
                        "--url",
                        "https://example.test/game",
                        "--config",
                        str(config_path),
                        "--mode",
                        "zero",
                        "--steps",
                        "2",
                    ]
                )
            self.assertEqual(code, 0, out)
            captures["model_factory"].assert_not_called()
            self.assertIn("route: zero-llm -> AdaptiveExplorerAgent (no model, no network)", out)

    def test_mode_default_zero_when_config_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            env = _FakeEnv()
            stack, captures = _fake_patches(env, _FakeAbort())
            with stack:
                code, out = run_cli(
                    [
                        "play",
                        "--url",
                        "https://example.test/game",
                        "--config",
                        str(config_path),
                        "--steps",
                        "1",
                    ]
                )
            self.assertEqual(code, 0, out)
            self.assertEqual(captures["explorer_args"]._resolved_mode, "zero")

    def test_mode_default_from_config_when_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            uga_config.save(uga_config.UgaConfig(mode="allow-vlm"), config_path)
            env = _FakeEnv()
            stack, captures = _fake_patches(env, _FakeAbort())
            with stack:
                code, out = run_cli(
                    [
                        "play",
                        "--url",
                        "https://example.test/game",
                        "--config",
                        str(config_path),
                        "--steps",
                        "1",
                    ]
                )
            self.assertEqual(code, 0, out)
            self.assertEqual(captures["explorer_args"]._resolved_mode, "allow-vlm")

    def test_ocr_absent_passes_none_and_extract_not_reached(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            env = _FakeEnv()
            stack, captures = _fake_patches(env, _FakeAbort())
            with stack, patch("environment.ocr.extract") as extract_mock:
                code, out = run_cli(
                    [
                        "play",
                        "--url",
                        "https://example.test/game",
                        "--config",
                        str(config_path),
                        "--mode",
                        "zero",
                        "--steps",
                        "1",
                    ]
                )
            self.assertEqual(code, 0, out)
            extract_mock.assert_not_called()
            onboard_kwargs = captures["onboard"].call_args.kwargs
            self.assertIsNone(onboard_kwargs["ocr"])
            self.assertIsNone(captures["explorer_ocr"])

    def test_ocr_flag_routes_extract_to_onboard_only_not_explorer(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            env = _FakeEnv()
            stack, captures = _fake_patches(env, _FakeAbort())
            with (
                stack,
                patch("environment.ocr.available", return_value=True),
                patch("environment.ocr.extract") as extract_mock,
            ):
                code, out = run_cli(
                    [
                        "play",
                        "--url",
                        "https://example.test/game",
                        "--config",
                        str(config_path),
                        "--mode",
                        "zero",
                        "--ocr",
                        "--steps",
                        "1",
                    ]
                )
            self.assertEqual(code, 0, out)
            self.assertEqual(
                out.count("ocr: on (local rapidocr, ~2-6 s per full-size frame, step 0 only)"),
                1,
            )
            onboard_kwargs = captures["onboard"].call_args.kwargs
            self.assertIs(onboard_kwargs["ocr"], extract_mock)
            self.assertIsNone(captures["explorer_ocr"])

    def test_ocr_flag_unavailable_warns_once_and_continues(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            env = _FakeEnv()
            stack, captures = _fake_patches(env, _FakeAbort())
            with stack, patch("environment.ocr.available", return_value=False):
                code, out = run_cli(
                    [
                        "play",
                        "--url",
                        "https://example.test/game",
                        "--config",
                        str(config_path),
                        "--mode",
                        "zero",
                        "--ocr",
                        "--steps",
                        "1",
                    ]
                )
            self.assertEqual(code, 0, out)
            self.assertEqual(
                out.count("ocr: rapidocr-onnxruntime not installed; ignoring --ocr"), 1
            )
            self.assertNotIn("ocr: on (local rapidocr", out)
            self.assertIsNone(captures["onboard"].call_args.kwargs["ocr"])

    def test_allow_vlm_without_model_warns_and_continues(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            env = _FakeEnv()
            with (
                patch("agent.uga._make_browser_env", return_value=env),
                patch("agent.uga._make_abort", return_value=_FakeAbort()),
                patch("agent.uga._guard_target", return_value=MagicMock(allowed=True)),
                patch("agent.uga._model_from_args", return_value=None) as model_mock,
                patch("agent.uga.onboard", return_value=_fake_onboard_report()),
                patch("agent.adaptive_explorer.AdaptiveExplorerAgent") as explorer_cls,
                patch.dict(
                    os.environ,
                    {
                        "UGA_MODEL": "",
                        "UGA_API_BASE": "",
                        "OPENAI_MODEL": "",
                        "OPENAI_BASE_URL": "",
                    },
                ),
            ):
                explorer_cls.return_value.act.return_value = SimpleNamespace(keys=("ArrowLeft",))
                code, out = run_cli(
                    [
                        "play",
                        "--url",
                        "https://example.test/game",
                        "--config",
                        str(config_path),
                        "--mode",
                        "allow-vlm",
                        "--steps",
                        "1",
                    ]
                )
            self.assertEqual(code, 0, out)
            self.assertIn("allow-vlm but no model configured", out)
            model_mock.assert_not_called()
            explorer_kwargs = explorer_cls.call_args.kwargs
            self.assertFalse(explorer_kwargs["allow_vlm"])
            self.assertNotIn("escalation", explorer_kwargs)

    def test_play_without_target_is_usage_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, _out = run_cli(["play", "--config", str(Path(tmp) / "config.json")])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
