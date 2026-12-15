"""Tests for Breakout PPO: rollout, eval schedule, checkpoint metadata, smoke."""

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

if torch is not None:
    from training.breakout_ppo import (
        BreakoutPPOConfig,
        BreakoutRollout,
        evaluate_actor,
        random_baseline,
        train_ppo,
    )
    from training.breakout_mirror import ACTION_KEYS, ACTION_NAMES
    from agent.fast_policy import FastPolicyAgent
    from environment.browser_env import KeyAction, Observation
    import numpy as np


@unittest.skipIf(torch is None, "torch not installed")
class TestBreakoutPPO(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def _config(self, **overrides):
        values = {
            "out": self.tmp / "ppo.pt",
            "iterations": 2,
            "steps": 16,
            "epochs": 1,
            "minibatch": 8,
            "eval_at": (1,),
            "eval_episodes": 2,
            "eval_max_decisions": 20,
            "seed": 0,
        }
        values.update(overrides)
        return BreakoutPPOConfig(**values)

    def test_rollout_shapes_and_rewards(self):
        rollout = BreakoutRollout(seed=0, max_decisions=30)
        observation = rollout.reset()
        self.assertEqual(observation.shape, (4, 84, 84))
        seen = set()
        for _ in range(20):
            observation, reward, done, info = rollout.step(0)
            self.assertEqual(observation.shape, (4, 84, 84))
            self.assertIsInstance(reward, float)
            self.assertIsInstance(done, bool)
            self.assertIn("terminated", info)
            seen.add(reward)
            if done:
                observation = rollout.reset()
        self.assertLessEqual(seen, {0.0, 1.0, -1.0, 2.0, -2.0, 3.0})

    def test_random_baseline_protocol(self):
        report = random_baseline(episodes=2, max_decisions=30, seed=100)
        self.assertEqual(len(report["bricks"]), 2)
        self.assertGreaterEqual(report["mean_bricks"], 0.0)
        again = random_baseline(episodes=2, max_decisions=30, seed=100)
        self.assertEqual(report, again)

    def test_evaluate_actor_shape(self):
        from agent.fast_policy import FastPolicyNet

        report = evaluate_actor(FastPolicyNet(num_actions=3), episodes=1, max_decisions=5, seed=0)
        self.assertEqual(report["episodes"], 1)
        self.assertEqual(len(report["bricks"]), 1)

    def test_eval_schedule_and_checkpoint_metadata(self):
        report = train_ppo(self._config())
        self.assertEqual([point["iteration"] for point in report["eval_points"]], [0, 1, 2])
        self.assertEqual(report["seed"], 0)
        agent = FastPolicyAgent.from_checkpoint(report["checkpoint"])
        self.assertEqual(agent.frame_stack.k, 4)
        action = agent.act(Observation(frame=np.zeros((120, 120, 3), dtype=np.uint8)))
        self.assertIsInstance(action, KeyAction)
        self.assertIn(action.keys, ACTION_KEYS)
        payload = torch.load(report["checkpoint"], map_location="cpu", weights_only=True)
        self.assertEqual(payload["action_names"], list(ACTION_NAMES))
        self.assertEqual(payload["action_keys"], [list(keys) for keys in ACTION_KEYS])

    def test_critic_warmup_flag_is_recorded(self):
        report = train_ppo(self._config(critic_warmup_updates=1))
        self.assertTrue(report["history"][0]["warmup"])
        self.assertFalse(report["history"][1]["warmup"])

    def test_invalid_config(self):
        with self.assertRaises(ValueError):
            BreakoutPPOConfig(iterations=0)
        with self.assertRaises(ValueError):
            BreakoutPPOConfig(eval_at=(-1,))
        with self.assertRaises(ValueError):
            BreakoutPPOConfig(clip_range=1.5)

    def test_smoke_training_runs(self):
        report = train_ppo(self._config(iterations=2, steps=128, eval_episodes=1))
        self.assertEqual(report["history"][-1]["iteration"], 2)
        self.assertTrue(Path(report["checkpoint"]).is_file())


if __name__ == "__main__":
    unittest.main()
