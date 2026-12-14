"""Tests for behavioral-cloning data handling, balancing and training."""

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
    from agent.fast_policy import FastPolicyAgent
    from environment.browser_env import KeyAction, Observation
    from environment.browser_tetris import ACTION_KEYS, ACTION_NAMES
    from environment.human_recorder import Episode
    from training.bc_policy import (
        BCConfig,
        StackedFrameDataset,
        class_weights,
        downsample_noop,
        resolve_device,
        split_episode_ids,
        train_bc,
    )


def make_episode(length=20, seed=0, size=84, actions=None):
    rng = np.random.default_rng(seed)
    frames = rng.integers(0, 256, size=(length, size, size), dtype=np.uint8)
    if actions is None:
        actions = np.zeros(length, dtype=np.int64)
        actions[::5] = 1
        actions[::7] = 2
    actions = np.asarray(actions, dtype=np.int64)
    keys = tuple(("ArrowLeft",) if action == 1 else () for action in actions)
    return Episode(
        path=Path(f"episode-{seed}.npz"),
        frames=frames,
        actions=actions,
        keys=keys,
        ts_ms=np.arange(length, dtype=np.float64) * 50.0,
        meta={"seed": seed},
    )


@unittest.skipIf(torch is None, "torch not installed")
class TestSplitting(unittest.TestCase):
    def test_small_counts(self):
        self.assertEqual(split_episode_ids(0, 0.2, 0), ([], []))
        self.assertEqual(split_episode_ids(1, 0.2, 0), ([0], []))
        self.assertEqual(split_episode_ids(5, 0.0, 0), ([0, 1, 2, 3, 4], []))

    def test_split_is_by_episode_and_deterministic(self):
        train, val = split_episode_ids(5, 0.2, seed=3)
        self.assertEqual(sorted(train + val), [0, 1, 2, 3, 4])
        self.assertEqual(len(val), 1)
        self.assertFalse(set(train) & set(val))
        self.assertEqual((train, val), split_episode_ids(5, 0.2, seed=3))

    def test_invalid_count(self):
        with self.assertRaises(ValueError):
            split_episode_ids(-1, 0.2, 0)


@unittest.skipIf(torch is None, "torch not installed")
class TestNoopDownsampling(unittest.TestCase):
    def test_caps_noop_against_minority(self):
        actions = np.array([0] * 100 + [1] * 10)
        kept = downsample_noop(actions, noop_ratio=0.5, seed=0)
        self.assertEqual(len(kept), 15)
        self.assertEqual(int((actions[kept] == 1).sum()), 10)
        self.assertEqual(int((actions[kept] == 0).sum()), 5)

    def test_ratio_extremes(self):
        actions = np.array([0] * 10 + [1] * 10)
        self.assertEqual(len(downsample_noop(actions, noop_ratio=0.0)), 10)
        self.assertEqual(len(downsample_noop(actions, noop_ratio=1.0)), 20)

    def test_all_noop_is_capped_not_emptied(self):
        kept = downsample_noop(np.zeros(1000, dtype=np.int64), noop_ratio=0.5, seed=0)
        self.assertEqual(len(kept), 100)

    def test_deterministic_and_sorted(self):
        actions = np.array([0] * 50 + [1] * 5)
        first = downsample_noop(actions, 0.5, seed=7)
        second = downsample_noop(actions, 0.5, seed=7)
        np.testing.assert_array_equal(first, second)
        self.assertTrue(np.all(np.diff(first) > 0))

    def test_invalid_input(self):
        with self.assertRaises(ValueError):
            downsample_noop(np.zeros((2, 2), dtype=np.int64))
        with self.assertRaises(ValueError):
            downsample_noop(np.zeros(4, dtype=np.int64), noop_ratio=2.0)


@unittest.skipIf(torch is None, "torch not installed")
class TestClassWeights(unittest.TestCase):
    def test_rare_class_weighs_more(self):
        weights = class_weights(np.array([0] * 90 + [1] * 10), num_actions=3, alpha=0.5)
        self.assertGreater(weights[1], weights[0])
        self.assertEqual(weights[2], 0.0)
        present = weights[weights > 0]
        self.assertAlmostEqual(float(present.mean()), 1.0)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            class_weights(np.array([3]), num_actions=2)
        with self.assertRaises(ValueError):
            class_weights(np.array([0]), num_actions=0)
        with self.assertRaises(ValueError):
            class_weights(np.array([0]), num_actions=2, alpha=-1)


