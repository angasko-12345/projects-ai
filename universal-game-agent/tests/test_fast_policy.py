"""Tests for the Tier 2 fast policy, frame stack and checkpoint contract."""

try:
    from . import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect
except ImportError:  # run as script or discovered top-level: no package context
    import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

try:
    import torch
except ImportError:  # pragma: no cover - torch is optional in this repo
    torch = None

if torch is not None:
    from agent.fast_policy import (
        FastPolicyAgent,
        FastPolicyNet,
        FrameStack,
        build_parser,
        main,
    )
    from environment.browser_env import KeyAction, Observation, browser_available
    from environment.browser_tetris import (
        ACTION_KEYS,
        ACTION_NAMES,
        DEFAULT_TETRIS_HTML,
        TetrisBrowserEnv,
        tetris_action_index,
        tetris_key_action,
    )


def rgb_frame(value=128, shape=(100, 100, 3)):
    frame = np.zeros(shape, dtype=np.uint8)
    frame[:, :] = value
    return frame


@unittest.skipIf(torch is None, "torch not installed")
class TestFrameStack(unittest.TestCase):
    def test_reset_repeats_first_frame(self):
        stack = FrameStack(k=4, size=8)
        array = stack.reset(rgb_frame(255, (10, 10, 3)))
        self.assertEqual(array.shape, (4, 8, 8))
        self.assertEqual(array.dtype, np.float32)
        self.assertTrue(np.all(array == 1.0))

    def test_push_keeps_newest_frames(self):
        stack = FrameStack(k=4, size=8)
        stack.reset(rgb_frame(255, (10, 10, 3)))
        array = stack.push(rgb_frame(0, (10, 10, 3)))
        self.assertTrue(np.all(array[:3] == 1.0))
        self.assertTrue(np.all(array[3] == 0.0))

    def test_requires_reset_first(self):
        with self.assertRaises(RuntimeError):
            FrameStack().array()

    def test_invalid_config(self):
        for kwargs in ({"k": 0}, {"k": -1}, {"size": 0}, {"k": True}):
            with self.assertRaises(ValueError, msg=repr(kwargs)):
                FrameStack(**kwargs)


@unittest.skipIf(torch is None, "torch not installed")
class TestFastPolicyNet(unittest.TestCase):
    def test_forward_shape_and_config(self):
        net = FastPolicyNet(num_actions=7)
        logits = net(torch.zeros(2, 4, 84, 84))
        self.assertEqual(tuple(logits.shape), (2, 7))
        self.assertEqual(net.config["num_actions"], 7)

    def test_wrong_shape_rejected(self):
        net = FastPolicyNet()
        with self.assertRaises(ValueError):
            net(torch.zeros(2, 3, 84, 84))
        with self.assertRaises(ValueError):
            net(torch.zeros(2, 4, 64, 64))

    def test_invalid_config(self):
        with self.assertRaises(ValueError):
            FastPolicyNet(num_actions=0)
        with self.assertRaises(ValueError):
            FastPolicyNet(in_channels=True)


@unittest.skipIf(torch is None, "torch not installed")
class TestFastPolicyAgent(unittest.TestCase):
    def _agent(self):
        net = FastPolicyNet()
        return FastPolicyAgent(net, FrameStack(), lambda index: tetris_key_action(index))

    def test_act_returns_key_action_and_timing(self):
        agent = self._agent()
        action = agent.act(Observation(frame=rgb_frame()))
        self.assertIsInstance(action, KeyAction)
        self.assertIn(action, [tetris_key_action(i) for i in range(7)])
        self.assertIsNotNone(agent.last_inference_ms)
        self.assertGreaterEqual(agent.last_inference_ms, 0.0)

    def test_pixel_only_contract(self):
        agent = self._agent()
        with self.assertRaises(ValueError):
            agent.act(Observation(frame=None, dom_state={"score": 1}))
        first = agent.act(Observation(frame=rgb_frame(10), dom_state={"hint": "left"}))
        agent.reset()
        second = agent.act(Observation(frame=rgb_frame(10), dom_state={"hint": "right"}))
        self.assertEqual(first, second)  # dom_state is never consulted

    def test_reset_clears_stack(self):
        agent = self._agent()
        first = agent.act(Observation(frame=rgb_frame(20)))
        agent.act(Observation(frame=rgb_frame(200)))
        agent.reset()
        again = agent.act(Observation(frame=rgb_frame(20)))
        self.assertEqual(first, again)
        self.assertIsNotNone(agent.last_inference_ms)
        agent.reset()
        self.assertIsNone(agent.last_inference_ms)

    def test_checkpoint_roundtrip_is_weights_only_safe(self):
        agent = self._agent()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.pt"
            agent.save_checkpoint(
                path, action_names=ACTION_NAMES, action_keys=ACTION_KEYS, metrics={"accuracy": 0.5}
            )
            payload = torch.load(path, weights_only=True)
            self.assertIsInstance(payload["model_config"]["num_actions"], int)
            self.assertIsInstance(payload["action_keys"], list)
            self.assertIsInstance(payload["action_keys"][0], list)
            self.assertTrue(all(isinstance(key, str) for key in payload["action_keys"][6]))
            loaded = FastPolicyAgent.from_checkpoint(path)
            obs = Observation(frame=rgb_frame())
            self.assertEqual(agent.act(obs), loaded.act(obs))

    def test_checkpoint_without_action_keys_needs_decoder(self):
        agent = self._agent()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.pt"
            agent.save_checkpoint(path)
            with self.assertRaises(ValueError):
                FastPolicyAgent.from_checkpoint(path)
            loaded = FastPolicyAgent.from_checkpoint(
                path, action_decoder=lambda index: KeyAction(keys=(" ",))
            )
            self.assertEqual(loaded.act(Observation(frame=rgb_frame())), KeyAction(keys=(" ",)))

    def test_checkpoint_needs_config(self):
        agent = FastPolicyAgent(torch.nn.Linear(2, 2), FrameStack(), lambda index: KeyAction())
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                agent.save_checkpoint(Path(tmp) / "plain.pt")

    def test_cpu_inference_latency_budget(self):
        agent = self._agent()
        obs = Observation(frame=rgb_frame())
        for _ in range(5):
            agent.act(obs)  # warm up lazy kernels
        timings = []
        for _ in range(30):
            agent.act(obs)
            timings.append(agent.last_inference_ms)
        mean = float(np.mean(timings))
        p95 = float(np.percentile(timings, 95))
        self.assertLess(mean, 20.0, f"mean {mean:.2f} ms")
        self.assertLess(p95, 20.0, f"p95 {p95:.2f} ms")


