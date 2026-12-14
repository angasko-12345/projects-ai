"""Standalone Kaggle T4 behavioral-cloning runner.

Run from the ``universal-game-agent`` root on Kaggle (GPU T4/P100) or locally::

    python training/bc_kaggle_t4.py --data data/bc_demos --epochs 30 \
        --out /kaggle/working/bc_policy.pt

It needs only torch/numpy at runtime - no Playwright, no browser - and
auto-selects CUDA with mixed precision when a GPU is present. ``--smoke``
runs one tiny epoch so the script can be checked on CPU in seconds.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from environment.browser_tetris import ACTION_KEYS, ACTION_NAMES  # noqa: E402
from training.bc_policy import BCConfig, train_bc  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Kaggle T4 behavioral-cloning run.")
    parser.add_argument("--data", default="data/bc_demos", help="directory of .npz episodes")
    parser.add_argument("--out", default="checkpoints/bc/bc_policy_t4.pt")
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--learning-rate", type=float, default=1e-3)
    parser.add_argument("--device", default="auto", help="auto, cuda or cpu")
    parser.add_argument("--num-workers", type=int, default=2)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument(
        "--no-amp", dest="amp", action="store_false", help="disable CUDA mixed precision"
    )
    parser.add_argument("--smoke", action="store_true", help="one tiny epoch for CPU checks")
    parser.set_defaults(amp=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = BCConfig(
        data_dir=Path(args.data),
        out=Path(args.out),
        epochs=1 if args.smoke else args.epochs,
        batch_size=8 if args.smoke else args.batch_size,
        learning_rate=args.learning_rate,
        device=args.device,
        num_workers=0 if args.smoke else args.num_workers,
        amp=args.amp,
        seed=args.seed,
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