@unittest.skipIf(torch is None, "torch not installed")
class TestStackedFrameDataset(unittest.TestCase):
    def test_pads_with_first_frame(self):
        episode = make_episode(length=10, seed=0)
        dataset = StackedFrameDataset([episode], [(0, 0)], k=4)
        frames, label = dataset[0]
        self.assertEqual(tuple(frames.shape), (4, 84, 84))
        for index in range(4):
            np.testing.assert_allclose(frames[index].numpy(), episode.frames[0] / 255.0, atol=1e-6)
        self.assertEqual(int(label), int(episode.actions[0]))

    def test_window_is_oldest_to_newest(self):
        episode = make_episode(length=10, seed=1)
        dataset = StackedFrameDataset([episode], [(0, 5)], k=4)
        frames, _ = dataset[0]
        for offset, index in enumerate(range(2, 6)):
            np.testing.assert_allclose(
                frames[offset].numpy(), episode.frames[index] / 255.0, atol=1e-6
            )

    def test_invalid_pairs(self):
        episode = make_episode(length=4)
        with self.assertRaises(ValueError):
            StackedFrameDataset([episode], [(0, 9)], k=4)
        with self.assertRaises(ValueError):
            StackedFrameDataset([episode], [(2, 0)], k=4)
        with self.assertRaises(ValueError):
            StackedFrameDataset([episode], [(0, 0)], k=0)


@unittest.skipIf(torch is None, "torch not installed")
class TestConfig(unittest.TestCase):
    def test_defaults_valid(self):
        config = BCConfig()
        self.assertEqual(config.frame_stack, 4)

    def test_invalid_values(self):
        for kwargs in (
            {"epochs": 0},
            {"batch_size": -1},
            {"noop_ratio": 1.5},
            {"class_alpha": -1},
            {"val_fraction": 1.0},
            {"frame_stack": 0},
        ):
            with self.assertRaises(ValueError, msg=repr(kwargs)):
                BCConfig(**kwargs)

    def test_resolve_device(self):
        self.assertEqual(resolve_device("cpu").type, "cpu")
        self.assertIn(resolve_device("auto").type, ("cpu", "cuda"))
        if not torch.cuda.is_available():
            with self.assertRaises(ValueError):
                resolve_device("cuda")


@unittest.skipIf(torch is None, "torch not installed")
class TestTrainBC(unittest.TestCase):
    def _episodes(self):
        return [make_episode(length=30, seed=seed) for seed in range(3)]

    def test_trains_and_writes_loadable_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = BCConfig(
                out=Path(tmp) / "bc_policy.pt",
                epochs=1,
                batch_size=8,
                val_fraction=0.34,
                device="cpu",
                seed=0,
            )
            report = train_bc(
                config,
                action_names=ACTION_NAMES,
                action_keys=ACTION_KEYS,
                episodes=self._episodes(),
            )
            self.assertTrue(Path(report["checkpoint"]).is_file())
            self.assertEqual(report["epochs"], 1)
            self.assertLess(report["noop_kept"], report["noop_original"])
            self.assertGreater(report["train_samples"], 0)
            self.assertGreater(report["val_samples"], 0)
            self.assertEqual(len(report["class_weights"]), 7)
            self.assertGreaterEqual(report["best_accuracy"], 0.0)

            payload = torch.load(report["checkpoint"], weights_only=True)
            self.assertIsInstance(payload["action_names"], list)
            self.assertIsInstance(payload["frame_stack"]["k"], int)

            agent = FastPolicyAgent.from_checkpoint(report["checkpoint"])
            action = agent.act(Observation(frame=np.zeros((100, 100, 3), dtype=np.uint8)))
            self.assertIsInstance(action, KeyAction)

    def test_empty_episodes_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                train_bc(BCConfig(out=Path(tmp) / "x.pt"), episodes=[])

    def test_missing_data_directory(self):
        with self.assertRaises(FileNotFoundError):
            train_bc(
                BCConfig(data_dir=Path(tempfile.gettempdir()) / "uga-definitely-missing-demos")
            )


if __name__ == "__main__":
    unittest.main()
