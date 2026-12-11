"""Experiment driver: LFM3-1.7B SFT (pilot stage + full run + post-training eval).

One session does everything so quota is not spent on repeated base-model loads:
  stage A  prepare and validate the training data
  stage B  pre-training validation loss + tool-call exact match reference
  stage C  pilot run (bounded steps) -> throughput, VRAM, loss behaviour, snapshot
  stage D  full run with the schedule chosen from the pilot
  stage E  verify the saved adapter reloads, then evaluate it on the frozen suite
"""

import glob
import hashlib
import json
import math
import os
import sys
import time
import traceback
from collections import Counter

# Kaggle hands this process both T4s. HuggingFace Trainer wraps the model in
# nn.DataParallel as soon as more than one GPU is visible, and TRL refuses to
# build an SFTTrainer around that wrapper ("SFTTrainer does not support
# nn.DataParallel"). v1 died there, in the pilot, before a single step ran.
# LFM3-1.7B with LoRA r16 needs ~4 GB, so one 15.64 GB card is plenty; pinning
# visibility before anything imports torch is the whole fix. Do not move this
# below the smf_* imports.
os.environ["CUDA_VISIBLE_DEVICES"] = "0"


def bench_src():
    """Locate the mounted bench dataset regardless of Kaggle's input layout.

    Older images mount a dataset source at /kaggle/input/<slug>; newer ones nest it
    under /kaggle/input/datasets/<owner>/<slug>. Hard-coding either is a time bomb,
    so the directory that actually contains smf_bench.py wins.
    """
    base = "/kaggle/input"
    for root, dirs, files in os.walk(base):
        if "smf_bench.py" in files:
            return root
        if root[len(base):].count(os.sep) >= 4:
            dirs[:] = []
    return None


BENCH_SRC = bench_src()
if BENCH_SRC is None:
    raise SystemExit("smf-bench was not found anywhere under /kaggle/input")
os.environ["SMF_BENCH_ROOT"] = os.path.dirname(BENCH_SRC)  # smf_runner reads this at import time
sys.path.insert(0, BENCH_SRC)
print("bench harness:", BENCH_SRC)

# --- pinned to the versions in Liquid's official LFM3 cookbook -----------------
INSTALL = (
    'pip install -qqq "trl==1.16.0" "transformers==5.20.2" "peft==0.21.2" '
    '"accelerate==1.15.0" "datasets==5.1.0" "huggingface-hub==2.3.0" '
    '"tokenizers==0.23.3" "safetensors==0.8.0" --progress-bar off'
)
rc = os.system(INSTALL)
print("pip rc:", rc)

import smf_kaggle as K
import smf_data as D
import smf_sft as S

# Inlined SFT v3 transformation module (smf_data_v3).
"""Canonical record builder for the proposed SFT v3 data transformation.

SFT v2 re-rendered every closing Hermes text answer after a tool observation as a
``finish`` call.  That is a useful convention for unambiguous completion, but the
Hermes corpus contains many ordinary final answers after observations, and the v2
rule turned them into false ``finish`` targets.

SFT v3 keeps the same LFM3 XML serialization for explicit tool calls, parses the
Hermes JSON-in-``<tool_call>`` form that v2 missed, and preserves ordinary final
answers as ordinary assistant messages.  Tool observations are never used as
completion targets.

This module is used only by SFT v3; SFT v2 functions in ``smf_data`` remain
unchanged.
"""
import random



def _json_flexible(s: str):
    """Parse JSON written with literal backslash-n sequences, as some Hermes rows are."""
    s = (s or "").strip()
    for candidate in (s, s.replace("\\n", "\n"), s.replace("\\r", "\r"), s.replace("\\t", "\t")):
        try:
            return json.loads(candidate)
        except Exception:
            continue
    raise ValueError("not JSON")


def parse_calls_v3(text: str) -> list[dict]:
    """Parse LFM3 XML and Hermes JSON tool-call forms into [{name, arguments}]."""
    calls = D.parse_calls_any(text)
    if calls:
        return calls
    for block in D._TAG_CALL.findall(text or ""):
        try:
            obj = _json_flexible(block)
        except Exception:
            continue
        if isinstance(obj, dict) and obj.get("name"):
            calls.append({"name": obj["name"], "arguments": obj.get("arguments") or {}})
    return calls


def validate_conversation_v3(msgs: list[dict]) -> list[str]:
    """Same shape checks as v2, but a final plain assistant answer is valid.

    An explicit tool call is still valid.  A tool observation as the last message
    is still rejected: the model must not generate an observation as its answer.
    """
    if not msgs:
        return ["empty"]
    if msgs[0]["role"] != "user":
        return ["first_not_user"]
    last = msgs[-1]
    if last["role"] != "assistant":
        return ["ends_with_tool" if last["role"] == "tool" else "last_not_assistant"]
    if not (last.get("content") or "").strip():
        return ["empty_target"]
    saw_assistant = False
    for m in msgs:
        role = m.get("role")
        if role == "user":
            saw_assistant = False
        elif role == "assistant":
            saw_assistant = True
        elif role == "tool" and not saw_assistant:
            return ["orphan_tool"]
    if any(m.get("role") == "user" and not (m.get("content") or "").strip() for m in msgs):
        return ["empty_user"]
    return []


