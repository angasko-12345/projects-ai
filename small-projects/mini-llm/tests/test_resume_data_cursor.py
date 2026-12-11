"""Reproducer: a resumed run restarts the epoch instead of continuing the stream.

train() restores weights, optimizer, step and RNG state from the checkpoint, but
then rebuilds the training iterator from scratch (src/train.py:943). RandomSampler
draws a fresh permutation from the restored RNG state, so a resumed run re-reads
windows the interrupted run already consumed and never reads the ones it would
have read next: resume is not a continuation of the data sequence.

The test records the sample indices every training batch pulls and requires the
resumed half of a run to equal the corresponding half of an uninterrupted run.
"""

import contextlib
import dataclasses
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import prepare_data  # noqa: E402
from src.config import config_for_data  # noqa: E402
from src.dataset import TokenDataset  # noqa: E402
from src.train import train  # noqa: E402

CORPUS = (
    "The tiny language model reads a sequence of tokens and guesses the next one.\n\n"
    "Causal self attention lets every position look only at earlier positions.\n\n"
    "A transformer block has skip connections that add the input back.\n\n"
) * 12


def build_data(tmp: str) -> str:
    """Run prepare_data.main() over a temporary corpus; return the train .bin path."""
    corpus = os.path.join(tmp, "corpus.txt")
    with open(corpus, "w", encoding="utf-8") as f:
        f.write(CORPUS)
    argv = sys.argv
    sys.argv = [
        "prepare_data.py",
        "--input",
        corpus,
        "--tokenizer-out",
        os.path.join(tmp, "tokenizer.json"),
        "--train-out",
        os.path.join(tmp, "train.bin"),
        "--val-out",
        os.path.join(tmp, "val.bin"),
        "--vocab-size",
        "512",
        "--min-frequency",
        "1",
        "--val-frac",
        "0.2",
        "--context-length",
        "16",
    ]
    try:
        prepare_data.main()
    finally:
        sys.argv = argv
    return os.path.join(tmp, "train.bin")


class TestResumeContinuesDataStream(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        train_bin = build_data(self.tmp.name)
        self.cfg = config_for_data(
            train_bin,
            context_length=16,
            n_layers=1,
            n_heads=2,
            d_model=16,
            d_ff=32,
            batch_size=2,
            max_steps=4,
            warmup_steps=1,
            eval_interval=2,
            eval_batches=1,
        )

    def run_train(
        self,
        checkpoint_dir: str,
        resume_from: str | None = None,
        max_steps: int = 4,
        batch_size: int | None = None,
    ) -> list[list[int]]:
        """Train and return the sample indices pulled for each training batch."""
        cfg = dataclasses.replace(self.cfg, max_steps=max_steps, checkpoint_dir=checkpoint_dir)
        if batch_size is not None:
            cfg = dataclasses.replace(cfg, batch_size=batch_size)
        pulled: list[tuple[str, list[int]]] = []
        original = TokenDataset.fetch_windows

        def spy(dataset, idxs):
            kind = "train" if os.path.basename(dataset.tokens.filename) == "train.bin" else "val"
            pulled.append((kind, [int(i) for i in idxs]))
            return original(dataset, idxs)

        with (
            mock.patch.object(TokenDataset, "fetch_windows", spy),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            train(cfg, resume_from=resume_from, stride=1, device_spec="cpu")
        return [idxs for kind, idxs in pulled if kind == "train"]

    def test_resumed_run_reads_the_same_next_windows(self):
        uninterrupted = self.run_train(os.path.join(self.tmp.name, "ckpt-full"))
        self.assertEqual(len(uninterrupted), 4)

        half_dir = os.path.join(self.tmp.name, "ckpt-half")
        first_half = self.run_train(half_dir, max_steps=2)
        self.assertEqual(
            first_half, uninterrupted[:2], "setup: the first half must match the uninterrupted run"
        )

        resumed = self.run_train(half_dir, resume_from=os.path.join(half_dir, "step_2.pt"))
        self.assertEqual(
            resumed,
            uninterrupted[2:],
            "a resumed run must continue the data stream, not restart the epoch",
        )

    def test_resume_across_an_epoch_boundary_reads_the_same_next_windows(self):
        # A batch this large leaves only three batches per epoch, so steps 3-4
        # cross into the next epoch: the resumed run must replay the epoch
        # permutations, not just an offset inside one epoch.
        batch_size = 128
        uninterrupted = self.run_train(
            os.path.join(self.tmp.name, "ckpt-full"), batch_size=batch_size
        )
        self.assertEqual(len(uninterrupted), 4)

        half_dir = os.path.join(self.tmp.name, "ckpt-half")
        first_half = self.run_train(half_dir, max_steps=2, batch_size=batch_size)
        self.assertEqual(
            first_half, uninterrupted[:2], "setup: the first half must match the uninterrupted run"
        )

        resumed = self.run_train(
            half_dir,
            resume_from=os.path.join(half_dir, "step_2.pt"),
            batch_size=batch_size,
        )
        self.assertEqual(
            resumed,
            uninterrupted[2:],
            "a resumed run must continue the data stream across an epoch boundary",
        )


if __name__ == "__main__":
    unittest.main()
