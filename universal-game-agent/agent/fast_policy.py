"""Tier 2 fast policy: pixel-only CNN inference behind the Agent contract.

:class:`FastPolicyAgent` reads only ``Observation.frame`` (never
``dom_state``), keeps a K-frame grayscale stack and turns an argmax action
index into a bridge ``KeyAction``. It is game-agnostic: the action decoder
is injected, or restored from a checkpoint's primitive action metadata.

Checkpoints contain only tensors plus JSON-compatible primitives
(dict/list/str/int/float), so they load with ``torch.load(...,
weights_only=True)``.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn

from environment.browser_env import KeyAction, Observation
from environment.preprocessing import TARGET_SIZE, preprocess_frame_u8

CHECKPOINT_FORMAT = "uga-fast-policy"
CHECKPOINT_VERSION = 1


class FrameStack:
    """K-frame grayscale stack, oldest to newest, float32 in ``[0, 1]``.

    Frames are quantized to uint8 with the shared
    :func:`environment.preprocessing.preprocess_frame_u8` before dividing
    by 255, the exact representation stored in demonstration episodes.
    """

    def __init__(self, k: int = 4, size: int = TARGET_SIZE):
        if isinstance(k, bool) or not isinstance(k, int) or k <= 0:
            raise ValueError(f"k must be a positive int, got {k!r}")
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise ValueError(f"size must be a positive int, got {size!r}")
        self.k = k
        self.size = size
        self._frames: deque[np.ndarray] = deque(maxlen=k)

    def reset(self, frame_rgb: np.ndarray | None = None) -> np.ndarray | None:
        self._frames.clear()
        if frame_rgb is None:
            return None
        return self.push(frame_rgb)

    def push(self, frame_rgb: np.ndarray) -> np.ndarray:
        frame = preprocess_frame_u8(frame_rgb, self.size).astype(np.float32) / 255.0
        if not self._frames:
            for _ in range(self.k):
                self._frames.append(frame)
        else:
            self._frames.append(frame)
        return self.array()

    def array(self) -> np.ndarray:
        if not self._frames:
            raise RuntimeError("FrameStack is empty; reset(frame) first")
        return np.stack(self._frames, axis=0).astype(np.float32)

    def tensor(self) -> torch.Tensor:
        return torch.from_numpy(self.array()).unsqueeze(0)


class FastPolicyNet(nn.Module):
    """Compact CNN over a (B, K, H, W) grayscale stack."""

    def __init__(
        self,
        num_actions: int = 7,
        in_channels: int = 4,
        frame_size: int = TARGET_SIZE,
        feature_dim: int = 128,
    ):
        super().__init__()
        for name, value in (
            ("num_actions", num_actions),
            ("in_channels", in_channels),
            ("frame_size", frame_size),
            ("feature_dim", feature_dim),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive int, got {value!r}")
        self.config = {
            "num_actions": num_actions,
            "in_channels": in_channels,
            "frame_size": frame_size,
            "feature_dim": feature_dim,
        }
        self.features = nn.Sequential(
            nn.Conv2d(in_channels, 16, kernel_size=8, stride=4),
            nn.ReLU(),
            nn.Conv2d(16, 32, kernel_size=4, stride=2),
            nn.ReLU(),
            nn.Conv2d(32, 32, kernel_size=3, stride=1),
            nn.ReLU(),
            nn.Flatten(),
        )
        with torch.no_grad():
            conv_out = self.features(torch.zeros(1, in_channels, frame_size, frame_size)).shape[1]
        self.head = nn.Sequential(
            nn.Linear(conv_out, feature_dim),
            nn.ReLU(),
            nn.Linear(feature_dim, num_actions),
        )

    def forward(self, obs: torch.Tensor) -> torch.Tensor:
        if not isinstance(obs, torch.Tensor) or obs.dim() != 4:
            raise ValueError(f"obs must be a 4D (B,K,H,W) tensor, got {type(obs)}")
        expected = (
            self.config["in_channels"],
            self.config["frame_size"],
            self.config["frame_size"],
        )
        if tuple(obs.shape[1:]) != expected:
            raise ValueError(
                f"obs must be (B,{expected[0]},{expected[1]},{expected[2]}), got {tuple(obs.shape)}"
            )
        return self.head(self.features(obs.float()))


class FastPolicyAgent:
    """Tier 2 agent: pixels -> FrameStack -> CNN argmax -> ``KeyAction``."""

    def __init__(
        self,
        net: nn.Module,
        frame_stack: FrameStack,
        action_decoder: Callable[[int], KeyAction],
        *,
        device: str = "cpu",
    ):
        if not isinstance(net, nn.Module):
            raise ValueError(f"net must be an nn.Module, got {type(net)}")
        if not isinstance(frame_stack, FrameStack):
            raise ValueError(f"frame_stack must be a FrameStack, got {type(frame_stack)}")
        if not callable(action_decoder):
            raise ValueError("action_decoder must be callable")
        self.device = torch.device(device)
        if self.device.type == "cuda" and not torch.cuda.is_available():
            raise ValueError("device 'cuda' was requested but CUDA is not available")
        self.net = net.to(self.device).eval()
        self.frame_stack = frame_stack
        self.action_decoder = action_decoder
        self.last_inference_ms: float | None = None

    def act(self, obs: Observation) -> KeyAction:
        if not isinstance(obs, Observation):
            raise ValueError(f"obs must be an Observation, got {type(obs)}")
        if obs.frame is None:
            raise ValueError("FastPolicyAgent is pixel-only and needs Observation.frame")
        start = time.perf_counter()
        stacked = self.frame_stack.push(obs.frame)
        tensor = torch.from_numpy(stacked).unsqueeze(0).to(self.device)
        with torch.inference_mode():
            logits = self.net(tensor)
            index = int(logits.argmax(dim=1).item())
        self.last_inference_ms = (time.perf_counter() - start) * 1000.0
        return self.action_decoder(index)

    def reset(self) -> None:
        self.frame_stack.reset()
        self.last_inference_ms = None

    def save_checkpoint(
        self,
        path: str | Path,
        *,
        action_names: Sequence[str] = (),
        action_keys: Sequence[Sequence[str]] = (),
        metrics: dict | None = None,
    ) -> Path:
        """Write a ``weights_only=True``-safe checkpoint."""
        keys = [[str(key) for key in entry] for entry in action_keys]
        names = [str(name) for name in action_names]
        if names and keys and len(names) != len(keys):
            raise ValueError("action_names and action_keys must have the same length")
        if not hasattr(self.net, "config"):
            raise ValueError("net has no config dict; use FastPolicyNet for checkpointing")
        payload = {
            "format": CHECKPOINT_FORMAT,
            "version": CHECKPOINT_VERSION,
            "model_state": self.net.state_dict(),
            "model_config": {
                "num_actions": int(self.net.config["num_actions"]),
                "in_channels": int(self.net.config["in_channels"]),
                "frame_size": int(self.net.config["frame_size"]),
                "feature_dim": int(self.net.config["feature_dim"]),
            },
            "frame_stack": {"k": int(self.frame_stack.k), "size": int(self.frame_stack.size)},
            "action_names": names,
            "action_keys": keys,
            "metrics": {str(name): float(value) for name, value in (metrics or {}).items()},
        }
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        torch.save(payload, path)
        return path

    @classmethod
    def from_checkpoint(
        cls,
        path: str | Path,
        action_decoder: Callable[[int], KeyAction] | None = None,
        *,
        device: str = "cpu",
    ) -> FastPolicyAgent:
        payload = torch.load(Path(path), map_location="cpu", weights_only=True)
        if (
            not isinstance(payload, dict)
            or "model_state" not in payload
            or "model_config" not in payload
        ):
            raise ValueError(f"{path} is not a fast-policy checkpoint")
        net = FastPolicyNet(**payload["model_config"])
        net.load_state_dict(payload["model_state"])
        stack_config = payload.get("frame_stack") or {}
        frame_stack = FrameStack(
            k=int(stack_config.get("k", 4)), size=int(stack_config.get("size", TARGET_SIZE))
        )
        if action_decoder is None:
            action_keys = payload.get("action_keys") or []
            if not action_keys:
                raise ValueError("checkpoint has no action_keys; pass action_decoder")
            frozen_keys = tuple(tuple(str(key) for key in entry) for entry in action_keys)

            def decoder_from_checkpoint(index: int) -> KeyAction:
                if not 0 <= index < len(frozen_keys):
                    raise ValueError(
                        f"action index {index} outside the checkpoint's {len(frozen_keys)} actions"
                    )
                return KeyAction(keys=frozen_keys[index])

            action_decoder = decoder_from_checkpoint

        return cls(net, frame_stack, action_decoder, device=device)


__all__ = [
    "FrameStack",
    "FastPolicyNet",
    "FastPolicyAgent",
    "CHECKPOINT_FORMAT",
    "CHECKPOINT_VERSION",
]
