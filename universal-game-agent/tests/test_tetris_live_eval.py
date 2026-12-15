"""Tests for live Edge Tetris validation: mirror replay offline, parity live."""

try:
    from . import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect
except ImportError:  # run as script or discovered top-level: no package context
    import _bootstrap  # noqa: F401

import tempfile
import unittest
from pathlib import Path

try:
    import torch
except ImportError:  # pragma: no cover - torch is optional in this repo
    torch = None

from training.tetris_live_eval import main, replay_mirror
from training.tetris_teacher import TetrisGame

if torch is not None:
    from agent.fast_policy import FastPolicyAgent, FastPolicyNet, FrameStack
    from environment.browser_env import KeyAction, browser_available
    from environment.browser_tetris import ACTION_KEYS, ACTION_NAMES
    from training.tetris_live_eval import evaluate


class TestMirrorReplay(unittest.TestCase):
    def test_replay_matches_a_direct_game(self):
        actions = [2, 3, 6, 1, 6, 4, 6, 2, 2, 6, 0, 6]
        gravity_every = 4
        game = TetrisGame(seed=7)
        for index, action in enumerate(actions):
            game.apply_action(action)
            if (index + 1) % gravity_every == 0:
                game.gravity()
        replayed = replay_mirror(actions, seed=7, gravity_every=gravity_every)
        self.assertEqual(replayed["lines"], game.lines)
        self.assertEqual(replayed["score"], game.score)

    def test_replay_is_deterministic(self):
        actions = [1, 2, 3, 6] * 8
        first = replay_mirror(actions, seed=3, gravity_every=8)
        second = replay_mirror(actions, seed=3, gravity_every=8)
        self.assertEqual(first, second)
        other = replay_mirror(actions, seed=4, gravity_every=8)
        self.assertNotEqual(first, other)

    def test_replay_rejects_bad_gravity(self):
        with self.assertRaises(ValueError):
            replay_mirror([], seed=0, gravity_every=0)

    def test_cli_parses(self):
        with self.assertRaises(SystemExit):
            main(["--checkpoint", "missing.pt", "--mode", "nope"])


@unittest.skipIf(torch is None, "torch not installed")
@unittest.skipUnless(browser_available(), "Playwright with a usable browser is not installed")
class TestLiveLockedParity(unittest.TestCase):
    def test_short_locked_episode_has_exact_parity(self):
        with tempfile.TemporaryDirectory() as tmp:
            agent = FastPolicyAgent(
                FastPolicyNet(),
                FrameStack(),
                lambda index: KeyAction(keys=ACTION_KEYS[index]),
            )
            checkpoint = agent.save_checkpoint(
                Path(tmp) / "policy.pt", action_names=ACTION_NAMES, action_keys=ACTION_KEYS
            )
            report = evaluate(
                checkpoint,
                seeds=[0],
                mode="locked",
                max_actions_locked=16,
                gravity_every=8,
                headless=True,
            )
            self.assertEqual(len(report["episodes"]), 1)
            episode = report["episodes"][0]
            self.assertEqual(episode["mode"], "locked")
            self.assertEqual(episode["actions"], 16)
            self.assertTrue(episode["parity"], episode)
            self.assertTrue(report["all_locked_parity"])


if __name__ == "__main__":
    unittest.main()
