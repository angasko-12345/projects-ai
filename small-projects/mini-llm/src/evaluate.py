"""Validation bits-per-byte and a fixed sample sheet for a mini-llm checkpoint.

Per-token validation loss depends on the tokenizer: a bigger vocabulary packs
more bytes into a token, so its loss per token is higher even when the model is
just as good. Bits per byte (bpb) divides out the tokenizer:

    bpb = total target NLL (nats) / (ln 2 * total UTF-8 bytes of those targets)

The NLL is the same per-target-token weighted sum `train.evaluate()` reports as
val_loss (so val_loss * tokens == the numerator). The byte count comes from the
exact target ids that were scored, looked up in a per-id byte-length table built
from the byte-level vocabulary. Special tokens (<pad> <unk> <bos> <eos>) decode
to no text, so they count 0 bytes; their NLL is still counted, which charges the
model for predicting story boundaries. (nanochat instead drops 0-byte targets
from the NLL as well, so numbers are close to but not identical with its bpb.)

Run as a module:

    python -m src.evaluate --checkpoint checkpoints/final.pt
    python -m src.evaluate --checkpoint checkpoints/final.pt --samples --json-out eval.json
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import sys

import torch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

LN2 = math.log(2.0)

# Fixed prompts and sampling settings for the sample sheet. Changing any of them
# makes sheets from different runs incomparable, so they are constants, not flags.
SAMPLE_PROMPTS = (
    "Once upon a time",
    "One day, a little girl named Lily",
    "The dog was very",
    "Tom and his mom went to the",
    "The sun was shining and",
)
SAMPLE_TOKENS = 60
SAMPLE_SEED = 1234
SAMPLE_TEMPERATURE = 0.8
SAMPLE_TOP_K = 40


def _harden_stdout() -> None:
    """Point stdout at UTF-8 with replacement, whatever the console code page.

    Sampled generations routinely contain U+FFFD (undecodable byte sequences
    decoded with replacement); on a cp1252 Windows console a plain print of
    that raises UnicodeEncodeError and kills the run after the scoring work
    is done. Reconfiguring to UTF-8/errors=replace makes the worst case a '?'
    in the terminal, never a crash. Streams without reconfigure (e.g.
    io.StringIO under test capture) are left alone.
    """
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError, ValueError):
        pass


def _print_samples(rows: list[dict]) -> None:
    """Print a sample sheet; generated text is not safe for legacy consoles."""
    _harden_stdout()
    for row in rows:
        print(
            f"\n## {row['prompt']}\n"
            f"[greedy]  {row['greedy']}  (rep={row['greedy_repetition']:.2f})\n"
            f"[sampled] {row['sampled']}  (rep={row['sampled_repetition']:.2f}, "
            f"eos={row['sampled_ended_with_eos']})"
        )


def _byte_decoder() -> dict[str, int]:
    """GPT-2 byte-level map, unicode symbol -> byte value (the inverse of bytes_to_unicode).

    The `tokenizers` ByteLevel pre-tokenizer uses this exact table; a test checks
    that its alphabet() is the same 256 symbols.
    """
    bs = (
        list(range(ord("!"), ord("~") + 1))
        + list(range(ord("¡"), ord("¬") + 1))
        + list(range(ord("®"), ord("ÿ") + 1))
    )
    cs = bs[:]
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return {chr(c): b for b, c in zip(bs, cs, strict=True)}


def token_byte_lengths(tok, vocab_size: int | None = None) -> torch.Tensor:
    """UTF-8 byte length of every token id, as an int64 tensor of length vocab_size.

    Added/special tokens decode to nothing (decode() skips them) and count 0.
    Ids beyond the tokenizer's vocabulary (a model built wider than its
    tokenizer) also count 0; a target can only land there if the data was
    encoded with a different tokenizer, which train/generate already refuse.
    """
    decoder = _byte_decoder()
    vocab = tok.get_vocab(with_added_tokens=False)
    special_ids = set()
    for added in (
        tok.get_added_tokens_decoder().values() if hasattr(tok, "get_added_tokens_decoder") else ()
    ):
        special_ids.add(tok.token_to_id(added.content))
    size = vocab_size if vocab_size is not None else tok.get_vocab_size(with_added_tokens=True)
    lengths = torch.zeros(size, dtype=torch.long)
    for token, idx in vocab.items():
        if idx >= size or idx in special_ids:
            continue
        try:
            lengths[idx] = len(bytes(decoder[ch] for ch in token))
        except KeyError as exc:
            raise ValueError(
                f"token {token!r} (id {idx}) is not byte-level BPE; bits per byte "
                "needs a ByteLevel tokenizer like the one prepare_data.py trains"
            ) from exc
    return lengths


def bits_per_byte(total_nll_nats: float, total_bytes: int) -> float:
    """Convert a summed NLL in nats over targets holding total_bytes bytes into bpb."""
    if total_bytes <= 0:
        return float("nan")
    return total_nll_nats / (LN2 * total_bytes)


def _null_context():
    return contextlib.nullcontext()


@torch.no_grad()
def evaluate_stats(
    model,
    loader,
    batches: int,
    device: torch.device,
    chunk_size: int = 0,
    byte_lengths: torch.Tensor | None = None,
    autocast=None,
) -> dict:
    """Token-weighted val loss over the first `batches` batches, plus bytes/bpb.

    The loss arithmetic is exactly what train.evaluate() has always done (it now
    delegates here), so val_loss is unchanged. With byte_lengths the same pass
    also counts the UTF-8 bytes of the scored targets and reports bpb; no second
    forward pass is needed because the NLL sum is already being accumulated.
    `autocast` is an optional zero-argument callable returning the context the
    forward runs under (mixed precision); None means plain fp32.
    """
    # Imported here: train imports this module, so a top-level import would cycle.
    from src.train import _chunked_loss

    # batches <= 0 would average nothing and report a fake 0.0 loss.
    if not isinstance(batches, int) or batches < 1:
        raise ValueError(f"batches must be a positive int (>= 1), got {batches!r}")
    model.eval()
    n_batches = len(loader)
    if n_batches == 0:
        raise ValueError("cannot evaluate on an empty loader")
    ctx = autocast or _null_context
    table = byte_lengths.to(device) if byte_lengths is not None else None
    # Never cycle: re-reading a short val set would weight its batches more than
    # their share and report a loss that is not the corpus loss. Weight by target
    # tokens so a ragged final batch counts for the tokens it actually has.
    limit = min(batches, n_batches)
    total_loss, total_tokens, total_bytes = 0.0, 0, 0
    for i, (x, y) in enumerate(loader):
        if i >= limit:
            break
        x, y = x.to(device), y.to(device)
        with ctx():
            if chunk_size > 0:
                loss = _chunked_loss(model, x, y, chunk_size)
            else:
                _, loss = model(x, y)
        n_tokens = y.numel()
        total_loss += loss.item() * n_tokens
        total_tokens += n_tokens
        if table is not None:
            total_bytes += int(table[y].sum().item())
    model.train()
    loss = total_loss / max(1, total_tokens)
    stats = {"loss": loss, "tokens": total_tokens, "nll_nats": total_loss}
    if table is not None:
        stats["bytes"] = total_bytes
        stats["bpb"] = bits_per_byte(total_loss, total_bytes)
    return stats


def repetition_rate(text: str, n: int = 3) -> float:
    """Fraction of n-grams in `text` that appear more than once.

    0.0 means every n-gram is unique; higher values indicate more repetition.
    Computed on whitespace-tokenized words, case-insensitive.
    """
    words = text.lower().split()
    if len(words) < n:
        return 0.0
    ngrams = [tuple(words[i : i + n]) for i in range(len(words) - n + 1)]
    if not ngrams:
        return 0.0
    seen = set()
    repeated = 0
    for ng in ngrams:
        if ng in seen:
            repeated += 1
        else:
            seen.add(ng)
    return repeated / len(ngrams)


def sample_sheet(model, tok, device: torch.device, autocast=None) -> list[dict]:
    """Greedy and seeded T=0.8/top-k 40 continuations of the fixed prompts.

    Seeded per prompt, so the sheet is the same for the same checkpoint no
    matter how many prompts ran before it or what the training RNG did.
    Each row now also reports repetition rate (3-gram) and whether the
    sampled continuation ended with <eos>, so generation quality can be
    tracked across runs without training.
    """
    from src.generate import generate_tokens
    from src.tokenizer import decode, encode

    ctx = autocast or _null_context
    eos = tok.token_to_id("<eos>")
    sheet = []
    for i, prompt in enumerate(SAMPLE_PROMPTS):
        ids = encode(tok, prompt, add_bos=True)
        idx = torch.tensor([ids], dtype=torch.long, device=device)
        row = {"prompt": prompt}
        with ctx():
            greedy = generate_tokens(model, idx, SAMPLE_TOKENS, temperature=0.0, eos_id=eos)
            # fork_rng restores the caller's CPU (and CUDA) RNG afterwards, so the
            # sheet neither depends on nor disturbs any other random stream.
            cuda_devices = [device] if device.type == "cuda" else []
            with torch.random.fork_rng(devices=cuda_devices):
                torch.manual_seed(SAMPLE_SEED + i)
                sampled = generate_tokens(
                    model,
                    idx,
                    SAMPLE_TOKENS,
                    temperature=SAMPLE_TEMPERATURE,
                    top_k=SAMPLE_TOP_K,
                    eos_id=eos,
                )
        greedy_text = decode(tok, greedy[0, len(ids) :].tolist())
        sampled_text = decode(tok, sampled[0, len(ids) :].tolist())
        row["greedy"] = greedy_text
        row["sampled"] = sampled_text
        row["greedy_repetition"] = repetition_rate(greedy_text)
        row["sampled_repetition"] = repetition_rate(sampled_text)
        row["sampled_ended_with_eos"] = sampled_text.rstrip().endswith("<eos>") or bool(
            (sampled[0, -1] == eos).item()
        )
        sheet.append(row)
    model.train()
    return sheet


def main(argv: list[str] | None = None) -> dict:
    _harden_stdout()
    from src.config import Config
    from src.dataset import build_dataloader
    from src.generate import check_tokenizer_provenance
    from src.tokenizer import load_tokenizer
    from src.train import (
        amp_autocast_factory,
        check_tokenizer_vocab,
        load_model,
        read_checkpoint,
        resolve_amp,
        resolve_device,
    )

    parser = argparse.ArgumentParser(description="Validation bits-per-byte + sample sheet")
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument(
        "--val-bin", default=None, help="defaults to the val .bin the checkpoint recorded"
    )
    parser.add_argument(
        "--tokenizer",
        default=None,
        help="defaults to the tokenizer the checkpoint recorded; verified against its digest",
    )
    parser.add_argument("--batch-size", type=int, default=None)
    parser.add_argument(
        "--batches", type=int, default=None, help="val batches to score (default: all of them)"
    )
    parser.add_argument(
        "--stride",
        type=int,
        default=None,
        help="val window stride (default: context_length, i.e. "
        "non-overlapping windows, so every val token is scored once)",
    )
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    parser.add_argument(
        "--amp",
        choices=("off", "fp16", "bf16"),
        default="off",
        help="autocast the forward pass (fp16 needs CUDA); off is fp32",
    )
    parser.add_argument(
        "--samples", action="store_true", help="also print the fixed seeded sample sheet"
    )
    parser.add_argument(
        "--held-out",
        default=None,
        help="score perplexity on this held-out text file (encoded with the "
        "checkpoint's tokenizer), reported alongside val metrics",
    )
    parser.add_argument("--json-out", default=None, help="write the results as JSON")
    args = parser.parse_args(argv)

    ckpt = read_checkpoint(args.checkpoint)
    model, cfg = load_model(ckpt)
    assert isinstance(cfg, Config)
    tokenizer_path = args.tokenizer or cfg.tokenizer_path
    check_tokenizer_provenance(ckpt, tokenizer_path)
    tok = load_tokenizer(tokenizer_path)
    check_tokenizer_vocab(cfg, tok)
    device = resolve_device(args.device)
    autocast = amp_autocast_factory(device, resolve_amp(args.amp, device))
    model.to(device)

    val_bin = args.val_bin or cfg.val_bin
    # An explicit 0 (or negative) is a user error, not "unset": it must reach
    # TokenDataset/evaluate_stats, which refuse it, instead of being replaced
    # by the default because 0 is falsy.
    stride = cfg.context_length if args.stride is None else args.stride
    loader = build_dataloader(
        val_bin, cfg.context_length, args.batch_size or cfg.batch_size, shuffle=False, stride=stride
    )
    batches = len(loader) if args.batches is None else args.batches
    stats = evaluate_stats(
        model,
        loader,
        batches,
        device,
        byte_lengths=token_byte_lengths(tok, cfg.vocab_size),
        autocast=autocast,
    )
    result = {
        "checkpoint": os.path.abspath(args.checkpoint),
        "step": int(ckpt["step"]),
        "val_bin": os.path.abspath(val_bin),
        "stride": stride,
        "batches": min(batches, len(loader)),
        "amp": args.amp,
        "val_loss": stats["loss"],
        "val_bpb": stats["bpb"],
        "val_tokens": stats["tokens"],
        "val_bytes": stats["bytes"],
    }

    # Held-out text: score perplexity on an external file encoded with the
    # checkpoint's tokenizer, using the same framing as prepare_data.py
    # (<bos> passage <eos> per "\n\n"-separated passage).
    if args.held_out:
        from src.tokenizer import encode

        eos_id = tok.token_to_id("<eos>")
        with open(args.held_out, encoding="utf-8") as f:
            text = f.read()
        all_ids: list[int] = []
        for passage in text.split("\n\n"):
            passage = passage.strip()
            if not passage:
                continue
            ids = encode(tok, passage, add_bos=True)
            ids.append(eos_id)
            all_ids.extend(ids)
        if not all_ids:
            raise SystemExit(f"--held-out {args.held_out} contains no encodable text")
        import numpy as np

        ids_arr = np.array(all_ids, dtype=np.int64).astype(np.uint16)
        # Write to a temp .bin so we can reuse the dataloader/eval path.
        import tempfile

        fd, tmp_path = tempfile.mkstemp(suffix=".bin")
        os.close(fd)
        try:
            ids_arr.tofile(tmp_path)
            ho_loader = build_dataloader(
                tmp_path,
                cfg.context_length,
                args.batch_size or cfg.batch_size,
                shuffle=False,
                stride=cfg.context_length,
            )
            ho_stats = evaluate_stats(
                model,
                ho_loader,
                len(ho_loader),
                device,
                byte_lengths=token_byte_lengths(tok, cfg.vocab_size),
                autocast=autocast,
            )
            held_out = {
                "held_out": os.path.abspath(args.held_out),
                "held_out_loss": ho_stats["loss"],
                "held_out_perplexity": math.exp(ho_stats["loss"]),
                "held_out_tokens": ho_stats["tokens"],
            }
            result.update(held_out)
            print(
                f"held_out_loss {ho_stats['loss']:.4f} "
                f"held_out_perplexity {ho_stats['loss']:.4f} -> {math.exp(ho_stats['loss']):.2f} "
                f"({ho_stats['tokens']} tokens)"
            )
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    print(
        f"val_loss {stats['loss']:.4f} val_bpb {stats['bpb']:.4f} "
        f"({stats['tokens']} target tokens, {stats['bytes']} bytes, stride {stride})"
    )
    if args.samples:
        result["samples"] = sample_sheet(model, tok, device, autocast)
        _print_samples(result["samples"])
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
        print(f"wrote {args.json_out}")
    return result


if __name__ == "__main__":
    main()
