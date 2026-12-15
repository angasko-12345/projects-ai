"""PPO on pixel Breakout in the exact Python mirror.

The policy is the Tier 2 :class:`agent.fast_policy.FastPolicyNet` over a
4-frame 84x84 grayscale stack, with a detached critic head
(:mod:`training.pixel_ppo`). Rollouts run in
:mod:`training.breakout_mirror` -- no browser -- and the saved artifact is a
plain ``FastPolicyAgent`` checkpoint carrying the three Breakout actions, so
``FastPolicyAgent.from_checkpoint`` loads it with no special casing.

    python -m training.breakout_ppo --seeds 0 --iterations 100 --eval-at 50 \
        --out-dir checkpoints/breakout_pilot

Every seed is evaluated on the same fixed greedy protocol; no seed is dropped
or re-run for a better number.
"""

from __future__ import annotations

import argparse
import csv
import json
import platform
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
from torch.nn import functional as F

from agent.fast_policy import FastPolicyAgent, FastPolicyNet, FrameStack
from environment.browser_env import KeyAction
from training.breakout_mirror import (
    ACTION_KEYS,
    ACTION_NAMES,
    TICKS_PER_DECISION,
    BreakoutGame,
    render_native,
)
from training.pixel_ppo import ActorCritic, ppo_loss
from training.ppo import compute_gae