def normalise_hermes_v3(path: str, limit: int | None = None, rng: random.Random | None = None):
    """Build Hermes v3 records.

    Differences from ``normalise_hermes``:
      * parse the JSON-in-``<tool_call>`` form with ``parse_calls_v3``;
      * preserve a closing plain-text answer after observations instead of
        rewriting it as ``finish``;
      * accept a final plain assistant answer.
    """
    raw = json.load(open(path, encoding="utf-8"))
    rng = rng or random.Random(0)
    if limit and len(raw) > limit:
        raw = rng.sample(raw, limit)
    out, stats = [], Counter()
    stats["source_rows"] = len(raw)
    for row in raw:
        tools = json.loads(row["tools"]) if isinstance(row.get("tools"), str) else row.get("tools")
        tools = D.canonicalise_tools(tools or [])
        if not tools:
            stats["dropped_no_tools"] += 1
            continue
        conv = [c for c in row.get("conversations") or [] if c.get("from") != "system"]
        msgs, n_calls, n_obs = [], 0, 0
        for c in conv:
            frm, val = c.get("from"), (c.get("value") or "").strip()
            if frm == "human":
                msgs.append({"role": "user", "content": val})
            elif frm == "gpt":
                calls = parse_calls_v3(val)
                if calls:
                    n_calls += len(calls)
                    msgs.append({"role": "assistant", "content": D.render_tool_calls(calls)})
                else:
                    # Preserve an ordinary final answer; do not convert it to finish.
                    msgs.append({"role": "assistant", "content": val})
            elif frm == "tool":
                n_obs += 1
                msgs.append({"role": "tool", "content": val})
        if not msgs or msgs[0]["role"] != "user":
            stats["dropped_shape"] += 1
            continue
        if not any(m["role"] == "assistant" for m in msgs):
            stats["dropped_no_assistant"] += 1
            continue
        if n_calls == 0 and len(msgs) > 2:
            stats["dropped_no_calls_midconv"] += 1
            continue
        by_name = D.tools_by_name(tools)
        bad = False
        for m in msgs:
            if m["role"] == "assistant":
                for call in parse_calls_v3(m["content"]):
                    if call["name"] in ("finish", "ask_user"):
                        continue
                    if D.validate_call(by_name, call):
                        bad = True
        if bad:
            stats["dropped_invalid_args"] += 1
            continue
        reasons = validate_conversation_v3(msgs)
        if reasons:
            stats["dropped_" + reasons[0]] += 1
            continue
        tools = tools + [D.FINISH_TOOL, D.ASK_USER_TOOL]
        out.append({
            "source": "hermes_func_calling",
            "tools": tools,
            "messages": [{"role": "system", "content": D.TRAIN_SYSTEM_PROMPT}] + msgs,
            "meta": {"n_calls": n_calls, "n_observations": n_obs},
        })
        stats["kept"] += 1
    return out, stats


def build_dataset_v3(sources: dict[str, str], xlam_limit: int = 2600, hermes_limit: int | None = None, seed: int = 7):
    """Assemble the SFT v3 canonical corpus with the same split policy as v2."""
    rng = random.Random(seed)
    records, stats = [], {}
    if "xlam" in sources:
        recs, st = D.normalise_xlam(sources["xlam"], limit=xlam_limit, rng=rng)
        records += recs
        stats["xlam"] = dict(st)
    if "hermes" in sources:
        recs, st = normalise_hermes_v3(sources["hermes"], limit=hermes_limit, rng=rng)
        records += recs
        stats["hermes"] = dict(st)
    stats["records_before_dedupe"] = len(records)
    seen, deduped = set(), []
    for r in records:
        k = D._dedupe_key(r)
        if k not in seen:
            seen.add(k)
            deduped.append(r)
    stats["duplicates_removed"] = len(records) - len(deduped)
    by_src = {}
    for r in deduped:
        by_src.setdefault(r["source"], []).append(r)
    train, val = [], []
    for _src, rows in sorted(by_src.items()):
        rng.shuffle(rows)
        n_val = max(1, int(0.06 * len(rows)))
        val += rows[:n_val]
        train += rows[n_val:]
    rng.shuffle(train)
    rng.shuffle(val)
    stats["seed"] = seed
    return train, val, stats


