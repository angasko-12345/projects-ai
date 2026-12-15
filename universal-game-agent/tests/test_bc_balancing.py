"""Tests for the stacked-sample balancing and zero-count class weights."""

try:
    from . import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect
except ImportError:  # run as script or discovered top-level: no package context
    import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect

import unittest
from pathlib import Path

import numpy as np

try:
    import torch
except ImportError:  # pragma: no cover - torch is optional in this repo
    torch = None

if torch is not None:
    from environment.human_recorder import Episode
    from training.bc_policy import BCConfig, cap_per_class, class_weights, train_bc


def tiny_episode(actions, length=None, seed=0):
    actions = np.asarray(actions, dtype=np.int64)
    length = len(actions) if length is None else length
    rng = np.random.default_rng(seed)
    return Episode(
        path=Path("tiny.npz"),
        frames=rng.integers(0, 256, size=(length, 84, 84), dtype=np.uint8),
        actions=actions,
        keys=tuple(() for _ in actions),
        ts_ms=np.arange(length, dtype=np.float64),
        meta={},
    )


@unittest.skipIf(torch is None, "torch not installed")
class TestCapPerClass(unittest.TestCase):
    def test_caps_each_class(self):
        indices = np.arange(15)
        labels = np.array([0] * 10 + [1] * 5)
        kept = cap_per_class(indices, labels, per_class=3, seed=0)
        self.assertEqual(len(kept), 6)
        self.assertEqual(int((labels[kept] == 0).sum()), 3)
        self.assertEqual(int((labels[kept] == 1).sum()), 3)

    def test_under_cap_keeps_all_and_is_sorted(self):
        indices = np.array([5, 1, 9])
        labels = np.array([1, 1, 2])
        kept = cap_per_class(indices, labels, per_class=10)
        np.testing.assert_array_equal(kept, [1, 5, 9])

    def test_deterministic(self):
        indices = np.arange(50)
        labels = np.array([0] * 40 + [1] * 10)
        first = cap_per_class(indices, labels, per_class=5, seed=3)
        second = cap_per_class(indices, labels, per_class=5, seed=3)
        np.testing.assert_array_equal(first, second)

    def test_invalid_arguments(self):
        with self.assertRaises(ValueError):
            cap_per_class(np.arange(4), np.arange(4), per_class=0)
        with self.assertRaises(ValueError):
            cap_per_class(np.arange(4), np.arange(3), per_class=2)
        with self.assertRaises(ValueError):
            cap_per_class(np.zeros((2, 2), dtype=int), np.zeros(4, dtype=int), per_class=2)


@unittest.skipIf(torch is None, "torch not installed")
class TestZeroCountWeights(unittest.TestCase):
    def test_absent_classes_get_exact_zero(self):
        actions = np.array([1, 1, 2, 3, 3, 3])  # NOOP(0) and SOFT_DROP(5) absent
        weights = class_weights(actions, num_actions=7, alpha=0.5)
        self.assertEqual(weights[0], 0.0)
        self.assertEqual(weights[5], 0.0)
        self.assertEqual(weights[6], 0.0)
        present = weights[weights > 0]
        self.assertAlmostEqual(float(present.mean()), 1.0)
        self.assertGreater(weights[2], weights[3])

    def test_all_classes_absent_is_all_zero(self):
        weights = class_weights(np.array([], dtype=np.int64), num_actions=7)
        np.testing.assert_array_equal(weights, np.zeros(7))

    def test_config_validates_cap(self):
        self.assertIsNone(BCConfig().per_class_cap)
        with self.assertRaises(ValueError):
            BCConfig(per_class_cap=0)
        with self.assertRaises(ValueError):
            BCConfig(per_class_cap=True)


@unittest.skipIf(torch is None, "torch not installed")
class TestTrainWithCap(unittest.TestCase):
    def test_cap_limits_training_samples(self):
        episode = tiny_episode([1, 2, 3, 4] * 5)
        config = BCConfig(epochs=1, batch_size=4, per_class_cap=2, noop_ratio=1.0, val_fraction=0.0)
        report = train_bc(config, episodes=[episode])
        self.assertEqual(report["train_samples"], 8)  # 4 classes x 2

    def test_zero_count_classes_do_not_crash(self):
        episode = tiny_episode([1, 2, 3, 4] * 5)
        config = BCConfig(epochs=1, batch_size=4, per_class_cap=3, noop_ratio=1.0, val_fraction=0.0)
        report = train_bc(config, episodes=[episode])
        self.assertEqual(report["class_weights"][0], 0.0)
        self.assertEqual(report["class_weights"][5], 0.0)


if __name__ == "__main__":
    unittest.main()
