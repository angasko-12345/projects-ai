"""Reproducer: src.evaluate's CLI silently replaces explicit zero with defaults.

`main()` derives its run settings with `args.stride or cfg.context_length` and
`args.batches or len(loader)` (src/evaluate.py:339,343). Zero is falsy, so an
explicit `--stride 0` / `--batches 0` never reaches the layers that validate
them - TokenDataset refuses stride < 1 and evaluate_stats refuses batches < 1 -
and the command quietly runs with the defaults instead of refusing the value.

The checkpoint is a tiny real one over the shipped sample data, so the test
exercises the same `main()` path an operator runs.
"""

import os
import sys
import tempfile
import unittest

import torch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src import evaluate  # noqa: E402
from src.config import config_for_data  # noqa: E402
from src.model import from_config  # noqa: E402
from src.train import build_param_groups, save_checkpoint  # noqa: E402

SHIPPED_TRAIN_BIN = os.path.join(ROOT, "data", "processed", "train.bin")
SHIPPED_TOKENIZER = os.path.join(ROOT, "data", "tokenizer.json")


class TestEvaluateCliExplicitZero(unittest.TestCase):
    """An explicit zero must be refused, not silently swapped for a default."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        cfg = config_for_data(
            SHIPPED_TRAIN_BIN,
            tokenizer_path=SHIPPED_TOKENIZER,
            context_length=32,
            n_layers=1,
            n_heads=2,
            d_model=16,
            d_ff=32,
        )
        torch.manual_seed(0)
        model = from_config(cfg)
        optimizer = torch.optim.AdamW(build_param_groups(model, cfg.weight_decay), lr=1e-3)
        self.checkpoint = os.path.join(self.tmp.name, "ckpt.pt")
        save_checkpoint(self.checkpoint, model, optimizer, step=1, cfg=cfg, lr=1e-3)

    def test_stride_zero_is_not_silently_replaced_by_context_length(self):
        with self.assertRaises((ValueError, SystemExit)):
            evaluate.main(["--checkpoint", self.checkpoint, "--stride", "0"])

    def test_batches_zero_is_not_silently_replaced_by_all_batches(self):
        with self.assertRaises((ValueError, SystemExit)):
            evaluate.main(["--checkpoint", self.checkpoint, "--batches", "0"])


if __name__ == "__main__":
    unittest.main()