def to_prompt_completion_v3(rec: dict, tokenizer, max_prompt_tokens: int = 2560, max_completion_tokens: int = 512):
    """Render v3 records. Plain final answers remain plain assistant targets."""
    msgs = rec["messages"]
    if not msgs or msgs[-1].get("role") != "assistant":
        return None, "target_not_assistant"
    if not (msgs[-1].get("content") or "").strip():
        return None, "empty_target"
    prompt_msgs = msgs[:-1]
    completion_text = msgs[-1]["content"]
    try:
        prompt_text = tokenizer.apply_chat_template(
            prompt_msgs, tools=rec["tools"], tokenize=False, add_generation_prompt=True, enable_thinking=False
        )
    except TypeError:
        prompt_text = tokenizer.apply_chat_template(
            prompt_msgs, tools=rec["tools"], tokenize=False, add_generation_prompt=True
        )
    prompt_ids = tokenizer(prompt_text, add_special_tokens=False)["input_ids"]
    completion_ids = tokenizer(completion_text, add_special_tokens=False)["input_ids"]
    completion_ids = completion_ids + [tokenizer.eos_token_id]
    if len(prompt_ids) > max_prompt_tokens:
        return None, "prompt_too_long"
    if len(completion_ids) > max_completion_tokens:
        return None, "completion_too_long"
    input_ids = prompt_ids + completion_ids
    labels = [-100] * len(prompt_ids) + list(completion_ids)
    return {"input_ids": input_ids, "labels": labels, "source": rec["source"]}, "ok"


def prepare_tokenised_v3(records, tokenizer, **kw):
    out, stats = [], Counter()
    for r in records:
        ex, why = to_prompt_completion_v3(r, tokenizer, **kw)
        stats[why] += 1
        if ex:
            out.append(ex)
    return out, stats


def manifest_v3(train, val, stats, sources_meta, seed=7, token_stats=None, extra=None):
    """V3 manifest: records the corrected transformation and the final-target shape."""
    import smf_data as _D
    doc = _D.manifest(train, val, stats, sources_meta, seed=seed, token_stats=token_stats)
    doc["transformations"] = [
        "flat and OpenAI-wrapped tools canonicalised to {type: function, function: {...}}",
        "xLAM flat parameter maps converted to JSON Schema with required = no default",
        "assistant tool calls re-rendered into LFM3 native XML <tool_call><function=...> form",
        "Hermes JSON-in-<tool_call> tool calls parsed into LFM3 XML",
        "ordinary Hermes final answers after tool observations preserved as assistant text",
        "tool observations remain role=tool and are never used as completion targets",
        "finish and ask_user appended to every tool list",
        "genuine explicit finish/ask_user actions may be targets when the source represents them",
        "records with schema-invalid tool arguments dropped",
        "final-target integrity uses validate_conversation_v3: tool-observation targets rejected",
        "conversation-level de-duplication on (user text, tool-name set)",
        "prompt tokens masked with -100; loss on completion only",
    ]
    doc["transformation_version"] = "v3"
    doc["final_target_rules"] = {
        "preserve_plain_assistant_final": True,
        "reject_tool_observation_final": True,
        "parse_hermes_json_tool_calls": True,
        "render_tool_calls_as_lfm3_xml": True,
        "synthetic_data": "not used in this milestone",
    }
    if extra:
        doc.update(extra)
    return doc

DV3 = sys.modules[__name__]

CONFIG = {
    "experiment_id": "agent-worker/lfm3-1p7b-sft-v3",
    "kernel_id": "wataeshi/smf-lfm3-1-7b-sft-v3",
    "kernel_version": 4,
    # v2 completed with the old transformation: Hermes closing text after
    # observations became finish calls, and JSON-in-<tool_call> was missed.
    # v3 uses smf_data_v3.build_dataset_v3 and validates final-target shape
    # with validate_conversation_v3. No training hyperparameter is changed.
    "model_id": "LiquidAI/LFM3-1.7B",
    "revision": "1da06bec6a819da10b54c67e5c90972b46d81871",
    "trust_remote_code": True,
    "suite": "specialist",
    "enable_thinking": False,
    "eval_max_new_tokens": 512,
    "xlam_limit": 2600,
    "seed": 7,
    "pilot_steps": 60,
    "target_epochs": 2,
    "max_steps_cap": 700,
    "per_device_batch": 2,
    "grad_accum": 8,
    "lr": 2e-4,
    "lora_r": 16,
    "lora_alpha": 32,
    "lora_dropout": 0.05,
    "max_prompt_tokens": 2048,
    "max_completion_tokens": 512,
    "time_budget_min": 300,
    "datasets": {
        "xlam": {"repo": "lockon/xlam-function-calling-60k",
                 "revision": "26d14ebfe18b1f7b524bd39b404b50af5dc97866",
                 "bytes": 96116570,
                 "sha256": "4ef5c6f0dc552f2231f93f5853a9ef431e9e806d7aa514d0f6b615606ce576c6"},
        "hermes": {"repo": "NousResearch/hermes-function-calling-v1",
                   "revision": "dae3e1d28cfbcf4b915c04ea1e072030529b4bda",
                   "bytes": 20554130,
                   "sha256": "769478035a886678d525d057ea66e3fd1e247f43e35c8d6d7cc866e080b6742b"},
    },
    "notes": "LoRA SFT per Liquid's lfm3_sft_with_trl recipe; v3 data transformation preserves ordinary final answers and parses Hermes JSON tool calls. No hyperparameter change from v2.",
    "gpu_visibility": "single (TRL rejects nn.DataParallel; pin to one T4 before torch import)",
    "transformation_version": "v3",
}

