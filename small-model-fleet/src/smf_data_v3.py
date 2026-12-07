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
from __future__ import annotations

import json
import random
import re
from collections import Counter
from typing import Iterable

import smf_data as D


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
    for src, rows in sorted(by_src.items()):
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
