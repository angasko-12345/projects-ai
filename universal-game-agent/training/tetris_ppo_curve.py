"""3-seed pixel-PPO learning curve on the Tetris mirror, plus baselines.

Training runs in the exact-renderer Python mirror from
:mod:`training.tetris_teacher` (the renderer is proven pixel-identical to
``games/web/tetris.html`` by ``tests/test_tetris_live.py``), so no browser is
needed for the curve. Every seed is evaluated on the same fixed greedy
protocol; the sweep writes one tracked JSON artifact with the raw points and
one Markdown summary, and never drops or re-runs a seed for a better number.

    python -m training.tetris_ppo_curve --bc-checkpoint checkpoints/bc/teacher.pt \
        --seeds 0 1 2 --iterations 100 --eval-at 50 --critic-warmup 5 \
        --out-dir checkpoints/tetris_ppo_3seed \
        --results-json experiments/tetris_ppo_3seed_results.json \
        --report-md docs/tetris_ppo_3seed.md

Live Edge validation of the final policies is :mod:`training.tetris_live_eval`.
"""

from __future__ import annotations

import argparse
import csv
import json
import platform
import subprocess
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from training.tetris_ppo import PPOConfig, train_ppo
from training.tetris_teacher import (
    HARD_DROP,
    TetrisGame,
    best_placement,
    plan_actions,
)


def _mean(values: list[float]) -> float:
    return float(np.mean(values)) if values else 0.0


def _std(values: list[float]) -> float:
    return float(np.std(values)) if values else 0.0


def random_baseline(
    *,
    episodes: int = 30,
    max_actions: int = 400,
    gravity_every: int = 8,
    seed: int = 100,
) -> dict:
    """Uniform-random action policy, the same episode protocol as the curve."""
    rng = np.random.default_rng(seed)
    lines, scores = [], []
    for episode in range(episodes):
        game = TetrisGame(seed + episode)
        gravity = 0
        for _ in range(max_actions):
            game.apply_action(int(rng.integers(0, 7)))
            gravity += 1
            if gravity % gravity_every == 0:
                game.gravity()
            if game.game_over:
                break
        lines.append(game.lines)
        scores.append(game.score)
    return {
        "policy": "uniform random over the 7 key actions",
        "episodes": episodes,
        "max_actions": max_actions,
        "mean_lines": _mean(lines),
        "mean_score": _mean(scores),
        "lines": lines,
        "scores": scores,
    }


def teacher_baseline(
    *, episodes: int = 3, max_actions: int = 1200, gravity_every: int = 8, seed: int = 100
) -> dict:
    """Scripted Dellacherie planner bound (privileged board access, not a policy)."""
    lines, scores = [], []
    for episode in range(episodes):
        game = TetrisGame(seed + episode)
        gravity = 0
        for _ in range(max_actions):
            if game.piece is None:
                break
            target = best_placement(game.board, game.piece.type)
            plan = plan_actions(game.board, game.piece, target)
            game.apply_action(plan[0] if plan else HARD_DROP)
            gravity += 1
            if gravity % gravity_every == 0:
                game.gravity()
            if game.game_over:
                break
        lines.append(game.lines)
        scores.append(game.score)
    return {
        "policy": "scripted Dellacherie placement planner (privileged upper bound)",
        "episodes": episodes,
        "max_actions": max_actions,
        "mean_lines": _mean(lines),
        "mean_score": _mean(scores),
        "lines": lines,
        "scores": scores,
    }


def _json_safe(value):
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, tuple):
        return [_json_safe(entry) for entry in value]
    if isinstance(value, dict):
        return {key: _json_safe(entry) for key, entry in value.items()}
    if isinstance(value, list):
        return [_json_safe(entry) for entry in value]
    return value