OUT = f"/kaggle/working/{CONFIG['experiment_id'].replace('/', '__')}"
os.makedirs(OUT, exist_ok=True)
RUN_START = time.time()

print("=" * 78)
print("EXPERIMENT", CONFIG["experiment_id"], "transformation", CONFIG["transformation_version"])
print("=" * 78)

import torch

# Fail here, before the model loads, if the visibility pin stops working. The
# alternative is spending a model load and a full data prep to be told again
# that TRL will not wrap nn.DataParallel.
visible_gpus = torch.cuda.device_count()
if visible_gpus != 1:
    raise SystemExit(
        f"expected 1 visible GPU for SFT training, found {visible_gpus}; "
        "TRL refuses nn.DataParallel, so this driver must run single-GPU"
    )
print("visible GPUs:", visible_gpus)

env = K.record_environment()
env["visible_gpus"] = visible_gpus  # physical T4s the process may use
# torch reports bf16 as "supported" on a T4 through emulation. Liquid's LFM3
# recipe loads fp16 on GPUs without native bf16 and then trains with fp16 AMP;
# loading bf16 by accident while the trainer runs fp16 AMP mixes two precisions.
# Keep the emulation-inclusive flag for reporting, but select the dtype with the
# native check, exactly as the vendor notebook does.
env["native_bf16_supported"] = torch.cuda.is_bf16_supported(including_emulation=False)
print(json.dumps(env, indent=2))
K.save(OUT, "environment.json", env)

# ---------------------------------------------------------------- load model
load_env = dict(env)
load_env["bf16_supported"] = env["native_bf16_supported"]
model, tokenizer, minfo, _ = K.load_model(
    CONFIG["model_id"], revision=CONFIG["revision"], trust_remote_code=True, env=load_env
)
# right padding for training (left padding would put pad tokens ahead of the
# supervised span); generation does not batch, so padding side is irrelevant there.
tokenizer.padding_side = "right"
print(json.dumps(minfo, indent=2))
K.save(OUT, "model.json", minfo)

# ---------------------------------------------------------------- stage A
print("\n### STAGE A: data preparation")
revisions = {name: spec["revision"] for name, spec in CONFIG["datasets"].items()}
sources = D.fetch_sources(revisions=revisions)
sources_meta = D.source_meta(revisions)
# Hash the exact bytes that will be parsed. The revision pin makes the download
# reproducible in principle; the digest makes it verifiable after the fact.
for name, path in sources.items():
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    actual = {"bytes": os.path.getsize(path), "sha256": digest.hexdigest()}
    sources_meta[name].update(actual)
    expected = CONFIG["datasets"][name]
    if actual["bytes"] != expected["bytes"] or actual["sha256"] != expected["sha256"]:
        K.save(OUT, "dataset_failure.json", {
            "config": CONFIG, "source": name,
            "expected": {"bytes": expected["bytes"], "sha256": expected["sha256"]},
            "actual": actual,
            "reason": "downloaded source does not match the pinned Hub blob",
        })
        raise SystemExit(f"{name} does not match the pinned sha256 - refusing to train")
train_recs, val_recs, prep_stats = DV3.build_dataset_v3(sources, xlam_limit=CONFIG["xlam_limit"], seed=CONFIG["seed"])
print("prep stats:", json.dumps(prep_stats, indent=2))
print(f"records: train={len(train_recs)} val={len(val_recs)}")

# v3 final-target integrity: ordinary final answers are allowed; tool observations
# are never allowed as the final assistant message.
target_integrity = {src: {"ok": 0, "reasons": Counter()} for src in ("xlam", "hermes_func_calling")}
for rec in train_recs + val_recs:
    reasons = DV3.validate_conversation_v3([m for m in rec["messages"] if m["role"] != "system"])
    src = target_integrity[rec["source"]]
    if reasons:
        src["reasons"].update(reasons)
    else:
        src["ok"] += 1
if any(v["reasons"] for v in target_integrity.values()):
    K.save(OUT, "dataset_failure.json", {"config": CONFIG, "prep_stats": prep_stats,
                                         "target_integrity": {k: dict(v) for k, v in target_integrity.items()},
                                         "reason": "v3 target-integrity failure before training"})
    raise SystemExit("v3 target-integrity failure - refusing to train")
man_v3_pre = DV3.manifest_v3(train_recs, val_recs, prep_stats, sources_meta, seed=CONFIG["seed"])
man_v3_pre["target_integrity_v3"] = {k: {"ok": v["ok"], "reasons": dict(v["reasons"])} for k, v in target_integrity.items()}
K.save(OUT, "v3_target_integrity.json", man_v3_pre["target_integrity_v3"])

train_tok, train_tok_stats = DV3.prepare_tokenised_v3(
    train_recs, tokenizer,
    max_prompt_tokens=CONFIG["max_prompt_tokens"],
    max_completion_tokens=CONFIG["max_completion_tokens"],
)
val_tok, val_tok_stats = DV3.prepare_tokenised_v3(
    val_recs, tokenizer,
    max_prompt_tokens=CONFIG["max_prompt_tokens"],
    max_completion_tokens=CONFIG["max_completion_tokens"],
)
print("tokenised train:", dict(train_tok_stats), "->", len(train_tok))
print("tokenised val:", dict(val_tok_stats), "->", len(val_tok))

