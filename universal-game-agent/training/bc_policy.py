"""Behavioral cloning for browser-game demonstrations.

Reads episodes written by :class:`environment.human_recorder.HumanRecorder`,
stacks K grayscale frames per sample, downsamples the NOOP majority class and
trains a :class:`agent.fast_policy.FastPolicyNet` with a class-weighted
cross-entropy loss. Checkpoints are loadable by ``FastPolicyAgent`` and
contain only tensors plus primitive metadata.

Run from ``universal-game-agent/``::

    python -m training.bc_policy --data data/bc_demos --epochs 5 \
        --out checkpoints/bc/bc_policy.pt
"""

from __future__ import annotations

import argparse
import json
import random
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import torch
from torch import nn
from torch.utils.data import DataLoader, Dataset

from agent.fast_policy import FastPolicyAgent, FastPolicyNet, FrameStack
from environment.browser_env import KeyAction
from environment.human_recorder import Episode, load_episodes


@dataclass(frozen=True)
class BCConfig:
    """Everything one BC run needs; paths and hyper-parameters only."""

    data_dir: Path = Path("data/bc_demos")
    out: Path = Path("checkpoints/bc/bc_policy.pt")
    epochs: int = 5
    batch_size: int = 32
    learning_rate: float = 1e-3
    frame_size: int = 84
    frame_stack: int = 4
    feature_dim: int = 128
    num_actions: int = 7
    noop_ratio: float = 0.5
    per_class_cap: int | None = None
    class_alpha: float = 0.5
    val_fraction: float = 0.2
    seed: int = 0
    device: str = "cpu"
    num_workers: int = 0
    amp: bool = False

    def __post_init__(self) -> None:
        for name in (
            "epochs",
            "batch_size",
            "frame_size",
            "frame_stack",
            "feature_dim",
            "num_actions",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive int, got {value!r}")
        if self.learning_rate <= 0:
            raise ValueError(f"learning_rate must be positive, got {self.learning_rate!r}")
        if not 0.0 <= self.noop_ratio <= 1.0:
            raise ValueError(f"noop_ratio must be in [0, 1], got {self.noop_ratio!r}")
        if self.per_class_cap is not None and (
            isinstance(self.per_class_cap, bool)
            or not isinstance(self.per_class_cap, int)
            or self.per_class_cap <= 0
        ):
            raise ValueError(
                f"per_class_cap must be a positive int or None, got {self.per_class_cap!r}"
            )
        if self.class_alpha < 0:
            raise ValueError(f"class_alpha must be >= 0, got {self.class_alpha!r}")
        if not 0.0 <= self.val_fraction < 1.0:
            raise ValueError(f"val_fraction must be in [0, 1), got {self.val_fraction!r}")
        if isinstance(self.seed, bool) or not isinstance(self.seed, int):
            raise ValueError(f"seed must be an int, got {self.seed!r}")
        if (
            isinstance(self.num_workers, bool)
            or not isinstance(self.num_workers, int)
            or self.num_workers < 0
        ):
            raise ValueError(f"num_workers must be a non-negative int, got {self.num_workers!r}")


def resolve_device(name: str) -> torch.device:
    """``auto`` picks CUDA when present; an explicit cuda request must be real."""
    if name == "auto":
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    device = torch.device(name)
    if device.type == "cuda" and not torch.cuda.is_available():
        raise ValueError("device 'cuda' was requested but CUDA is not available")
    return device


def split_episode_ids(count: int, val_fraction: float, seed: int) -> tuple[list[int], list[int]]:
    """Split by episode, never by frame, so overlapping stacks cannot leak."""
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise ValueError(f"count must be a non-negative int, got {count!r}")
    ids = list(range(count))
    if count < 2 or val_fraction <= 0:
        return ids, []
    random.Random(seed).shuffle(ids)
    val_count = min(max(1, int(round(count * val_fraction))), count - 1)
    return sorted(ids[val_count:]), sorted(ids[:val_count])


def downsample_noop(
    actions: np.ndarray,
    noop_ratio: float = 0.5,
    seed: int = 0,
    noop_action: int = 0,
    max_noop_without_other: int = 100,
) -> np.ndarray:
    """Indices to keep: all non-NOOP plus a capped, seeded sample of NOOPs."""
    actions = np.asarray(actions)
    if actions.ndim != 1:
        raise ValueError(f"actions must be 1D, got {actions.shape}")
    if not 0.0 <= noop_ratio <= 1.0:
        raise ValueError(f"noop_ratio must be in [0, 1], got {noop_ratio!r}")
    noop = np.flatnonzero(actions == noop_action)
    other = np.flatnonzero(actions != noop_action)
    budget = (
        min(len(noop), max_noop_without_other)
        if len(other) == 0
        else (min(len(noop), int(round(noop_ratio * len(other)))))
    )
    rng = np.random.default_rng(seed)
    kept_noop = rng.choice(noop, size=budget, replace=False) if budget else np.empty(0, dtype=int)
    kept = np.concatenate([other, kept_noop]).astype(int)
    kept.sort()
    return kept


def cap_per_class(
    indices: np.ndarray,
    labels: np.ndarray,
    per_class: int,
    seed: int = 0,
) -> np.ndarray:
    """Cap each action class at ``per_class`` samples with a seeded subset.

    Applied to training sample indices (one index = one contiguous K-frame
    stack), never to raw steps inside an episode, so temporal order stays
    intact.
    """
    indices = np.asarray(indices, dtype=np.int64)
    labels = np.asarray(labels, dtype=np.int64)
    if indices.ndim != 1 or indices.shape != labels.shape:
        raise ValueError(
            f"indices and labels must be matching 1D arrays, got {indices.shape} {labels.shape}"
        )
    if isinstance(per_class, bool) or not isinstance(per_class, int) or per_class <= 0:
        raise ValueError(f"per_class must be a positive int, got {per_class!r}")
    rng = np.random.default_rng(seed)
    kept = []
    for action in np.unique(labels):
        group = indices[labels == action]
        if len(group) > per_class:
            group = rng.choice(group, size=per_class, replace=False)
        kept.append(group)
    if not kept:
        return np.empty(0, dtype=np.int64)
    return np.sort(np.concatenate(kept).astype(np.int64))


def class_weights(actions: np.ndarray, num_actions: int, alpha: float = 0.5) -> np.ndarray:
    """``(1/count) ** alpha`` per present class, normalized to mean 1.

    A class with zero samples gets weight exactly ``0.0``: it contributes no
    loss and can never divide by zero (NOOP and SOFT_DROP are commonly
    absent from Dellacherie teacher data).
    """
    if num_actions <= 0:
        raise ValueError(f"num_actions must be positive, got {num_actions!r}")
    if alpha < 0:
        raise ValueError(f"alpha must be >= 0, got {alpha!r}")
    actions = np.asarray(actions, dtype=np.int64)
    if actions.size and (actions.min() < 0 or actions.max() >= num_actions):
        raise ValueError(f"actions must be in [0, {num_actions})")
    counts = np.bincount(actions, minlength=num_actions).astype(np.float64)
    weights = np.zeros(num_actions, dtype=np.float64)
    present_counts = counts[counts > 0]
    if present_counts.size == 0:
        return weights
    inverse = (1.0 / present_counts) ** alpha
    inverse *= present_counts.size / inverse.sum()
    weights[counts > 0] = inverse
    weights[counts == 0] = 0.0  # explicit: absent classes never contribute loss
    return weights


class StackedFrameDataset(Dataset):
    """One sample per (episode, frame index): K stacked frames -> action label."""

    def __init__(self, episodes: list[Episode], pairs: list[tuple[int, int]], k: int = 4):
        if k <= 0:
            raise ValueError(f"k must be positive, got {k!r}")
        for episode_index, frame_index in pairs:
            if not 0 <= episode_index < len(episodes):
                raise ValueError(f"episode index {episode_index} out of range")
            if not 0 <= frame_index < episodes[episode_index].length:
                raise ValueError(f"frame index {frame_index} out of range")
        self.episodes = episodes
        self.pairs = list(pairs)
        self.k = k

    def __len__(self) -> int:
        return len(self.pairs)

    def __getitem__(self, index: int) -> tuple[torch.Tensor, torch.Tensor]:
        episode_index, frame_index = self.pairs[index]
        episode = self.episodes[episode_index]
        start = max(0, frame_index - self.k + 1)
        window = episode.frames[start : frame_index + 1]
        if window.shape[0] < self.k:
            padding = np.repeat(window[:1], self.k - window.shape[0], axis=0)
            window = np.concatenate([padding, window], axis=0)
        frames = torch.from_numpy(window.astype(np.float32) / 255.0)
        label = torch.tensor(int(episode.actions[frame_index]), dtype=torch.long)
        return frames, label


def pairs_for(episodes: list[Episode], ids: list[int]) -> list[tuple[int, int]]:
    return [(episode_id, t) for episode_id in ids for t in range(episodes[episode_id].length)]


def evaluate_policy(
    model: nn.Module,
    loader: DataLoader,
    loss_fn: nn.Module,
    device: torch.device,
    num_actions: int,
) -> dict:
    """Loss, accuracy and per-class recall over a loader."""
    model.eval()
    total_loss = 0.0
    total = 0
    predictions: list[int] = []
    labels: list[int] = []
    with torch.no_grad():
        for frames, targets in loader:
            frames, targets = frames.to(device), targets.to(device)
            logits = model(frames)
            total_loss += float(loss_fn(logits, targets).item()) * targets.shape[0]
            total += targets.shape[0]
            predictions.extend(logits.argmax(dim=1).tolist())
            labels.extend(targets.tolist())
    predicted = np.asarray(predictions, dtype=np.int64)
    actual = np.asarray(labels, dtype=np.int64)
    recall = {}
    for action in range(num_actions):
        mask = actual == action
        recall[str(action)] = float((predicted[mask] == action).mean()) if mask.any() else None
    return {
        "loss": total_loss / max(total, 1),
        "accuracy": float((predicted == actual).mean()) if total else 0.0,
        "per_class_recall": recall,
        "samples": total,
    }


def train_bc(
    config: BCConfig,
    *,
    action_names: tuple[str, ...] = (),
    action_keys: tuple[tuple[str, ...], ...] = (),
    episodes: list[Episode] | None = None,
) -> dict:
    """Train one BC policy and write its checkpoint; returns a report dict."""
    torch.manual_seed(config.seed)
    np.random.seed(config.seed)
    if episodes is None:
        episodes = load_episodes(config.data_dir, size=config.frame_size)
    if not episodes:
        raise ValueError(f"no demonstration episodes found in {config.data_dir}")

    train_ids, val_ids = split_episode_ids(len(episodes), config.val_fraction, config.seed)
    train_pairs = pairs_for(episodes, train_ids)
    val_pairs = pairs_for(episodes, val_ids)
    if not train_pairs:
        raise ValueError("the training split has no samples")

    labels = np.array([episodes[e].actions[t] for e, t in train_pairs], dtype=np.int64)
    kept = downsample_noop(labels, config.noop_ratio, config.seed)
    if config.per_class_cap is not None:
        kept = cap_per_class(kept, labels[kept], config.per_class_cap, config.seed)
    if kept.size == 0:
        raise ValueError("no training samples left after balancing")
    train_pairs = [train_pairs[index] for index in kept]
    kept_labels = labels[kept]
    weights = class_weights(kept_labels, config.num_actions, config.class_alpha)

    device = resolve_device(config.device)
    train_loader = DataLoader(
        StackedFrameDataset(episodes, train_pairs, k=config.frame_stack),
        batch_size=config.batch_size,
        shuffle=True,
        num_workers=config.num_workers,
    )
    val_loader = DataLoader(
        StackedFrameDataset(episodes, val_pairs, k=config.frame_stack),
        batch_size=config.batch_size,
        shuffle=False,
        num_workers=config.num_workers,
    )

    model = FastPolicyNet(
        num_actions=config.num_actions,
        in_channels=config.frame_stack,
        frame_size=config.frame_size,
        feature_dim=config.feature_dim,
    ).to(device)
    optimizer = torch.optim.Adam(model.parameters(), lr=config.learning_rate)
    loss_fn = nn.CrossEntropyLoss(weight=torch.tensor(weights, dtype=torch.float32, device=device))
    use_amp = bool(config.amp) and device.type == "cuda"
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)

    history = []
    best_accuracy = -1.0
    best_state = None
    for epoch in range(1, config.epochs + 1):
        model.train()
        running_loss = 0.0
        seen = 0
        correct = 0
        for frames, targets in train_loader:
            frames, targets = frames.to(device), targets.to(device)
            optimizer.zero_grad(set_to_none=True)
            with torch.amp.autocast("cuda", enabled=use_amp):
                logits = model(frames)
                loss = loss_fn(logits, targets)
            scaler.scale(loss).backward()
            scaler.step(optimizer)
            scaler.update()
            running_loss += float(loss.item()) * targets.shape[0]
            seen += targets.shape[0]
            correct += int((logits.argmax(dim=1) == targets).sum().item())
        train_metrics = {
            "loss": running_loss / max(seen, 1),
            "accuracy": correct / max(seen, 1),
        }
        val_metrics = (
            evaluate_policy(model, val_loader, loss_fn, device, config.num_actions)
            if val_pairs
            else {"loss": None, "accuracy": None, "per_class_recall": {}, "samples": 0}
        )
        accuracy = (
            val_metrics["accuracy"]
            if val_metrics["accuracy"] is not None
            else train_metrics["accuracy"]
        )
        history.append({"epoch": epoch, "train": train_metrics, "val": val_metrics})
        if accuracy > best_accuracy:
            best_accuracy = accuracy
            best_state = {key: value.detach().clone() for key, value in model.state_dict().items()}

    if best_state is not None:
        model.load_state_dict(best_state)
    agent = FastPolicyAgent(
        model,
        FrameStack(k=config.frame_stack, size=config.frame_size),
        action_decoder=lambda index: KeyAction(),  # checkpoint writing does not decode
        device="cpu",
    )
    checkpoint = agent.save_checkpoint(
        config.out,
        action_names=action_names,
        action_keys=action_keys,
        metrics={"best_accuracy": best_accuracy},
    )
    return {
        "checkpoint": str(checkpoint),
        "device": str(device),
        "epochs": len(history),
        "train_samples": len(train_pairs),
        "val_samples": len(val_pairs),
        "noop_kept": int((kept_labels == 0).sum()),
        "noop_original": int((labels == 0).sum()),
        "class_weights": [float(value) for value in weights],
        "best_accuracy": float(best_accuracy),
        "history": history,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Behavioral cloning from browser demonstrations.")
    parser.add_argument("--data", default="data/bc_demos", help="directory of .npz episodes")
    parser.add_argument("--out", default="checkpoints/bc/bc_policy.pt", help="checkpoint path")
    parser.add_argument("--epochs", type=int, default=5)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--learning-rate", type=float, default=1e-3)
    parser.add_argument("--frame-size", type=int, default=84)
    parser.add_argument("--frame-stack", type=int, default=4)
    parser.add_argument("--feature-dim", type=int, default=128)
    parser.add_argument("--num-actions", type=int, default=7)
    parser.add_argument("--noop-ratio", type=float, default=0.5)
    parser.add_argument(
        "--per-class", type=int, default=None, help="cap each action class at N stacked samples"
    )
    parser.add_argument("--class-alpha", type=float, default=0.5)
    parser.add_argument("--val-fraction", type=float, default=0.2)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--device", default="cpu", help="cpu, cuda or auto")
    parser.add_argument("--num-workers", type=int, default=0)
    parser.add_argument("--amp", action="store_true", help="mixed precision on CUDA")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    from environment.browser_tetris import ACTION_KEYS, ACTION_NAMES

    config = BCConfig(
        data_dir=Path(args.data),
        out=Path(args.out),
        epochs=args.epochs,
        batch_size=args.batch_size,
        learning_rate=args.learning_rate,
        frame_size=args.frame_size,
        frame_stack=args.frame_stack,
        feature_dim=args.feature_dim,
        num_actions=args.num_actions,
        noop_ratio=args.noop_ratio,
        per_class_cap=args.per_class,
        class_alpha=args.class_alpha,
        val_fraction=args.val_fraction,
        seed=args.seed,
        device=args.device,
        num_workers=args.num_workers,
        amp=args.amp,
    )
    try:
        report = train_bc(config, action_names=ACTION_NAMES, action_keys=ACTION_KEYS)
    except (FileNotFoundError, ValueError) as exc:
        print(f"bc error: {exc}")
        return 2
    summary = {
        key: report[key]
        for key in (
            "checkpoint",
            "device",
            "train_samples",
            "val_samples",
            "noop_original",
            "noop_kept",
            "best_accuracy",
        )
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
