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
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
from torch.nn import functional as F

from agent.fast_policy import FastPolicyAgent, FastPolicyNet, FrameStack
from environment.browser_env import KeyAction
from environment.browser_tetris import ACTION_KEYS, ACTION_NAMES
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
        if self.learning_rate <= 0:
            raise ValueError(f"learning_rate must be positive, got {self.learning_rate!r}")
        if not 0.0 < self.clip_range < 1.0:
            raise ValueError(f"clip_range must be in (0, 1), got {self.clip_range!r}")


class ActorCritic(nn.Module):
    """A FastPolicyNet actor with a separate critic head on its trunk."""

    def __init__(self, actor: FastPolicyNet):
        super().__init__()
        self.actor = actor
        trunk_features = actor.head[0].in_features
        self.critic = nn.Sequential(
            nn.Linear(trunk_features, 128),
            nn.ReLU(),
            nn.Linear(128, 1),
        )

    def forward(self, obs: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        features = self.actor.features(obs.float())
        # The critic reads detached features: value gradients must not
        # reshape the policy trunk that FastPolicyAgent deploys.
        return self.actor.head(features), self.critic(features.detach()).squeeze(-1)


class TetrisRollout:
    """Pixel observations from the Python Tetris, with a shaped reward."""

    def __init__(
        self,
        *,
        seed: int = 0,
        gravity_every: int = 8,
        max_episode_steps: int = 800,
        frame_stack: int = 4,
    ):
        self.seed = seed
        self.gravity_every = gravity_every
        self.max_episode_steps = max_episode_steps
        self.stack = FrameStack(k=frame_stack)
        self.game = TetrisGame(seed)
        self.steps = 0
        self.episode = 0
        self.gravity_counter = 0
        self._previous = self._baseline()

    def _baseline(self) -> dict:
        features = board_features(self.game.board)
        return {
            "lines": self.game.lines,
            "holes": features["holes"],
            "height": features["aggregate_height"],
        }

    def reset(self) -> np.ndarray:
        self.episode += 1
        self.game = TetrisGame(self.seed + self.episode)
        self.stack = FrameStack(k=self.stack.k, size=self.stack.size)
        frame = render_native(self.game.board, self.game.piece)
        self.stack.reset(frame)
        self.steps = 0
        self.gravity_counter = 0
        self._previous = self._baseline()
        return self.stack.array()

    def step(self, action: int):
        before_piece = self.game.piece_id
        self.game.apply_action(action)
        self.steps += 1
        self.gravity_counter += 1
        if self.gravity_counter % self.gravity_every == 0:
            self.game.gravity()
        features = board_features(self.game.board)
        reward = 0.01
        reward += 10.0 * (self.game.lines - self._previous["lines"])
        reward -= 0.02 * max(0, features["holes"] - self._previous["holes"])
        reward -= 0.002 * features["aggregate_height"]
        if self.game.piece_id != before_piece:
            self._previous = {
                "lines": self.game.lines,
                "holes": features["holes"],
                "height": features["aggregate_height"],
            }
        frame = render_native(self.game.board, self.game.piece)
        observation = self.stack.push(frame)
        terminated = bool(self.game.game_over)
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


def train_ppo(config: PPOConfig) -> dict:
    torch.manual_seed(config.seed)
    np.random.seed(config.seed)
    device = torch.device(config.device)
    actor, payload = load_bc_actor(config.bc_checkpoint)
    model = ActorCritic(actor).to(device)
    before = evaluate_actor(
        actor.cpu(),
        episodes=config.eval_episodes,
        max_actions=config.eval_max_actions,
        gravity_every=config.gravity_every,
    )
    model.to(device)
    model.train()

    optimizer = torch.optim.Adam(model.parameters(), lr=config.learning_rate)
    rollout = TetrisRollout(
        seed=config.seed,
        gravity_every=config.gravity_every,
        max_episode_steps=config.max_episode_steps,
        frame_stack=payload.get("frame_stack", {}).get("k", 4),
    )
    observation = rollout.reset()
    history = []

    for iteration in range(1, config.iterations + 1):
        observations, actions, log_probs, rewards, terminated_flags, values = [], [], [], [], [], []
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
            if done:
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

        total_loss = 0.0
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
                loss = policy_loss + config.value_coef * value_loss - config.entropy_coef * entropy
                optimizer.zero_grad(set_to_none=True)
                loss.backward()
                nn.utils.clip_grad_norm_(model.parameters(), config.max_grad_norm)
                optimizer.step()
                total_loss += float(loss.item())
        history.append({"iteration": iteration, "loss": total_loss})

    model.eval()
    after = evaluate_actor(
        model.actor.cpu(),
        episodes=config.eval_episodes,
        max_actions=config.eval_max_actions,
        gravity_every=config.gravity_every,
    )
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
        "bc_eval": before,
        "ppo_eval": after,
        "improved_lines": after["mean_lines"] > before["mean_lines"],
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
        "improved_lines": report["improved_lines"],
        "bc_lines": report["bc_eval"]["mean_lines"],
        "bc_score": report["bc_eval"]["mean_score"],
        "ppo_lines": report["ppo_eval"]["mean_lines"],
        "ppo_score": report["ppo_eval"]["mean_score"],
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
