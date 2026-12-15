"""Tests for the 3-seed Tetris PPO curve runner and its report artifacts."""

try:
    from . import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect
except ImportError:  # run as script or discovered top-level: no package context
    import _bootstrap  # noqa: F401

import json
import tempfile
import unittest
from pathlib import Path

try:
    import torch
except ImportError:  # pragma: no cover - torch is optional in this repo
    torch = None

if torch is not None:
    from agent.fast_policy import FastPolicyAgent, FastPolicyNet, FrameStack
    from environment.browser_env import KeyAction
    from environment.browser_tetris import ACTION_KEYS, ACTION_NAMES
    from training.tetris_ppo import PPOConfig
    from training.tetris_ppo_curve import (
        random_baseline,
        render_markdown,
        run_sweep,
        summarize_seed,
        teacher_baseline,
    )


class TestBaselines(unittest.TestCase):
    def test_random_baseline_is_deterministic(self):
        first = random_baseline(episodes=3, max_actions=20, seed=100)
        second = random_baseline(episodes=3, max_actions=20, seed=100)
        self.assertEqual(first, second)
        self.assertEqual(len(first["lines"]), 3)
        self.assertEqual(len(first["scores"]), 3)
        self.assertGreaterEqual(first["mean_score"], 0.0)
        other = random_baseline(episodes=3, max_actions=20, seed=101)
        self.assertNotEqual(first["scores"], other["scores"])

    def test_teacher_baseline_reports_episodes(self):
        report = teacher_baseline(episodes=1, max_actions=4, seed=100)
        self.assertEqual(report["episodes"], 1)
        self.assertEqual(len(report["lines"]), 1)
        self.assertGreaterEqual(report["mean_lines"], 0.0)


@unittest.skipIf(torch is None, "torch not installed")
class TestSweep(unittest.TestCase):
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

    def _config(self, **overrides):
        values = {
            "bc_checkpoint": self.checkpoint,
            "iterations": 2,
            "steps": 16,
            "epochs": 1,
            "minibatch": 8,
            "eval_at": (1,),
            "eval_episodes": 1,
            "eval_max_actions": 5,
            "gravity_every": 4,
            "seed": 0,
            "device": "cpu",
        }
        values.update(overrides)
        return PPOConfig(**values)

    def test_sweep_writes_all_seeds_and_points(self):
        payload = run_sweep(
            base_config=self._config(),
            seeds=[0, 1],
            out_dir=self.tmp / "runs",
            results_json=self.tmp / "results.json",
            report_md=self.tmp / "report.md",
            baselines={"random_baseline": {"mean_score": 1.0, "mean_lines": 0.0, "episodes": 2}},
        )
        self.assertEqual([row["seed"] for row in payload["seeds"]], [0, 1])
        for raw in payload["raw"]:
            self.assertEqual(sorted(point["iteration"] for point in raw["eval_points"]), [0, 1, 2])
        self.assertTrue((self.tmp / "results.json").is_file())
        self.assertTrue((self.tmp / "report.md").is_file())
        self.assertTrue((self.tmp / "runs" / "seed-0" / "history.csv").is_file())
        self.assertTrue((self.tmp / "runs" / "seed-0" / "ppo.pt").is_file())
        saved = json.loads((self.tmp / "results.json").read_text())
        self.assertEqual(saved["protocol"]["seeds"], [0, 1])
        self.assertIn("acceptance", saved["protocol"])
        self.assertIn("3-seed learning curve", (self.tmp / "report.md").read_text())

    def test_summarize_seed_picks_middle_point(self):
        report = {
            "seed": 3,
            "eval_points": [
                {
                    "iteration": 0,
                    "mean_lines": 1.0,
                    "mean_score": 10.0,
                    "lines": [1],
                    "scores": [10],
                },
                {
                    "iteration": 5,
                    "mean_lines": 2.0,
                    "mean_score": 20.0,
                    "lines": [2],
                    "scores": [20],
                },
                {
                    "iteration": 10,
                    "mean_lines": 3.0,
                    "mean_score": 30.0,
                    "lines": [3],
                    "scores": [30],
                },
            ],
            "improved_lines": True,
            "improved_score": True,
            "wall_clock_s": 1.0,
            "checkpoint": "run.pt",
        }
        row = summarize_seed(report)
        self.assertEqual(row["mid"]["iteration"], 5)
        self.assertEqual(row["final"]["score"], 30.0)
        self.assertEqual(row["final_lines"], [3])

    def test_markdown_includes_baselines(self):
        payload = {
            "generated_utc": "now",
            "git_commit": "abc",
            "protocol": {
                "game": "mirror",
                "actions": 7,
                "gravity_every": 8,
                "eval_policy": "greedy",
                "eval_episodes": 10,
                "eval_max_actions": 400,
                "eval_seeds": "100..109",
                "seeds": [0],
                "random_baseline": {"mean_lines": 0.0, "mean_score": 200.0, "episodes": 30},
                "teacher_baseline": {"mean_lines": 100.0, "mean_score": 8000.0, "episodes": 3},
                "acceptance": {
                    "final_mean_score": 700.0,
                    "three_x_random_score": 600.0,
                    "pass": True,
                },
            },
            "ppo_config": {
                "iterations": 100,
                "steps": 512,
                "epochs": 4,
                "minibatch": 128,
                "learning_rate": 2.5e-4,
                "clip_range": 0.2,
                "entropy_coef": 0.01,
                "critic_warmup_updates": 5,
                "eval_at": [50],
            },
            "seeds": [
                {
                    "seed": 0,
                    "start": {"iteration": 0, "lines": 1.0, "score": 100.0},
                    "mid": {"iteration": 50, "lines": 2.0, "score": 200.0},
                    "final": {"iteration": 100, "lines": 4.0, "score": 700.0},
                    "final_lines": [4, 4],
                    "improved_score": True,
                }
            ],
        }
        text = render_markdown(payload)
        self.assertIn("**PASS**", text)
        self.assertIn("Uniform-random policy", text)
        self.assertIn("Scripted teacher bound", text)
        self.assertIn("| 0 |", text)


if __name__ == "__main__":
    unittest.main()