def _git_commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _write_history_csv(path: Path, history: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "iteration",
        "warmup",
        "loss",
        "policy_loss",
        "value_loss",
        "entropy",
        "rollout_episodes",
        "rollout_mean_length",
        "rollout_mean_return",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in history:
            writer.writerow({key: row.get(key) for key in fields})
    return path


def _mid_point(points: list[dict]) -> dict | None:
    if len(points) < 3:
        return None
    return points[len(points) // 2]


def summarize_seed(report: dict) -> dict:
    """Start/mid/final rows for one seed; the mid point is the middle eval."""
    points = report["eval_points"]
    start = points[0]
    final = points[-1]
    mid = _mid_point(points)
    return {
        "seed": report["seed"],
        "start": {
            "iteration": start["iteration"],
            "lines": start["mean_lines"],
            "score": start["mean_score"],
        },
        "mid": (
            {"iteration": mid["iteration"], "lines": mid["mean_lines"], "score": mid["mean_score"]}
            if mid
            else None
        ),
        "final": {
            "iteration": final["iteration"],
            "lines": final["mean_lines"],
            "score": final["mean_score"],
        },
        "final_lines": final["lines"],
        "final_scores": final["scores"],
        "improved_lines": report["improved_lines"],
        "improved_score": report["improved_score"],
        "wall_clock_s": report["wall_clock_s"],
        "checkpoint": report["checkpoint"],
    }


def run_sweep(
    *,
    base_config: PPOConfig,
    seeds: list[int],
    out_dir: Path,
    results_json: Path | None = None,
    report_md: Path | None = None,
    baselines: dict | None = None,
) -> dict:
    """Train one PPO run per seed and write the JSON/Markdown artifacts."""
    reports = []
    for seed in seeds:
        run_dir = out_dir / f"seed-{seed}"
        config = PPOConfig(**{**asdict(base_config), "seed": seed, "out": run_dir / "ppo.pt"})
        print(f"=== seed {seed} ({config.iterations} iterations) ===", flush=True)
        report = train_ppo(config)
        _write_history_csv(run_dir / "history.csv", report["history"])
        reports.append(report)

    payload = {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_commit": _git_commit(),
        "platform": {
            "python": sys.version.split()[0],
            "machine": platform.machine(),
            "processor": platform.processor(),
        },
        "protocol": {
            "game": "Tetris mirror (training.tetris_teacher) of games/web/tetris.html",
            "observation": "4x84x84 grayscale frame stack, pixels only",
            "actions": 7,
            "gravity_every": base_config.gravity_every,
            "eval_policy": "greedy argmax",
            "eval_episodes": base_config.eval_episodes,
            "eval_max_actions": base_config.eval_max_actions,
            "eval_seeds": f"{base_config.eval_seed}..{base_config.eval_seed + base_config.eval_episodes - 1}",
            "seeds": seeds,
            **(baselines or {}),
        },
        "ppo_config": _json_safe(asdict(base_config)),
        "seeds": [summarize_seed(report) for report in reports],
        "raw": [
            {
                "seed": report["seed"],
                "eval_points": report["eval_points"],
                "history": report["history"],
            }
            for report in reports
        ],
    }
    random_score = payload["protocol"].get("random_baseline", {}).get("mean_score")
    if random_score is not None:
        payload["protocol"]["three_x_random_score"] = 3.0 * random_score
        final_mean = _mean([row["final"]["score"] for row in payload["seeds"]])
        payload["protocol"]["acceptance"] = {
            "final_mean_score": final_mean,
            "three_x_random_score": 3.0 * random_score,
            "pass": final_mean >= 3.0 * random_score,
        }

    if results_json is not None:
        results_json.parent.mkdir(parents=True, exist_ok=True)
        results_json.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    if report_md is not None:
        report_md.parent.mkdir(parents=True, exist_ok=True)
        report_md.write_text(render_markdown(payload), encoding="utf-8")
    return payload


def render_markdown(payload: dict) -> str:
    protocol = payload["protocol"]
    config = payload["ppo_config"]
    rows = payload["seeds"]
    lines = [
        "# Tetris pixel-PPO 3-seed learning curve",
        "",
        f"Generated {payload['generated_utc']} at commit `{payload['git_commit']}`. "
        "Training runs in the exact-renderer Tetris mirror; the policy sees only "
        "4x84x84 grayscale pixels.",
        "",
        "## Protocol",
        "",
        f"- Game: {protocol['game']}",
        f"- Actions: {protocol['actions']} key actions, gravity every {protocol['gravity_every']} decisions",
        f"- PPO: {config['iterations']} iterations x {config['steps']} steps, "
        f"{config['epochs']} epochs, minibatch {config['minibatch']}, lr {config['learning_rate']}, "
        f"clip {config['clip_range']}, entropy {config['entropy_coef']}, "
        f"critic warm-up {config['critic_warmup_updates']} iterations",
        f"- Eval: greedy, {protocol['eval_episodes']} episodes x "
        f"{protocol['eval_max_actions']} actions, fixed seeds {protocol['eval_seeds']}",
        "",
        "## Per-seed results",
        "",
        "| seed | start lines | start score | mid lines | mid score | final lines | final score | improved |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        mid = row["mid"] or {"lines": 0.0, "score": 0.0}
        lines.append(
            f"| {row['seed']} | {row['start']['lines']:.2f} | {row['start']['score']:.0f} | "
            f"{mid['lines']:.2f} | {mid['score']:.0f} | "
            f"{row['final']['lines']:.2f} | {row['final']['score']:.0f} | "
            f"{'yes' if row['improved_score'] else 'no'} |"
        )
    final_scores = [row["final"]["score"] for row in rows]
    final_lines = [row["final"]["lines"] for row in rows]
    lines += [
        f"| mean±std | | | | | {_mean(final_lines):.2f}±{_std(final_lines):.2f} | "
        f"{_mean(final_scores):.0f}±{_std(final_scores):.0f} | |",
        "",
        "Final per-episode lines: "
        + "; ".join(f"seed {row['seed']}: {row['final_lines']}" for row in rows),
        "",
        "## Baselines and acceptance",
        "",
    ]
    random = protocol.get("random_baseline")
    if random:
        lines.append(
            f"- Uniform-random policy: {random['mean_lines']:.2f} lines, "
            f"{random['mean_score']:.0f} score over {random['episodes']} episodes."
        )
    teacher = protocol.get("teacher_baseline")
    if teacher:
        lines.append(
            f"- Scripted teacher bound: {teacher['mean_lines']:.1f} lines, "
            f"{teacher['mean_score']:.0f} score over {teacher['episodes']} episodes "
            "(privileged planner, not a learned policy)."
        )
    acceptance = protocol.get("acceptance")
    if acceptance:
        lines.append(
            f"- 3x random score bar: {acceptance['three_x_random_score']:.0f}; "
            f"3-seed final mean {acceptance['final_mean_score']:.0f} -> "
            f"**{'PASS' if acceptance['pass'] else 'FAIL'}**."
        )
    lines += [
        "",
        "## Reproduction",
        "",
        "```bat",
        "cd universal-game-agent",
        "python -m training.tetris_teacher --episodes 40 --max-pieces 120 --out data/bc_teacher",
        "python -m training.bc_policy --data data/bc_teacher --per-class 3000 "
        "--noop-ratio 1.0 --epochs 25 --out checkpoints/bc/teacher.pt",
        "python -m training.tetris_ppo_curve --bc-checkpoint checkpoints/bc/teacher.pt "
        f"--seeds {' '.join(str(seed) for seed in protocol['seeds'])} "
        f"--iterations {config['iterations']} "
        f"--eval-at {' '.join(str(entry) for entry in config['eval_at'])} "
        f"--critic-warmup {config['critic_warmup_updates']} "
        "--out-dir checkpoints/tetris_ppo_3seed "
        "--results-json experiments/tetris_ppo_3seed_results.json "
        "--report-md docs/tetris_ppo_3seed.md",
        "```",
        "",
        "Checkpoints and per-seed CSVs stay under the gitignored `checkpoints/`; "
        "this report and its JSON are the tracked evidence.",
        "",
    ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="3-seed pixel-PPO curve on the Tetris mirror.")
    parser.add_argument("--bc-checkpoint", default="checkpoints/bc/teacher.pt")
    parser.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    parser.add_argument("--iterations", type=int, default=100)
    parser.add_argument("--steps", type=int, default=512)
    parser.add_argument("--epochs", type=int, default=4)
    parser.add_argument("--minibatch", type=int, default=128)
    parser.add_argument("--learning-rate", type=float, default=2.5e-4)
    parser.add_argument("--critic-warmup", type=int, default=5)
    parser.add_argument("--terminal-penalty", type=float, default=5.0)
    parser.add_argument("--reward-score", type=float, default=0.0)
    parser.add_argument("--reward-teacher", type=float, default=0.0)
    parser.add_argument("--eval-at", type=int, nargs="*", default=[50])
    parser.add_argument("--eval-episodes", type=int, default=10)
    parser.add_argument("--eval-max-actions", type=int, default=400)
    parser.add_argument("--out-dir", default="checkpoints/tetris_ppo_3seed")
    parser.add_argument("--results-json", default="experiments/tetris_ppo_3seed_results.json")
    parser.add_argument("--report-md", default="docs/tetris_ppo_3seed.md")
    parser.add_argument("--random-episodes", type=int, default=30)
    parser.add_argument("--teacher-episodes", type=int, default=0)
    parser.add_argument("--device", default="cpu")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    base_config = PPOConfig(
        bc_checkpoint=Path(args.bc_checkpoint),
        iterations=args.iterations,
        steps=args.steps,
        epochs=args.epochs,
        minibatch=args.minibatch,
        learning_rate=args.learning_rate,
        critic_warmup_updates=args.critic_warmup,
        terminal_penalty=args.terminal_penalty,
        reward_score=args.reward_score,
        reward_teacher=args.reward_teacher,
        eval_at=tuple(args.eval_at),
        eval_episodes=args.eval_episodes,
        eval_max_actions=args.eval_max_actions,
        device=args.device,
    )
    baselines = {"random_baseline": random_baseline(episodes=args.random_episodes)}
    if args.teacher_episodes:
        baselines["teacher_baseline"] = teacher_baseline(episodes=args.teacher_episodes)
    payload = run_sweep(
        base_config=base_config,
        seeds=args.seeds,
        out_dir=Path(args.out_dir),
        results_json=Path(args.results_json),
        report_md=Path(args.report_md),
        baselines=baselines,
    )
    print(json.dumps(payload["protocol"].get("acceptance", {}), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
