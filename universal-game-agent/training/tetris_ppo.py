"""PPO fine-tuning for the Tetris Tier 2 policy, warm-started from BC.

The actor is the :class:`agent.fast_policy.FastPolicyNet` restored from a
BC checkpoint; a critic head shares its convolutional trunk. Rollouts run
in the pure-Python Tetris mirror from :mod:`training.tetris_teacher`, so no
browser is needed for training. The saved artifact is still a plain
FastPolicy checkpoint, so ``FastPolicyAgent`` loads it unchanged.

Run from ``universal-game-agent/``::

    python -m training.tetris_ppo --bc-checkpoint checkpoints/bc/teacher.pt \
        --iterations 20 --steps 512 --out checkpoints/bc/teacher_ppo.pt
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
from torch.nn import functional as F

from agent.fast_policy import FastPolicyAgent, FastPolicyNet, FrameStack
from environment.browser_env import KeyAction
from environment.browser_tetris import ACTION_KEYS, ACTION_NAMES
from training.pixel_ppo import ActorCritic, ppo_loss
from training.ppo import compute_gae
from training.tetris_teacher import TetrisGame, board_features, render_native


@dataclass(frozen=True)
class PPOConfig:
    bc_checkpoint: Path = Path("checkpoints/bc/teacher.pt")
    out: Path = Path("checkpoints/bc/teacher_ppo.pt")
    iterations: int = 20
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
    gravity_every: int = 8
    max_episode_steps: int = 800
    eval_episodes: int = 3
    eval_max_actions: int = 400
    eval_seed: int = 100
    # Iterations at which to evaluate in addition to iteration 0 and the last
    # one. The mid-run points are what make a learning curve readable.
    eval_at: tuple[int, ...] = ()
    # Freeze the actor (policy/entropy loss off) for this many initial
    # iterations so a cold critic cannot damage the warm-started actor.
    critic_warmup_updates: int = 0
    terminal_penalty: float = 5.0
    reward_score: float = 0.0
    reward_teacher: float = 0.0
    seed: int = 0
    device: str = "cpu"

    def __post_init__(self) -> None:
        for name in (
            "iterations",
            "steps",
            "epochs",
            "minibatch",
            "gravity_every",
            "max_episode_steps",
            "eval_episodes",
            "eval_max_actions",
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
        if (
            isinstance(self.terminal_penalty, bool)
            or not isinstance(self.terminal_penalty, (int, float))
            or self.terminal_penalty < 0
        ):
            raise ValueError(
                f"terminal_penalty must be a non-negative number, got {self.terminal_penalty!r}"
            )
        if (
            isinstance(self.reward_score, bool)
            or not isinstance(self.reward_score, (int, float))
            or self.reward_score < 0
        ):
            raise ValueError(
                f"reward_score must be a non-negative number, got {self.reward_score!r}"
            )
        if (
            isinstance(self.reward_teacher, bool)
            or not isinstance(self.reward_teacher, (int, float))
            or self.reward_teacher < 0
        ):
            raise ValueError(
                f"reward_teacher must be a non-negative number, got {self.reward_teacher!r}"
            )
        if not 0.0 < self.clip_range < 1.0:
            raise ValueError(f"clip_range must be in (0, 1), got {self.clip_range!r}")


@dataclass(frozen=True)
class RewardConfig:
    """Per-step shaping for :class:`TetrisRollout`.

    Charges only *increases* in holes/height (a potential difference, not an
    accumulating rent) and pays a terminal penalty, so surviving and clearing
    lines dominates ending the episode early. The defaults are the measured
    v2 shaping from the Issue #15 pilot: the original absolute-height charge
    drove the eval score 476 -> 171 because dying truncated the negative
    stream.
    """

    step: float = 0.01
    line: float = 10.0
    hole: float = 0.5
    height: float = 0.05
    terminal: float = 5.0
    # Weight on the game's own score delta. The page's score is the evaluated
    # metric, so this aligns training return with evaluation.
    score: float = 0.0
    # Weight on a potential-based board evaluation (holes, height, bumpiness).
    # Shaping only; the policy never sees the board features.
    teacher: float = 0.0
    gamma: float = 0.99

    def __post_init__(self) -> None:
        for name in ("step", "line", "hole", "height", "terminal", "score", "teacher"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise ValueError(f"{name} must be a non-negative number, got {value!r}")


class TetrisRollout:
    """Pixel observations from the Python Tetris, with a shaped reward."""

    def __init__(
        self,
        *,
        seed: int = 0,
        gravity_every: int = 8,
        max_episode_steps: int = 800,
        frame_stack: int = 4,
        reward: RewardConfig | None = None,
    ):
        self.seed = seed
        self.gravity_every = gravity_every
        self.max_episode_steps = max_episode_steps
        self.reward_config = reward if reward is not None else RewardConfig()
        self.stack = FrameStack(k=frame_stack)
        self.game = TetrisGame(seed)
        self.steps = 0
        self.episode = 0
        self.gravity_counter = 0
        self._previous = self._baseline()
        self._shaping_value = self._potential(self.game.board)

    def _baseline(self) -> dict:
        features = board_features(self.game.board)
        return {
            "lines": self.game.lines,
            "score": self.game.score,
            "holes": features["holes"],
            "height": features["aggregate_height"],
        }

    def _potential(self, board) -> float:
        """Potential-based shaping value: better boards are worth more."""
        features = board_features(board)
        raw = (
            4.0 * features["holes"]
            + 1.0 * features["aggregate_height"]
            + 0.5 * features["bumpiness"]
        )
        return -self.reward_config.teacher * raw

    def reset(self) -> np.ndarray:
        self.episode += 1
        self.game = TetrisGame(self.seed + self.episode)
        self.stack = FrameStack(k=self.stack.k, size=self.stack.size)
        frame = render_native(self.game.board, self.game.piece)
        self.stack.reset(frame)
        self.steps = 0
        self.gravity_counter = 0
        self._previous = self._baseline()
        self._shaping_value = self._potential(self.game.board)
        return self.stack.array()

    def step(self, action: int):
        before_piece = self.game.piece_id
        previous = self._previous
        self.game.apply_action(action)
        self.steps += 1
        self.gravity_counter += 1
        if self.gravity_counter % self.gravity_every == 0:
            self.game.gravity()
        features = board_features(self.game.board)
        shaping = self.reward_config
        reward = shaping.step
        reward += shaping.line * (self.game.lines - previous["lines"])
        reward += shaping.score * (self.game.score - previous["score"])
        reward -= shaping.hole * max(0, features["holes"] - previous["holes"])
        reward -= shaping.height * max(0, features["aggregate_height"] - previous["height"])
        if shaping.teacher:
            potential = self._potential(self.game.board)
            reward += shaping.gamma * potential - self._shaping_value
            self._shaping_value = potential
        terminated = bool(self.game.game_over)
        if terminated:
            reward -= shaping.terminal
        if self.game.piece_id != before_piece:
            self._previous = {
                "lines": self.game.lines,
                "score": self.game.score,
                "holes": features["holes"],
                "height": features["aggregate_height"],
            }
        frame = render_native(self.game.board, self.game.piece)
        observation = self.stack.push(frame)
        truncated = not terminated and self.steps >= self.max_episode_steps
        return observation, float(reward), terminated or truncated, {"terminated": terminated}


def evaluate_actor(
    actor: FastPolicyNet,
    *,
    episodes: int = 5,
    max_actions: int = 800,
    gravity_every: int = 8,
    seed: int = 100,
) -> dict:
    """Greedy policy evaluation in the Python model (no browser)."""
    actor.eval()
    stack = FrameStack()
    lines, scores = [], []
    for episode in range(episodes):
        game = TetrisGame(seed + episode)
        stack.reset(render_native(game.board, game.piece))
        actions = 0
        while not game.game_over and actions < max_actions:
            tensor = torch.from_numpy(stack.array()).unsqueeze(0)
            with torch.inference_mode():
                index = int(actor(tensor).argmax(dim=1))
            game.apply_action(index)
            actions += 1
            if actions % gravity_every == 0:
                game.gravity()
            stack.push(render_native(game.board, game.piece))
        lines.append(game.lines)
        scores.append(game.score)
    return {
        "episodes": episodes,
        "mean_lines": float(np.mean(lines)),
        "mean_score": float(np.mean(scores)),
        "lines": lines,
        "scores": scores,
    }


def load_bc_actor(path: str | Path) -> tuple[FastPolicyNet, dict]:
    payload = torch.load(Path(path), map_location="cpu", weights_only=True)
    if (
        not isinstance(payload, dict)
        or "model_state" not in payload
        or "model_config" not in payload
    ):
        raise ValueError(f"{path} is not a FastPolicy checkpoint")
    actor = FastPolicyNet(**payload["model_config"])
    actor.load_state_dict(payload["model_state"])
    return actor, payload


def eval_point(actor: FastPolicyNet, config: PPOConfig, *, iteration: int, steps: int) -> dict:
    """One fixed-protocol greedy evaluation: same seeds, same episode budget."""
    report = evaluate_actor(
        actor,
        episodes=config.eval_episodes,
        max_actions=config.eval_max_actions,
        gravity_every=config.gravity_every,
        seed=config.eval_seed,
    )
    return {"iteration": iteration, "steps": steps, **report}


def train_ppo(config: PPOConfig) -> dict:
    torch.manual_seed(config.seed)
    np.random.seed(config.seed)
    device = torch.device(config.device)
    actor, payload = load_bc_actor(config.bc_checkpoint)
    model = ActorCritic(actor).to(device)
    eval_at = {0, config.iterations, *config.eval_at}
    points = [eval_point(actor, config, iteration=0, steps=0)]
    before = points[0]
    model.to(device)
    model.train()

    optimizer = torch.optim.Adam(model.parameters(), lr=config.learning_rate)
    rollout = TetrisRollout(
        seed=config.seed,
        gravity_every=config.gravity_every,
        max_episode_steps=config.max_episode_steps,
        frame_stack=payload.get("frame_stack", {}).get("k", 4),
        reward=RewardConfig(
            terminal=config.terminal_penalty,
            score=config.reward_score,
            teacher=config.reward_teacher,
            gamma=config.gamma,
        ),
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
    action_keys = payload.get("action_keys") or [list(keys) for keys in ACTION_KEYS]
    action_names = payload.get("action_names") or list(ACTION_NAMES)

    def decode(index: int) -> KeyAction:
        if not 0 <= index < len(action_keys):
            raise ValueError(f"action index {index} outside {len(action_keys)} actions")
        return KeyAction(keys=tuple(action_keys[index]))

    agent = FastPolicyAgent(
        model.actor,
        FrameStack(
            k=payload.get("frame_stack", {}).get("k", 4),
            size=payload.get("frame_stack", {}).get("size", 84),
        ),
        decode,
        device="cpu",
    )
    checkpoint = agent.save_checkpoint(
        config.out,
        action_names=action_names,
        action_keys=[tuple(keys) for keys in action_keys],
        metrics={"ppo_mean_lines": after["mean_lines"], "ppo_mean_score": after["mean_score"]},
    )
    return {
        "checkpoint": str(checkpoint),
        "seed": config.seed,
        "bc_eval": before,
        "ppo_eval": after,
        "eval_points": points,
        "improved_lines": after["mean_lines"] > before["mean_lines"],
        "improved_score": after["mean_score"] > before["mean_score"],
        "wall_clock_s": round(time.perf_counter() - started, 3),
        "history": history,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PPO fine-tune a BC Tetris policy.")
    parser.add_argument("--bc-checkpoint", default="checkpoints/bc/teacher.pt")
    parser.add_argument("--out", default="checkpoints/bc/teacher_ppo.pt")
    parser.add_argument("--iterations", type=int, default=20)
    parser.add_argument("--steps", type=int, default=512)
    parser.add_argument("--epochs", type=int, default=4)
    parser.add_argument("--minibatch", type=int, default=128)
    parser.add_argument("--learning-rate", type=float, default=2.5e-4)
    parser.add_argument("--gravity-every", type=int, default=8)
    parser.add_argument("--critic-warmup", type=int, default=0)
    parser.add_argument("--terminal-penalty", type=float, default=5.0)
    parser.add_argument("--reward-score", type=float, default=0.0)
    parser.add_argument("--reward-teacher", type=float, default=0.0)
    parser.add_argument("--eval-at", type=int, nargs="*", default=[])
    parser.add_argument("--eval-episodes", type=int, default=10)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--device", default="cpu", help="cpu, cuda or auto")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    device = args.device
    if device == "auto":
        device = "cuda" if torch.cuda.is_available() else "cpu"
    config = PPOConfig(
        bc_checkpoint=Path(args.bc_checkpoint),
        out=Path(args.out),
        iterations=args.iterations,
        steps=args.steps,
        epochs=args.epochs,
        minibatch=args.minibatch,
        learning_rate=args.learning_rate,
        gravity_every=args.gravity_every,
        critic_warmup_updates=args.critic_warmup,
        terminal_penalty=args.terminal_penalty,
        reward_score=args.reward_score,
        reward_teacher=args.reward_teacher,
        eval_at=tuple(args.eval_at),
        eval_episodes=args.eval_episodes,
        seed=args.seed,
        device=device,
    )
    try:
        report = train_ppo(config)
    except (FileNotFoundError, ValueError) as exc:
        print(f"ppo error: {exc}")
        return 2
    summary = {
        "checkpoint": report["checkpoint"],
        "seed": report["seed"],
        "improved_lines": report["improved_lines"],
        "improved_score": report["improved_score"],
        "bc_lines": report["bc_eval"]["mean_lines"],
        "bc_score": report["bc_eval"]["mean_score"],
        "ppo_lines": report["ppo_eval"]["mean_lines"],
        "ppo_score": report["ppo_eval"]["mean_score"],
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