if len(train_tok) < 50 or len(val_tok) < 4:
    K.save(OUT, "dataset_failure.json", {
        "config": CONFIG, "prep_stats": prep_stats,
        "n_train": len(train_tok), "n_val": len(val_tok),
        "token_stats_train": dict(train_tok_stats), "token_stats_val": dict(val_tok_stats),
        "reason": "too few usable records to train; stopping before any GPU training",
    })
    raise SystemExit("dataset too small after tokenisation - see dataset_failure.json")

leak = D.check_bench_overlap(train_recs)
print("leakage:", json.dumps({k: v for k, v in leak.items() if k != "findings"}))
try:
    D.assert_no_leakage(leak)
except D.LeakageError as exc:
    K.save(OUT, "leakage_failure.json", {"error": str(exc), "leakage_check": leak, "config": CONFIG})
    raise SystemExit(f"leakage gate blocked training: {exc}") from exc

man = DV3.manifest_v3(
    train_recs, val_recs, prep_stats, sources_meta,
    seed=CONFIG["seed"],
    token_stats={"train": dict(train_tok_stats), "val": dict(val_tok_stats)},
)
man["leakage_check"] = leak
man["n_train_tokenised"] = len(train_tok)
man["n_val_tokenised"] = len(val_tok)
lens = sorted(len(x["input_ids"]) for x in train_tok)
man["token_len_p50"] = lens[len(lens) // 2]
man["token_len_p95"] = lens[int(0.95 * (len(lens) - 1))]
man["config"] = CONFIG
K.save(OUT, "dataset_manifest.json", man)

# audit samples: a human-readable trace of what the model actually sees
def audit_render(rec):
    kwargs = dict(tools=rec["tools"], tokenize=False, add_generation_prompt=True)
    try:
        return tokenizer.apply_chat_template(rec["messages"][:-1], enable_thinking=False, **kwargs)
    except TypeError:
        return tokenizer.apply_chat_template(rec["messages"][:-1], **kwargs)


audit = []
for i in [0, len(train_recs) // 3, len(train_recs) // 2]:
    rec = train_recs[i]
    ex, why = DV3.to_prompt_completion_v3(rec, tokenizer, CONFIG["max_prompt_tokens"], CONFIG["max_completion_tokens"])
    audit.append({
        "source": rec["source"],
        "render_status": why,
        "rendered_prompt": audit_render(rec),
        "completion": rec["messages"][-1]["content"],
        "final_target_kind": "assistant_plain_text" if not DV3.parse_calls_v3(rec["messages"][-1].get("content", "")) else sorted(c["name"] for c in DV3.parse_calls_v3(rec["messages"][-1]["content"])),
        "n_prompt_tokens": sum(1 for label in ex["labels"] if label == -100) if ex else None,
        "n_supervised_tokens": sum(1 for label in ex["labels"] if label != -100) if ex else None,
    })
K.save(OUT, "audit_samples.json", audit)

# ---------------------------------------------------------------- stage B
print("\n### STAGE B: pre-training reference on the validation split")

MAX_LEN = CONFIG["max_prompt_tokens"] + CONFIG["max_completion_tokens"]
collate = S.build_collator(tokenizer, MAX_LEN)

val_batches = [collate(val_tok[i:i + 2]) for i in range(0, min(len(val_tok), 48), 2)]
pre_loss = S.val_loss(model, val_batches, device="cuda", n=12)
print("pre-training val loss:", round(pre_loss, 4))
K.save(OUT, "stage_b.json", {"val_loss_pre": pre_loss, "n_val_batches": len(val_batches)})

# ---------------------------------------------------------------- stage C/D
use_bf16 = env["native_bf16_supported"]
print("native bf16 supported:", use_bf16)
peft_config_doc = {
    "target_modules": ["q_proj", "k_proj", "v_proj", "o_proj", "in_proj", "out_proj", "w1", "w2", "w3"],
    "r": CONFIG["lora_r"], "alpha": CONFIG["lora_alpha"], "dropout": CONFIG["lora_dropout"],
}
repair = S.ensure_lora_environment()
model, _ = S.attach_lora(
    model, CONFIG["lora_r"], CONFIG["lora_alpha"], CONFIG["lora_dropout"], peft_config_doc["target_modules"]
)
model.print_trainable_parameters()
n_trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
n_total = sum(p.numel() for p in model.parameters())
K.save(OUT, "lora_setup.json", {**peft_config_doc, "n_trainable": n_trainable, "n_total": n_total,
                                 "trainable_pct": round(100 * n_trainable / n_total, 4),
                                 "train_dtype": minfo.get("dtype"),
                                 "native_bf16_supported": env.get("native_bf16_supported"),
                                 "amp": "bf16" if use_bf16 else "fp16",
                                 "environment_repair": repair})

from datasets import Dataset

train_ds = Dataset.from_list([{"input_ids": r["input_ids"], "labels": r["labels"]} for r in train_tok])
print("train dataset:", train_ds)


def make_trainer(max_steps, out_dir, epochs):
    args = S.make_sft_config(
        output_dir=out_dir,
        max_steps=max_steps,
        num_train_epochs=epochs,
        per_device_train_batch_size=CONFIG["per_device_batch"],
        gradient_accumulation_steps=CONFIG["grad_accum"],
        learning_rate=CONFIG["lr"],
        lr_scheduler_type="cosine",
        warmup_steps=max(1, int(0.05 * max_steps)),
        max_length=MAX_LEN,
        logging_steps=5,
        save_strategy="steps",
        save_steps=max(50, max_steps // 3),
        save_total_limit=2,
        bf16=use_bf16,
        fp16=not use_bf16,
        report_to="none",
        gradient_checkpointing=True,
        gradient_checkpointing_kwargs={"use_reentrant": False},
        remove_unused_columns=False,
        dataset_kwargs={"skip_prepare_dataset": True},
    )
    return S.make_sft_trainer(model, args, train_ds, collate, tokenizer)


print("\n### STAGE C: pilot run")
pilot_log = {"pilot_steps": CONFIG["pilot_steps"], "failed": False}
try:
    torch.cuda.reset_peak_memory_stats()
    t0 = time.time()
    pilot = make_trainer(max_steps=CONFIG["pilot_steps"], out_dir=f"{OUT}/pilot_ckpt", epochs=1)
    pilot.train()
    pilot_secs = time.time() - t0
    pilot_log.update({
        "pilot_secs": round(pilot_secs, 1),
        "sec_per_step": round(pilot_secs / CONFIG["pilot_steps"], 3),
        "examples_per_sec": round(CONFIG["pilot_steps"] * CONFIG["per_device_batch"] * CONFIG["grad_accum"] / pilot_secs, 2),
        "peak_vram_gb": round(torch.cuda.max_memory_allocated() / 1e9, 2),
        "loss_history": [h for h in pilot.state.log_history if "loss" in h],
    })
    pilot.save_model(f"{OUT}/pilot_adapter")
    pilot_log["adapter_bytes"] = sum(
        os.path.getsize(os.path.join(f"{OUT}/pilot_adapter", f)) for f in os.listdir(f"{OUT}/pilot_adapter")
    )
    pilot_log["val_loss_after_pilot"] = S.val_loss(pilot.model, val_batches, device="cuda", n=12)
except Exception:
    pilot_log["failed"] = True
    pilot_log["error"] = traceback.format_exc()[-3000:]
    traceback.print_exc()
K.save(OUT, "stage_c_pilot.json", pilot_log)
print(json.dumps({k: v for k, v in pilot_log.items() if k != "loss_history"}, indent=2))

# ---------------------------------------------------------------- stage D
train_log = {"failed": True, "reason": "pilot stage failed"}
best_adapter = None
pilot_adapter = f"{OUT}/pilot_adapter" if pilot_log.get("adapter_bytes") else None
if pilot_adapter:
    pilot_log["adapter_dir"] = pilot_adapter

# The pilot is a gate, not just a speed measurement. A crashed pilot, or one
# whose validation loss rose, is evidence of an unstable run; spending the full
# budget on it would produce a worse artifact and leave less quota for the
# evaluation that is the point of the experiment.
pilot_val = pilot_log.get("val_loss_after_pilot")
pilot_gate = {"pre_val_loss": pre_loss, "pilot_val_loss": pilot_val,
              "passed": False, "reason": None}
if pilot_log["failed"]:
    # v1's gate reason was None because only the success path set it, so the
    # stage D log said "pilot gate blocked full training: None". Carry the real
    # exception line into the gate.
    last_line = (pilot_log.get("error") or "").strip().splitlines()[-1:]
    pilot_gate["reason"] = "pilot run failed: " + (last_line[0] if last_line else "unknown error")
elif pilot_adapter is None:
    pilot_gate["reason"] = "pilot produced no adapter directory"
elif pilot_val is None or not math.isfinite(float(pilot_val)):
    pilot_gate["reason"] = "pilot validation loss is missing or not finite"
elif float(pilot_val) > pre_loss * 1.10:
    pilot_gate["reason"] = (f"pilot validation loss rose >10% "
                            f"({pre_loss:.4f} -> {float(pilot_val):.4f})")
else:
    pilot_gate["passed"] = True
    # A passing gate used to keep the "pilot run failed" initialisation string,
    # so stage_c_pilot.json said the pilot failed while passed was true. Derive
    # the reason from the decision instead.
    pilot_gate["reason"] = (f"pilot passed: validation loss did not rise >10% "
                            f"({pre_loss:.4f} -> {float(pilot_val):.4f})")
pilot_log["gate"] = pilot_gate
K.save(OUT, "stage_c_pilot.json", pilot_log)
print("pilot gate:", json.dumps(pilot_gate))

if pilot_gate["passed"]:
    steps_per_epoch = max(1, len(train_tok) // (CONFIG["per_device_batch"] * CONFIG["grad_accum"]))
    target_steps = min(CONFIG["max_steps_cap"], steps_per_epoch * CONFIG["target_epochs"])
    pilot_steps_done = int(pilot_log.get("pilot_steps") or CONFIG["pilot_steps"])
    # Stage C trained this same adapter in place, so its steps are already part
    # of the configured epoch budget. Stage D runs only the remainder; otherwise
    # total exposure is pilot_steps + target_steps (2.31 epochs, not 2.0).
    remaining_target_steps = max(1, target_steps - pilot_steps_done)
    est_secs = remaining_target_steps * pilot_log["sec_per_step"]
    remaining_budget_s = CONFIG["time_budget_min"] * 60 - (time.time() - RUN_START)
    # 0.65 leaves room for the post-training eval, which is the whole point of the run
    budget_steps = int(remaining_budget_s * 0.65 / max(pilot_log["sec_per_step"], 0.05))
    full_steps = int(min(remaining_target_steps, max(40, budget_steps)))
    print(f"\n### STAGE D: full run  steps_per_epoch={steps_per_epoch} target={target_steps} "
          f"pilot={pilot_steps_done} remaining_target={remaining_target_steps} "
          f"est={est_secs/60:.1f}min budget_steps={budget_steps} chosen={full_steps}")
    if budget_steps < 40:
        train_log = {"failed": False, "skipped": True,
                     "pilot_steps": pilot_steps_done,
                     "effective_steps": pilot_steps_done,
                     "reason": f"only {remaining_budget_s/60:.0f} min left, too few steps to be worth it"}
        print("skipping stage D:", train_log["reason"])
    else:
        try:
            torch.cuda.reset_peak_memory_stats()
            t0 = time.time()
            trainer = make_trainer(max_steps=full_steps, out_dir=f"{OUT}/full_ckpt", epochs=CONFIG["target_epochs"])
            trainer.train()
            full_secs = time.time() - t0
            trainer.save_model(f"{OUT}/final_adapter")
            best_adapter = f"{OUT}/final_adapter"
            train_log = {
                "failed": False,
                "full_steps": full_steps,
                "steps_per_epoch": steps_per_epoch,
                "target_steps": target_steps,
                "pilot_steps": pilot_steps_done,
                "effective_steps": pilot_steps_done + full_steps,
                "effective_epochs": round((pilot_steps_done + full_steps) / steps_per_epoch, 3),
                "full_secs": round(full_secs, 1),
                "peak_vram_gb": round(torch.cuda.max_memory_allocated() / 1e9, 2),
                "val_loss_pre": pre_loss,
                "val_loss_post": S.val_loss(trainer.model, val_batches, device="cuda", n=12),
                "loss_history": [h for h in trainer.state.log_history if "loss" in h],
                "trainable_params": sum(p.numel() for p in trainer.model.parameters() if p.requires_grad),
                "total_params": sum(p.numel() for p in trainer.model.parameters()),
                "effective_batch": CONFIG["per_device_batch"] * CONFIG["grad_accum"],
            }
        except Exception:
            train_log = {"failed": True, "error": traceback.format_exc()[-3000:], "chosen_steps": full_steps,
                         "pilot_steps": pilot_steps_done,
                         "planned_effective_steps": pilot_steps_done + full_steps}
            traceback.print_exc()
            # whatever the last checkpoint wrote is still evaluable
            ckpts = sorted(glob.glob(f"{OUT}/full_ckpt/checkpoint-*"), key=lambda p: int(p.rsplit("-", 1)[-1]))
            if ckpts:
                best_adapter = ckpts[-1]
else:
    train_log = {"failed": False, "skipped": True,
                 "reason": "pilot gate blocked full training: " + str(pilot_gate["reason"])}
    print("skipping stage D:", train_log["reason"])
K.save(OUT, "stage_d_train.json", train_log)
print(json.dumps({k: v for k, v in train_log.items() if k != "loss_history"}, indent=2))

# ---------------------------------------------------------------- stage E
# Evaluate the artifact that was actually saved, reloaded into a fresh base. That
# is what downstream use looks like, and it makes "the number came from this
# adapter directory" true by construction rather than by assumption.
print("\n### STAGE E: reload the saved adapter and evaluate on the frozen suite")

import gc

adapter_check = {"adapter_dir": best_adapter, "reload_ok": False}
eval_minfo = None
eval_model = None
eval_skip_reason = None if best_adapter else (
    "no full-run adapter was saved; refusing to report base-model metrics as fine-tuned")
eval_source = "no adapter saved - evaluation skipped"

if best_adapter:
    # free the training copy first: two 1.7B models plus optimizer state do not
    # comfortably fit a 16 GB card.
    for _name in ("trainer", "pilot"):
        if _name in globals():
            del globals()[_name]
    del model
    gc.collect()
    torch.cuda.empty_cache()
    try:
        from peft import PeftModel

        # Evaluate in the ambient dtype (bf16 through emulation on this T4), the
        # same dtype the LFM3 baseline used. Training ran in fp16 per Liquid's
        # recipe; PEFT casts the adapter into the base model on load, so the
        # baseline-vs-adapter comparison does not confound dtype.
        base2, _, eval_minfo, _ = K.load_model(
            CONFIG["model_id"], revision=CONFIG["revision"], trust_remote_code=True, env=env
        )
        eval_model = PeftModel.from_pretrained(base2, best_adapter)
        eval_model.eval()
        adapter_check["reload_ok"] = True
        adapter_check["eval_dtype"] = eval_minfo.get("dtype")
        adapter_check["files"] = sorted(
            f for f in os.listdir(best_adapter) if os.path.isfile(os.path.join(best_adapter, f))
        )
        adapter_check["bytes"] = sum(os.path.getsize(os.path.join(best_adapter, f))
                                     for f in adapter_check["files"])
        # The README promises the adapter digest; compute it over the saved files
        # so the reported metrics can be tied to these exact bytes.
        import hashlib

        per_file, combined = {}, hashlib.sha256()
        for name in adapter_check["files"]:
            with open(os.path.join(best_adapter, name), "rb") as fh:
                data = fh.read()
            per_file[name] = hashlib.sha256(data).hexdigest()
            combined.update(name.encode("utf-8"))
            combined.update(data)
        adapter_check["sha256"] = per_file
        adapter_check["digest"] = combined.hexdigest()
        eval_source = f"reloaded {best_adapter}"
    except Exception:
        adapter_check["error"] = traceback.format_exc()[-2500:]
        traceback.print_exc()
        eval_source = "reload failed - evaluation skipped"
K.save(OUT, "stage_e_adapter_check.json", adapter_check)
print("eval source:", eval_source)

gen = None
if eval_model is not None:
    gen = K.sb.Generator(eval_model, tokenizer, max_new_tokens=CONFIG["eval_max_new_tokens"],
                         name=CONFIG["model_id"] + "+lora-v3", enable_thinking=CONFIG["enable_thinking"])
    eval_model.eval()
caps = {
    "tools_kwarg": K.sb.template_supports(tokenizer, "tools"),
    "native_tool_role": K.runner.probe_tool_role(tokenizer),
}
smoke = K.smoke_test(gen) if gen is not None else {"ok": False, "error": "no evaluable model"}
print("SMOKE:", json.dumps(smoke)[:500])
print("CAPS:", caps)

eval_error = None
result = {"metrics": {}, "per_case": [], "records": []}
if adapter_check["reload_ok"] and gen is not None:
    try:
        result = K.run_suite(gen, CONFIG["suite"], max_new_tokens=CONFIG["eval_max_new_tokens"],
                             tools_kwarg=caps["tools_kwarg"], native_tool_role=caps["native_tool_role"])
    except Exception:
        eval_error = traceback.format_exc()[-3000:]
        traceback.print_exc()
else:
    eval_error = eval_skip_reason or "adapter reload failed; see stage_e_adapter_check.json"

payload = {
    "schema_version": K.RESULT_SCHEMA_VERSION,
    "provenance": K.provenance(CONFIG, minfo, env),
    "config": CONFIG,
    "model": minfo,
    "eval_model": eval_minfo,
    "environment": env,
    "dataset_manifest": man,
    "lora_setup": {"n_trainable": n_trainable, "n_total": n_total,
                   "trainable_pct": round(100 * n_trainable / n_total, 4),
                   "train_dtype": minfo.get("dtype"),
                   "eval_dtype": adapter_check.get("eval_dtype"),
                   "native_bf16_supported": env.get("native_bf16_supported"),
                   "amp": "bf16" if use_bf16 else "fp16"},
    "pilot": pilot_log,
    "pilot_gate": pilot_gate,
    "pilot_adapter": pilot_adapter,
    "train": train_log,
    "best_adapter": best_adapter,
    "adapter_check": adapter_check,
    "eval_source": eval_source,
    "eval_error": eval_error,
    "capabilities": caps,
    "smoke_test": smoke,
    "metrics": result["metrics"],
    "per_case": result["per_case"],
    "records": result["records"],
    "peak_process_ram_gb": K.peak_ram_gb(),
    "total_elapsed_min": round((time.time() - RUN_START) / 60, 1),
}
K.save(OUT, "results.json", payload)
K.save(OUT, "per_case.json", result["per_case"])

print("\n===== RAW PREDICTIONS =====")
for r in result["records"]:
    print(f"\n--- {r['case_id']} step {r['step']} ({r['category']}) passed={r['passed']} tools={r['called_tools']}")
    print("FAILS:", r["failures"])
    print("RAW:", (r["raw"] or "")[:600].replace("\n", " | "))

K.print_summary(CONFIG["experiment_id"], result["metrics"])
print("\nARTIFACTS:")
for root, _dirs, files in os.walk(OUT):
    for f in files:
        p = os.path.join(root, f)
        print(f"  {p}  {os.path.getsize(p)} bytes")