@unittest.skipIf(torch is None, "torch not installed")
@unittest.skipUnless(browser_available(), "Playwright with a usable browser is not installed")
class TestLiveFastPolicy(unittest.TestCase):
    def test_agent_steps_real_tetris_frames(self):
        from environment.browser_env import BrowserUnavailableError

        env = TetrisBrowserEnv(
            html_path=DEFAULT_TETRIS_HTML,
            seed=1,
            bot=False,
            paused=True,
            viewport=(500, 460),
            headless=True,
        )
        net = FastPolicyNet()
        with torch.no_grad():  # force HARD_DROP so the page visibly reacts
            net.head[-1].bias.fill_(0.0)
            net.head[-1].bias[6] = 10.0
        agent = FastPolicyAgent(net, FrameStack(), lambda index: tetris_key_action(index))
        try:
            try:
                obs, _ = env.reset()
            except BrowserUnavailableError as exc:
                self.skipTest(str(exc))
            before = env.page_state()
            timings = []
            for _ in range(8):
                action = agent.act(obs)
                index = tetris_action_index(action)
                obs, _, terminated, truncated, _ = env.step(index)
                env.advance(2)
                obs = env.observe()
                timings.append(agent.last_inference_ms)
                if terminated or truncated:
                    break
            after = env.page_state()
            self.assertEqual(obs.frame.shape, (400, 200, 3))
            self.assertNotEqual(before["matrix"], after["matrix"])
            self.assertLess(float(np.mean(timings)), 20.0)
        finally:
            env.close()


@unittest.skipIf(torch is None, "torch not installed")
class TestFastPolicyCli(unittest.TestCase):
    def test_parser_defaults(self):
        args = build_parser().parse_args(["--checkpoint", "policy.pt"])
        self.assertEqual(args.checkpoint, "policy.pt")
        self.assertEqual(Path(args.html), DEFAULT_TETRIS_HTML)
        self.assertEqual(args.seed, 0)
        self.assertEqual(args.steps, 200)
        self.assertEqual(args.tick_ms, 50)
        self.assertFalse(args.headed)
        self.assertIsNone(args.channel)

    def test_checkpoint_flag_is_required(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                build_parser().parse_args([])
        self.assertEqual(caught.exception.code, 2)

    def test_rejects_non_positive_numbers(self):
        for argv in (
            ["--checkpoint", "x.pt", "--steps", "0"],
            ["--checkpoint", "x.pt", "--tick-ms", "0"],
        ):
            with self.subTest(argv=argv):
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as caught:
                        build_parser().parse_args(argv)
                self.assertEqual(caught.exception.code, 2)

    def test_help_exits_zero(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            with self.assertRaises(SystemExit) as caught:
                main(["--help"])
        self.assertEqual(caught.exception.code, 0)
        output = stdout.getvalue()
        self.assertIn("--checkpoint", output)
        self.assertIn("--tick-ms", output)

    def test_missing_checkpoint_exits_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.pt"
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = main(["--checkpoint", str(missing)])
            self.assertEqual(code, 2)
            self.assertIn("checkpoint not found", stderr.getvalue())

    def test_module_help_smoke(self):
        result = subprocess.run(
            [sys.executable, "-m", "agent.fast_policy", "--help"],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--checkpoint", result.stdout)


@unittest.skipIf(torch is None, "torch not installed")
@unittest.skipUnless(browser_available(), "Playwright with a usable browser is not installed")
class TestLiveFastPolicyCli(unittest.TestCase):
    def test_main_plays_live_tetris(self):
        agent = FastPolicyAgent(
            FastPolicyNet(), FrameStack(), lambda index: tetris_key_action(index)
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.pt"
            agent.save_checkpoint(path, action_names=ACTION_NAMES, action_keys=ACTION_KEYS)
            stdout = io.StringIO()
            stderr = io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = main(
                    [
                        "--checkpoint",
                        str(path),
                        "--steps",
                        "4",
                        "--tick-ms",
                        "10",
                        "--channel",
                        "msedge",
                    ]
                )
            if code == 2 and "browser unavailable" in stderr.getvalue():
                self.skipTest(stderr.getvalue())
            self.assertEqual(code, 0, stderr.getvalue())
            self.assertIn("mean_inference_ms", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
