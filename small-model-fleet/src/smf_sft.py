"""SFT plumbing shared by the LFM3 training kernel and its CPU dry-run.

The dry-run imports this module so the thing that gets tested is the thing that
runs on the GPU. Anything duplicated between the two would be untested code in
the expensive job.
"""

from __future__ import annotations

import subprocess
import sys

# peft 0.21 refuses to work with an older torchao (see ensure_lora_environment).
TORCHAO_MINIMUM_VERSION = "0.16.0"


def build_collator(tokenizer, max_len):
    """Right-pad a batch and keep labels/attention mask aligned.

    Right padding is required for causal training: left padding would put pad
    tokens ahead of the supervised span. The attention mask matters too -- without
    it the model attends to pad positions and the loss is quietly wrong on every
    batch that needs padding.
    """
    import torch

    pad_id = tokenizer.pad_token_id
    if pad_id is None:
        pad_id = tokenizer.eos_token_id

    def collate(rows):
        wid = max(min(len(r["input_ids"]), max_len) for r in rows)
        input_ids, labels, attn = [], [], []
        for r in rows:
            ids, lab = r["input_ids"][:wid], r["labels"][:wid]
            pad = wid - len(ids)
            input_ids.append(list(ids) + [pad_id] * pad)
            labels.append(list(lab) + [-100] * pad)
            attn.append([1] * len(ids) + [0] * pad)
        return {
            "input_ids": torch.tensor(input_ids, dtype=torch.long),
            "labels": torch.tensor(labels, dtype=torch.long),
            "attention_mask": torch.tensor(attn, dtype=torch.long),
        }

    return collate


def batch_loss(model, batch, device="cuda"):
    """Forward loss for one batch."""
    return float(model(
        input_ids=batch["input_ids"].to(device),
        labels=batch["labels"].to(device),
        attention_mask=batch["attention_mask"].to(device),
    ).loss)


def val_loss(model, batches, device="cuda", n=24):
    """Mean loss over the first n batches. Restores train mode afterwards."""
    import torch

    model.eval()
    total, count = 0.0, 0
    with torch.no_grad():
        for b in batches[:n]:
            total += batch_loss(model, b, device)
            count += 1
    model.train()
    return total / max(count, 1)


def _version_key(v):
    """Comparable key for a plain or pre-release version, stdlib only.

    Returns ((major, minor, patch), is_final). A pre-release of the floor
    (``0.16.0rc1``) sorts below the floor itself, which is what peft assumes.
    """
    import re

    m = re.match(r"\s*(\d+(?:\.\d+)*)", v)
    if not m:
        raise ValueError(f"unparseable version: {v!r}")
    nums = [int(p) for p in m.group(1).split(".")]
    nums = (nums + [0, 0, 0])[:3]
    is_final = re.fullmatch(r"\d+(\.\d+)*", v.strip()) is not None
    return tuple(nums), is_final


def needs_torchao_removal(installed_version):
    """Whether an installed torchao is below the floor peft supports."""
    if not installed_version:
        return False
    return _version_key(installed_version) < _version_key(TORCHAO_MINIMUM_VERSION)


def ensure_lora_environment(remove=True):
    """Remove a torchao too old for peft; return what was found and done.

    Kaggle's image ships torchao 0.10.0. peft 0.21's LoRA dispatcher calls
    ``is_torchao_available()``, which raises ImportError on an unsupported
    version instead of returning False, so attaching *any* adapter fails before
    training starts. Nothing in this project quantises with torchao, so the old
    package is uninstalled. A supported version, or no torchao, is left alone.

    ``remove=False`` reports the decision without touching the environment,
    which is what the local tests use.
    """
    import importlib.util
    from importlib.metadata import PackageNotFoundError, version

    try:
        installed = version("torchao")
    except PackageNotFoundError:
        installed = None

    record = {"torchao_installed": installed, "action": "none"}
    if not needs_torchao_removal(installed):
        return record
    if not remove:
        record["action"] = "would_uninstall"
        return record

    print(f"removing torchao {installed} (< {TORCHAO_MINIMUM_VERSION}) so peft can attach LoRA")
    rc = subprocess.call([sys.executable, "-m", "pip", "uninstall", "-y", "torchao"])
    record.update(action="uninstalled", pip_rc=rc)
    if rc != 0:
        raise RuntimeError(f"could not remove incompatible torchao {installed} (pip rc={rc})")
    if importlib.util.find_spec("torchao") is not None:
        raise RuntimeError("torchao is still importable after uninstall; refusing to attach LoRA")

    # if peft was imported and asked before the uninstall, its lru_cache may hold
    # a stale answer; clearing it is harmless when it was never called.
    peft_utils = sys.modules.get("peft.import_utils")
    if peft_utils is not None and hasattr(peft_utils.is_torchao_available, "cache_clear"):
        peft_utils.is_torchao_available.cache_clear()
    return record


def attach_lora(model, r, alpha, dropout, target_modules):
    """Wrap a base model in LoRA once, explicitly.

    Doing this here rather than passing ``peft_config`` to successive trainers
    avoids re-wrapping an already-PEFT model, which is version-dependent.
    """
    ensure_lora_environment()
    from peft import LoraConfig, get_peft_model

    cfg = LoraConfig(
        r=r,
        lora_alpha=alpha,
        lora_dropout=dropout,
        target_modules=list(target_modules),
        task_type="CAUSAL_LM",
    )
    wrapped = get_peft_model(model, cfg)
    wrapped.enable_input_require_grads()  # gradient checkpointing over frozen embeddings
    return wrapped, cfg


def make_sft_config(**kw):
    """Build SFTConfig, tolerating the max_length / max_seq_length rename."""
    from trl import SFTConfig

    try:
        return SFTConfig(**kw)
    except TypeError as e:
        if "max_length" in str(e) and "max_length" in kw:
            kw["max_seq_length"] = kw.pop("max_length")
            return SFTConfig(**kw)
        raise


def make_sft_trainer(model, args, dataset, collator, tokenizer):
    """Build SFTTrainer, tolerating the tokenizer / processing_class rename."""
    from trl import SFTTrainer

    kw = dict(model=model, args=args, train_dataset=dataset,
              data_collator=collator, processing_class=tokenizer)
    try:
        return SFTTrainer(**kw)
    except TypeError as e:
        if "processing_class" not in str(e):
            raise
        kw["tokenizer"] = kw.pop("processing_class")
        return SFTTrainer(**kw)
