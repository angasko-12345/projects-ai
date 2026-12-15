"""Shared pieces of the pixel-policy PPO trainers.

``ActorCritic`` pairs a :class:`agent.fast_policy.FastPolicyNet` actor with a
critic head that reads detached trunk features, so value gradients never
reshape the deployed policy. ``ppo_loss`` is the clipped-objective loss used by
both the Tetris and Breakout trainers.
"""

from __future__ import annotations

import torch
import torch.nn as nn

from agent.fast_policy import FastPolicyNet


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


def ppo_loss(
    policy_loss: torch.Tensor,
    value_loss: torch.Tensor,
    entropy: torch.Tensor,
    *,
    warmup: bool,
    value_coef: float,
    entropy_coef: float,
) -> torch.Tensor:
    """The PPO objective; during critic warm-up only the value term survives.

    ``ActorCritic`` feeds the critic detached trunk features, so excluding the
    policy and entropy terms cannot move the actor even though actor and critic
    share one optimizer.
    """
    if warmup:
        return value_coef * value_loss
    return policy_loss + value_coef * value_loss - entropy_coef * entropy
