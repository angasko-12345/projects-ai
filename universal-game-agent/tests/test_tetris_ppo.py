"""Fast tests for PPO warm-starting from a BC Tetris checkpoint."""

try:
    from . import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect
except ImportError:  # run as script or discovered top-level: no package context
    import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect

import tempfile
import unittest
from pathlib import Path

import numpy as np

try:
    import torch
except ImportError:  # pragma: no cover - torch is optional in this repo
    torch = None

if torch is not None:
    from agent.fast_policy import FastPolicyAgent, FastPolicyNet, FrameStack
    from environment.browser_env import KeyAction, Observation
    from environment.browser_tetris import ACTION_KEYS, ACTION_NAMES
    from training.tetris_ppo import (
        PPOConfig,
        ActorCritic,
        TetrisRollout,
        evaluate_actor,
        load_bc_actor,
        train_ppo,
    )


@unittest.skipIf(torch is None, "torch not installed")
class TestPPO(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        agent = FastPolicyAgent(
            FastPolicyNet(),
            FrameStack(),
            lambda index: KeyAction(keys=ACTION_KEYS[index]),
        )
        self.checkpoint = agent.save_checkpoint(
            self.tmp / "bc.pt", action_names=ACTION_NAMES, action_keys=ACTION_KEYS
        )

    def test_load_bc_actor(self):
        actor, payload = load_bc_actor(self.checkpoint)
        self.assertIsInstance(actor, FastPolicyNet)
        self.assertEqual(len(payload["action_keys"]), 7)

    def test_actor_critic_shapes(self):
        model = ActorCritic(FastPolicyNet())
        logits, values = model(torch.zeros(2, 4, 84, 84))
        self.assertEqual(tuple(logits.shape), (2, 7))
        self.assertEqual(tuple(values.shape), (2,))

    def test_rollout_steps(self):
        rollout = TetrisRollout(seed=0, gravity_every=4, max_episode_steps=50)
        observation = rollout.reset()
        self.assertEqual(observation.shape, (4, 84, 84))
        for _ in range(20):
            observation, reward, done, info = rollout.step(6)
            self.assertEqual(observation.shape, (4, 84, 84))
            self.assertIsInstance(reward, float)
            self.assertIsInstance(done, bool)
            self.assertIn("terminated", info)
            if done:
                observation = rollout.reset()

    def test_evaluate_actor(self):
        actor, _ = load_bc_actor(self.checkpoint)
        report = evaluate_actor(actor, episodes=1, max_actions=10, seed=0)
        self.assertEqual(report["episodes"], 1)
        self.assertGreaterEqual(report["mean_lines"], 0.0)
        self.assertEqual(len(report["lines"]), 1)

    def test_train_ppo_smoke(self):
        config = PPOConfig(
            bc_checkpoint=self.checkpoint,
            out=self.tmp / "ppo.pt",
            iterations=1,
            steps=32,
            epochs=1,
            minibatch=16,
            eval_episodes=1,
            eval_max_actions=10,
            gravity_every=4,
            device="cpu",
        )
        report = train_ppo(config)
        self.assertTrue(Path(report["checkpoint"]).is_file())
        self.assertEqual(len(report["history"]), 1)
        self.assertIn("bc_eval", report)
        self.assertIn("ppo_eval", report)
        self.assertGreaterEqual(report["ppo_eval"]["mean_lines"], 0.0)
        loaded = FastPolicyAgent.from_checkpoint(report["checkpoint"])
        action = loaded.act(Observation(frame=np.zeros((100, 100, 3), dtype=np.uint8)))
        self.assertIsInstance(action, KeyAction)

    def test_invalid_config(self):
        with self.assertRaises(ValueError):
            PPOConfig(iterations=0)
        with self.assertRaises(ValueError):
            PPOConfig(clip_range=1.5)


if __name__ == "__main__":
    unittest.main()