@dataclass(frozen=True)
class BreakoutPPOConfig:
    out: Path = Path("checkpoints/breakout_ppo.pt")
    iterations: int = 100
    steps: int = 512
    epochs: int = 4
    minibatch: int = 128
    learning_rate: float = 2.5e-4
    gamma: float = 0.99
    gae_lambda: float = 0.95
    clip_range: float = 0.2
    entropy_coef: float = 0.01
    value_coef: float = 0.5
    max_grad_norm: float = 0.5
    ticks_per_decision: int = TICKS_PER_DECISION
    max_decisions: int = 2000
    eval_episodes: int = 20
    eval_max_decisions: int = 1000
    eval_seed: int = 100
    eval_at: tuple[int, ...] = ()
    critic_warmup_updates: int = 0
    seed: int = 0
    device: str = "cpu"

    def __post_init__(self) -> None:
        for name in (
            "iterations",
            "steps",
            "epochs",
            "minibatch",
            "ticks_per_decision",
            "max_decisions",
            "eval_episodes",
            "eval_max_decisions",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive int, got {value!r}")
        for name in ("eval_seed", "critic_warmup_updates"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative int, got {value!r}")
        for entry in self.eval_at:
            if isinstance(entry, bool) or not isinstance(entry, int) or entry < 0:
                raise ValueError(f"eval_at entries must be non-negative ints, got {entry!r}")
        if self.learning_rate <= 0:
            raise ValueError(f"learning_rate must be positive, got {self.learning_rate!r}")
        if not 0.0 < self.clip_range < 1.0:
            raise ValueError(f"clip_range must be in (0, 1), got {self.clip_range!r}")


class BreakoutRollout:
    """Pixel observations from the Breakout mirror with the standard reward.

    ``+1`` per brick cleared, ``-1`` per life lost, nothing per living step.
    """

    def __init__(
        self,
        *,
        seed: int = 0,
        ticks_per_decision: int = TICKS_PER_DECISION,
        max_decisions: int = 2000,
        frame_stack: int = 4,
    ):
        self.seed = seed
        self.ticks_per_decision = ticks_per_decision
        self.max_decisions = max_decisions
        self.stack = FrameStack(k=frame_stack)
        self.game = BreakoutGame(seed)
        self.steps = 0
        self.episode = 0
        self.stack.reset(render_native(self.game))

    def reset(self) -> np.ndarray:
        self.episode += 1
        self.game = BreakoutGame(self.seed + self.episode)
        self.stack = FrameStack(k=self.stack.k, size=self.stack.size)
        self.steps = 0
        return self.stack.reset(render_native(self.game))

    def step(self, action: int):
        before = self.game.snapshot()
        after = self.game.step(action, self.ticks_per_decision)
        reward = float(before["bricks"] - after["bricks"]) + float(after["lives"] - before["lives"])
        self.steps += 1
        terminated = bool(after["done"])
        truncated = not terminated and self.steps >= self.max_decisions
        observation = self.stack.push(render_native(self.game))
        info = {
            "terminated": terminated,
            "score": after["score"],
            "lives": after["lives"],
            "bricks": after["bricks"],
        }
        return observation, reward, terminated or truncated, info


def evaluate_actor(
    actor: FastPolicyNet,
    *,
    episodes: int = 20,
    max_decisions: int = 1000,
    ticks_per_decision: int = TICKS_PER_DECISION,
    seed: int = 100,
) -> dict:
    """Greedy policy evaluation in the Python mirror (no browser)."""
    actor.eval()
    stack = FrameStack()
    bricks, decisions, wins = [], [], 0
    for episode in range(episodes):
        game = BreakoutGame(seed + episode)
        stack.reset(render_native(game))
        count = 0
        while not game.done and count < max_decisions:
            tensor = torch.from_numpy(stack.array()).unsqueeze(0)
            with torch.inference_mode():
                index = int(actor(tensor).argmax(dim=1))
            game.step(index, ticks_per_decision)
            count += 1
            if not game.done:
                stack.push(render_native(game))
        bricks.append(game.score)
        decisions.append(count)
        wins += 1 if game.bricks_left() == 0 else 0
    return {
        "episodes": episodes,
        "mean_bricks": float(np.mean(bricks)),
        "mean_score": float(np.mean(bricks)),
        "mean_decisions": float(np.mean(decisions)),
        "wins": wins,
        "bricks": bricks,
    }


def random_baseline(
    *,
    episodes: int = 20,
    max_decisions: int = 1000,
    ticks_per_decision: int = TICKS_PER_DECISION,
    seed: int = 100,
) -> dict:
    """Uniform-random action policy on the same fixed eval seeds."""
    rng = np.random.default_rng(seed)
    bricks, decisions = [], []
    for episode in range(episodes):
        game = BreakoutGame(seed + episode)
        count = 0
        while not game.done and count < max_decisions:
            game.step(int(rng.integers(0, len(ACTION_NAMES))), ticks_per_decision)
            count += 1
        bricks.append(game.score)
        decisions.append(count)
    return {
        "policy": "uniform random over NOOP/LEFT/RIGHT",
        "episodes": episodes,
        "mean_bricks": float(np.mean(bricks)),
        "mean_score": float(np.mean(bricks)),
        "mean_decisions": float(np.mean(decisions)),
        "bricks": bricks,
    }


def eval_point(
    actor: FastPolicyNet, config: BreakoutPPOConfig, *, iteration: int, steps: int
) -> dict:
    report = evaluate_actor(
        actor,
        episodes=config.eval_episodes,
        max_decisions=config.eval_max_decisions,
        ticks_per_decision=config.ticks_per_decision,
        seed=config.eval_seed,
    )
    return {"iteration": iteration, "steps": steps, **report}


def train_ppo(config: BreakoutPPOConfig) -> dict:
    torch.manual_seed(config.seed)
    np.random.seed(config.seed)
    device = torch.device(config.device)
    actor = FastPolicyNet(num_actions=len(ACTION_NAMES))
    model = ActorCritic(actor).to(device)
    eval_at = {0, config.iterations, *config.eval_at}
    points = [eval_point(actor, config, iteration=0, steps=0)]
    before = points[0]
    model.train()
    optimizer = torch.optim.Adam(model.parameters(), lr=config.learning_rate)
    rollout = BreakoutRollout(
        seed=config.seed,
        ticks_per_decision=config.ticks_per_decision,
        max_decisions=config.max_decisions,
    )
    observation = rollout.reset()
    history = []
    started = time.perf_counter()

    for iteration in range(1, config.iterations + 1):
        warmup = iteration <= config.critic_warmup_updates
        observations, actions, log_probs, rewards, terminated_flags, values = [], [], [], [], [], []
        episode_lengths, episode_returns = [], []
        running_return, running_length = 0.0, 0
        for _ in range(config.steps):
            tensor = torch.from_numpy(observation).unsqueeze(0).to(device)
            with torch.inference_mode():
                logits, value = model(tensor)
                distribution = torch.distributions.Categorical(logits=logits)
                action = distribution.sample()
                log_prob = distribution.log_prob(action)
            next_observation, reward, done, info = rollout.step(int(action))
            observations.append(observation)
            actions.append(int(action))
            log_probs.append(float(log_prob))
            rewards.append(reward)
            terminated_flags.append(1.0 if info["terminated"] else 0.0)
            values.append(float(value))
            observation = next_observation
            running_return += float(reward)
            running_length += 1
            if done:
                episode_returns.append(running_return)
                episode_lengths.append(running_length)
                running_return, running_length = 0.0, 0
                observation = rollout.reset()

        with torch.inference_mode():
            _, next_value = model(torch.from_numpy(observation).unsqueeze(0).to(device))
        reward_tensor = torch.tensor(rewards, dtype=torch.float32)
        value_tensor = torch.tensor(values, dtype=torch.float32)
        terminated_tensor = torch.tensor(terminated_flags, dtype=torch.float32)
        advantages, returns = compute_gae(
            reward_tensor,
            value_tensor,
            terminated_tensor,
            float(next_value),
            config.gamma,
            config.gae_lambda,
        )
        advantages = (advantages - advantages.mean()) / (advantages.std() + 1e-8)

        obs_tensor = torch.from_numpy(np.stack(observations)).float().to(device)
        action_tensor = torch.tensor(actions, dtype=torch.long, device=device)
        old_log_prob = torch.tensor(log_probs, dtype=torch.float32, device=device)
        advantages = advantages.to(device)
        returns = returns.to(device)

        total_loss, total_policy, total_value, total_entropy = 0.0, 0.0, 0.0, 0.0
        for _ in range(config.epochs):
            order = torch.randperm(len(observations))
            for start in range(0, len(observations), config.minibatch):
                batch = order[start : start + config.minibatch]
                logits, value = model(obs_tensor[batch])
                distribution = torch.distributions.Categorical(logits=logits)
                new_log_prob = distribution.log_prob(action_tensor[batch])
                ratio = (new_log_prob - old_log_prob[batch]).exp()
                surr1 = ratio * advantages[batch]
                surr2 = (
                    torch.clamp(ratio, 1 - config.clip_range, 1 + config.clip_range)
                    * advantages[batch]
                )
                policy_loss = -torch.min(surr1, surr2).mean()
                value_loss = F.mse_loss(value, returns[batch])
                entropy = distribution.entropy().mean()
                loss = ppo_loss(
                    policy_loss,
                    value_loss,
                    entropy,
                    warmup=warmup,
                    value_coef=config.value_coef,
                    entropy_coef=config.entropy_coef,
                )
                optimizer.zero_grad(set_to_none=True)
                loss.backward()
                nn.utils.clip_grad_norm_(model.parameters(), config.max_grad_norm)
                optimizer.step()
                total_loss += float(loss.item())
                total_policy += float(policy_loss.item())
                total_value += float(value_loss.item())
                total_entropy += float(entropy.item())
        batches = config.epochs * ((config.steps + config.minibatch - 1) // config.minibatch)
        history.append(
            {
                "iteration": iteration,
                "warmup": warmup,
                "loss": total_loss / batches,
                "policy_loss": total_policy / batches,
                "value_loss": total_value / batches,
                "entropy": total_entropy / batches,
                "rollout_episodes": len(episode_returns),
                "rollout_mean_length": float(np.mean(episode_lengths)) if episode_lengths else 0.0,
                "rollout_mean_return": float(np.mean(episode_returns)) if episode_returns else 0.0,
            }
        )
        if iteration in eval_at:
            model.eval()
            points.append(
                eval_point(model.actor, config, iteration=iteration, steps=iteration * config.steps)
            )
            model.train()

    model.eval()
    after = points[-1]
    agent = FastPolicyAgent(
        model.actor,
        FrameStack(),
        lambda index: KeyAction(keys=ACTION_KEYS[index]),
        device="cpu",
    )
    checkpoint = agent.save_checkpoint(
        config.out,
        action_names=ACTION_NAMES,
        action_keys=ACTION_KEYS,
        metrics={"ppo_mean_bricks": after["mean_bricks"], "ppo_mean_score": after["mean_score"]},
    )
    return {
        "checkpoint": str(checkpoint),
        "seed": config.seed,
        "bc_eval": before,
        "ppo_eval": after,
        "eval_points": points,
        "improved_bricks": after["mean_bricks"] > before["mean_bricks"],
        "improved_score": after["mean_score"] > before["mean_score"],
        "wall_clock_s": round(time.perf_counter() - started, 3),
        "history": history,
    }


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


def _mean(values: list[float]) -> float:
    return float(np.mean(values)) if values else 0.0


def _std(values: list[float]) -> float:
    return float(np.std(values)) if values else 0.0


def _git_commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def summarize_seed(report: dict) -> dict:
    points = report["eval_points"]
    mid = points[len(points) // 2] if len(points) > 2 else None
    return {
        "seed": report["seed"],
        "start": {
            "iteration": points[0]["iteration"],
            "bricks": points[0]["mean_bricks"],
            "score": points[0]["mean_score"],
        },
        "mid": (
            {
                "iteration": mid["iteration"],
                "bricks": mid["mean_bricks"],
                "score": mid["mean_score"],
            }
            if mid
            else None
        ),
        "final": {
            "iteration": points[-1]["iteration"],
            "bricks": points[-1]["mean_bricks"],
            "score": points[-1]["mean_score"],
        },
        "final_bricks": points[-1]["bricks"],
        "improved_bricks": report["improved_bricks"],
        "improved_score": report["improved_score"],
        "wall_clock_s": report["wall_clock_s"],
        "checkpoint": report["checkpoint"],
    }


def run_sweep(
    *,
    base_config: BreakoutPPOConfig,
    seeds: list[int],
    out_dir: Path,
    results_json: Path | None = None,
    report_md: Path | None = None,
    baselines: dict | None = None,
) -> dict:
    reports = []
    for seed in seeds:
        run_dir = out_dir / f"seed-{seed}"
        config = replace(base_config, seed=seed, out=run_dir / "ppo.pt")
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
            "game": "Breakout mirror (training.breakout_mirror) of games/web/breakout.html",
            "observation": "4x84x84 grayscale frame stack, pixels only",
            "actions": list(ACTION_NAMES),
            "ticks_per_decision": base_config.ticks_per_decision,
            "eval_policy": "greedy argmax",
            "eval_episodes": base_config.eval_episodes,
            "eval_max_decisions": base_config.eval_max_decisions,
            "eval_seeds": f"{base_config.eval_seed}..{base_config.eval_seed + base_config.eval_episodes - 1}",
            "seeds": seeds,
            **(baselines or {}),
        },
        "ppo_config": {
            key: str(value) if isinstance(value, Path) else value
            for key, value in asdict(base_config).items()
        },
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
        final_mean = _mean([row["final"]["score"] for row in payload["seeds"]])
        payload["protocol"]["three_x_random_score"] = 3.0 * random_score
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
        "# Breakout pixel-PPO learning curve",
        "",
        f"Generated {payload['generated_utc']} at commit `{payload['git_commit']}`. "
        "Training runs in the exact Breakout mirror; the policy sees only 4x84x84 grayscale pixels.",
        "",
        "## Protocol",
        "",
        f"- Game: {protocol['game']}",
        f"- Actions: {', '.join(protocol['actions'])}, {protocol['ticks_per_decision']} physics ticks per decision",
        f"- PPO: {config['iterations']} iterations x {config['steps']} decisions, "
        f"{config['epochs']} epochs, minibatch {config['minibatch']}, lr {config['learning_rate']}, "
        f"clip {config['clip_range']}, entropy {config['entropy_coef']}, "
        f"critic warm-up {config['critic_warmup_updates']} iterations",
        f"- Eval: greedy, {protocol['eval_episodes']} episodes x "
        f"{protocol['eval_max_decisions']} decisions, fixed seeds {protocol['eval_seeds']}",
        "",
        "## Per-seed results",
        "",
        "| seed | start bricks | mid bricks | final bricks | improved |",
        "|---|---|---|---|---|",
    ]
    for row in rows:
        mid = row["mid"] or {"bricks": 0.0}
        lines.append(
            f"| {row['seed']} | {row['start']['bricks']:.2f} | {mid['bricks']:.2f} | "
            f"{row['final']['bricks']:.2f} | {'yes' if row['improved_bricks'] else 'no'} |"
        )
    final_bricks = [row["final"]["bricks"] for row in rows]
    lines += [
        f"| mean±std | | | {_mean(final_bricks):.2f}±{_std(final_bricks):.2f} | |",
        "",
        "Final per-episode bricks: "
        + "; ".join(f"seed {row['seed']}: {row['final_bricks']}" for row in rows),
        "",
        "## Baselines and acceptance",
        "",
    ]
    random = protocol.get("random_baseline")
    if random:
        lines.append(
            f"- Uniform-random policy: {random['mean_bricks']:.2f} bricks over {random['episodes']} episodes."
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
        "python -m training.breakout_ppo --seeds "
        + " ".join(str(seed) for seed in protocol["seeds"])
        + f" --iterations {config['iterations']} --eval-at 50 "
        f"--critic-warmup {config['critic_warmup_updates']} --out-dir checkpoints/breakout_3seed",
        "```",
        "",
        "Checkpoints and per-seed CSVs stay under the gitignored `checkpoints/`; "
        "this report and its JSON are the tracked evidence.",
        "",
    ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PPO on pixel Breakout in the exact mirror.")
    parser.add_argument("--seeds", type=int, nargs="+", default=[0])
    parser.add_argument("--iterations", type=int, default=100)
    parser.add_argument("--steps", type=int, default=512)
    parser.add_argument("--epochs", type=int, default=4)
    parser.add_argument("--minibatch", type=int, default=128)
    parser.add_argument("--learning-rate", type=float, default=2.5e-4)
    parser.add_argument("--entropy-coef", type=float, default=0.01)
    parser.add_argument("--critic-warmup", type=int, default=0)
    parser.add_argument("--eval-at", type=int, nargs="*", default=[50])
    parser.add_argument("--eval-episodes", type=int, default=20)
    parser.add_argument("--eval-max-decisions", type=int, default=1000)
    parser.add_argument("--ticks-per-decision", type=int, default=TICKS_PER_DECISION)
    parser.add_argument("--out-dir", default="checkpoints/breakout_ppo")
    parser.add_argument("--results-json", default=None)
    parser.add_argument("--report-md", default=None)
    parser.add_argument("--random-episodes", type=int, default=20)
    parser.add_argument("--device", default="cpu")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    base_config = BreakoutPPOConfig(
        iterations=args.iterations,
        steps=args.steps,
        epochs=args.epochs,
        minibatch=args.minibatch,
        learning_rate=args.learning_rate,
        entropy_coef=args.entropy_coef,
        critic_warmup_updates=args.critic_warmup,
        eval_at=tuple(args.eval_at),
        eval_episodes=args.eval_episodes,
        eval_max_decisions=args.eval_max_decisions,
        ticks_per_decision=args.ticks_per_decision,
        device=args.device,
    )
    baselines = {"random_baseline": random_baseline(episodes=args.random_episodes)}
    payload = run_sweep(
        base_config=base_config,
        seeds=args.seeds,
        out_dir=Path(args.out_dir),
        results_json=Path(args.results_json) if args.results_json else None,
        report_md=Path(args.report_md) if args.report_md else None,
        baselines=baselines,
    )
    print(json.dumps(payload["protocol"].get("acceptance", {}), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
