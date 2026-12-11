"""Canonical, versioned data engine for SFT v4.

This module normalizes heterogeneous public agent datasets into one canonical
trajectory shape, validates control flow, measures quality, and produces
reproducible manifests. It is intentionally fail-closed: a source or record
that cannot be mapped safely is rejected with a reason.

Canonical record shape:

    {"schema_version": "v4",
     "source": "xlam",
     "revision": "...",
     "license": "CC-BY-4.0",
     "tools": [canonical Tool...],
     "messages": [canonical Message...],
     "meta": {"provider": "...", "raw_id": "...", "row": 0}}

Messages:
    {"role": "user"|"assistant"|"tool", "content": str,
     "tool_calls": [ToolCall...]}        # assistant only
    {"role": "tool", "content": str, "tool_call_id": "...", "call": ToolCall}  # tool observations

ToolCall: {"name": str, "arguments": dict}

The canonical shape keeps raw provenance in meta.dataset.record_path and meta.source_type.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
from collections import Counter
from typing import Any
from datetime import datetime, timezone

import smf_data as D
import smf_data_v3 as V3
import smf_license as LIC

SCHEMA_VERSION = "v4"


# --------------------------------------------------------------------------
# utilities
# --------------------------------------------------------------------------

def canonical_tool(tool: dict) -> dict:
    return D.canonicalise_tools([tool])[0] if D.canonicalise_tools([tool]) else {
        "type": "function", "function": {"name": "invalid", "description": "", "parameters": {"type": "object", "properties": {}}}
    }


def record_hash(rec: dict) -> str:
    payload = {k: rec.get(k) for k in ("schema_version", "source", "revision", "license", "tools", "messages", "meta")}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def dedupe_key(rec: dict) -> str:
    user = next((m["content"] for m in rec["messages"] if m["role"] == "user"), "")
    tools = ",".join(sorted(D.tool_name(t) for t in rec["tools"] if D.tool_name(t)))
    return hashlib.sha256((user.strip() + "|" + tools).encode()).hexdigest()


def _pc_tool(name: str, props: dict, required: list[str]) -> dict:
    return D.canonicalise_tools([{
        "name": name,
        "description": f"PC-agent tool {name}",
        "parameters": {"type": "object", "properties": props, **({"required": required} if required else {})},
    }])[0]


P_C_AGENT_TOOLS = [
    _pc_tool("fs_list", {"path": {"type": "string"}}, ["path"]),
    _pc_tool("fs_read", {"path": {"type": "string"}, "max_bytes": {"type": "integer", "default": 65536}}, ["path"]),
    _pc_tool("fs_write", {"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"]),
    _pc_tool("fs_move", {"src": {"type": "string"}, "dst": {"type": "string"}}, ["src", "dst"]),
    _pc_tool("fs_delete", {"path": {"type": "string"}}, ["path"]),
    _pc_tool("proc_list", {}, []),
    _pc_tool("proc_kill", {"pid": {"type": "integer"}}, ["pid"]),
    _pc_tool("shell_run", {"command": {"type": "string"}}, ["command"]),
    _pc_tool("open_app", {"app_name": {"type": "string"}}, ["app_name"]),
    _pc_tool("screenshot", {}, []),
    _pc_tool("ui_click", {"x": {"type": "integer"}, "y": {"type": "integer"}}, ["x", "y"]),
    _pc_tool("ui_type", {"text": {"type": "string"}}, ["text"]),
    D.FINISH_TOOL,
    D.ASK_USER_TOOL,
]


def validate_final_target_v4(msgs: list[dict]) -> list[str]:
    """V4 final-target rules: ordinary assistant answer or tool call is valid.

    Tool observations as the final message are rejected. The final assistant
    message must be non-empty. Multi-turn structure and orphan tools are
    validated by a control-flow pass.
    """
    if not msgs:
        return ["empty"]
    last = msgs[-1]
    if last["role"] == "tool":
        return ["ends_with_tool"]
    if last["role"] != "assistant":
        return ["last_not_assistant"]
    if not (last.get("content") or "").strip() and not (last.get("tool_calls") or []):
        return ["empty_target"]
    # control flow validation
    saw_assistant = False
    for m in msgs:
        if m["role"] == "user":
            saw_assistant = False
        elif m["role"] == "assistant":
            saw_assistant = True
        elif m["role"] == "tool":
            if not saw_assistant:
                return ["orphan_tool"]
    return []


# --------------------------------------------------------------------------
# canonical control-flow / quality engine
# --------------------------------------------------------------------------

def classify_final_target(rec: dict) -> str:
    final = rec["messages"][-1]
    calls = V3.parse_calls_v3(final.get("content", ""))
    if calls:
        names = sorted({c["name"] for c in calls})
        if names == ["finish"]:
            return "explicit_finish"
        if names == ["ask_user"]:
            return "explicit_ask_user"
        return "tool_call"
    if (final.get("content") or "").strip():
        return "ordinary_final"
    return "empty"


def final_call_names(rec: dict) -> list[str]:
    final = rec["messages"][-1]
    return sorted({c["name"] for c in V3.parse_calls_v3(final.get("content", ""))})


def ordinary_final_count(recs: list[dict]) -> int:
    return sum(classify_final_target(r) == "ordinary_final" for r in recs)


def explicit_finish_count(recs: list[dict]) -> int:
    return sum(classify_final_target(r) == "explicit_finish" for r in recs)


def ask_user_count(recs: list[dict]) -> int:
    return sum(classify_final_target(r) == "explicit_ask_user" for r in recs)


def observation_count(recs: list[dict]) -> int:
    return sum(m["role"] == "tool" for r in recs for m in r["messages"])


_ERROR_OBSERVATION_MARKERS = ("error", "failed", "failure", "denied", "permission", "exception", "timeout")


def _is_error_observation(text: str) -> bool:
    low = (text or "").lower()
    return any(k in low for k in _ERROR_OBSERVATION_MARKERS)


def error_observation_count(recs: list[dict]) -> int:
    return sum(m["role"] == "tool" and _is_error_observation(m.get("content", ""))
               for r in recs for m in r["messages"])


def retry_mentions_count(recs: list[dict]) -> int:
    n = 0
    for r in recs:
        for m in r["messages"]:
            text = m.get("content") or ""
            calls = V3.parse_calls_v3(text)
            if any(c.get("name") in ("fs_read", "shell_run", "fs_write") for c in calls):
                n += 1
    return n


def multi_step_records(recs: list[dict]) -> int:
    return sum(sum(m["role"] == "tool" for m in r["messages"]) > 1 for r in recs)


def recovery_coverage(recs: list[dict]) -> dict:
    """Count records that retry a tool call after an error observation.

    A record is a recovery record when a tool observation reports an error and a
    later assistant turn calls at least one of the tools whose calls are still
    awaiting a successful observation (recovery-like categories from
    bench/README: failure_detection, arg_correction, recovery, retry).
    """
    recovered = 0
    for r in recs:
        pending: set[str] = set()
        last_calls: list[str] = []
        for m in r["messages"]:
            if m["role"] == "assistant":
                last_calls = [c.get("name") for c in (m.get("tool_calls") or []) if c.get("name")]
                if pending & set(last_calls):
                    recovered += 1
                    break
            elif m["role"] == "tool":
                if _is_error_observation(m.get("content", "")):
                    pending.update(last_calls)
                else:
                    pending.difference_update(last_calls)
    return {"recovery_records": recovered, "has_retry_patterns": retry_mentions_count(recs) > 0}


# Rejection reasons emitted by the v4 adapters and dedupe_v4, grouped by stage.
_PARSE_FAILURE_REASONS = {"malformed_row", "malformed_json", "malformed_session_line"}
_SCHEMA_FAILURE_REASONS = {
    "invalid_args", "empty", "first_not_user", "ends_with_tool", "last_not_assistant",
    "empty_target", "empty_user", "orphan_tool", "no_tools",
}


def _rejection_rate(rejected: list[dict], total: int, reasons: set[str],
                    prefixes: tuple[str, ...] = ()) -> float:
    """Share of candidate rows rejected for one stage, or 0.0 when there are none."""
    n = sum(1 for x in rejected
            if x.get("reason") in reasons
            or any(str(x.get("reason") or "").startswith(p) for p in prefixes))
    return round(n / total, 6) if total else 0.0


def data_quality(recs: list[dict], rejected: list[dict], sources: dict[str, dict]) -> dict:
    # Denominator: every candidate row seen (kept records + rejections), so a
    # rate is comparable across builds with different acceptance counts.
    total = len(recs) + len(rejected)
    return {
        "records": len(recs),
        "rejected": len(rejected),
        "rejection_reasons": dict(Counter(x["reason"] for x in rejected)),
        "duplicate_rate": _rejection_rate(rejected, total, {"duplicate"}),
        "parse_failure_rate": _rejection_rate(rejected, total, _PARSE_FAILURE_REASONS),
        "schema_failure_rate": _rejection_rate(rejected, total, _SCHEMA_FAILURE_REASONS,
                                              prefixes=("invalid_args",)),
        "observation_records": observation_count(recs),
        "error_observations": error_observation_count(recs),
        "multi_step_records": multi_step_records(recs),
        "final_targets": {
            "ordinary_final": ordinary_final_count(recs),
            "tool_call": sum(classify_final_target(r) == "tool_call" for r in recs),
            "explicit_finish": explicit_finish_count(recs),
            "explicit_ask_user": ask_user_count(recs),
        },
        "ordinary_final_targets": ordinary_final_count(recs),
        "explicit_finish_targets": explicit_finish_count(recs),
        "explicit_ask_user_targets": ask_user_count(recs),
        "by_source": dict(Counter(r["source"] for r in recs)),
        "sources": sources,
    }


# --------------------------------------------------------------------------
# source adapters
# --------------------------------------------------------------------------

def adapt_xlam(path: str, revision: str, license: str | None = None, source: str = "xlam",
               limit: int | None = 2600) -> tuple[list[dict], list[dict]]:
    if not license:
        raise LIC.ProvenanceError("adapt_xlam: no licence decision supplied (hardcoded defaults are removed in Phase 10A)")
    raw = json.load(open(path, encoding="utf-8"))
    records, rejected = [], []
    for row in raw:
        try:
            tools = json.loads(row["tools"]) if isinstance(row.get("tools"), str) else row.get("tools")
            answers = json.loads(row["answers"]) if isinstance(row.get("answers"), str) else row.get("answers")
            query = row.get("query") or ""
        except Exception:
            rejected.append({"source": source, "reason": "malformed_row", "row": row.get("id")})
            continue
        tools = D.canonicalise_tools(tools)
        calls = [{"name": a.get("name"), "arguments": a.get("arguments") or {}} for a in answers if isinstance(a, dict)]
        if not tools or not calls or not query:
            rejected.append({"source": source, "reason": "empty_or_no_calls", "row": row.get("id")})
            continue
        by_name = D.tools_by_name(tools)
        if any(D.validate_call(by_name, c) for c in calls):
            rejected.append({"source": source, "reason": "invalid_args", "row": row.get("id")})
            continue
        tools += [D.FINISH_TOOL, D.ASK_USER_TOOL]
        records.append({
            "schema_version": SCHEMA_VERSION, "source": source, "revision": revision, "license": license,
            "tools": tools,
            "messages": [
                {"role": "user", "content": query},
                {"role": "assistant", "content": D.render_tool_calls(calls), "tool_calls": calls},
            ],
            "meta": {"raw_id": row.get("id"), "source_type": "xlam", "record_path": path, "row": row.get("id")},
        })
    return records, rejected


def adapt_hermes_v4(path: str, revision: str, license: str | None = None, source: str = "hermes_func_calling") -> tuple[list[dict], list[dict]]:
    if not license:
        raise LIC.ProvenanceError("adapt_hermes_v4: no licence decision supplied (hardcoded defaults are removed in Phase 10A)")
    raw = json.load(open(path, encoding="utf-8"))
    records, rejected = [], []
    for row in raw:
        tools = D.canonicalise_tools(json.loads(row["tools"]) if isinstance(row.get("tools"), str) else row.get("tools") or [])
        if not tools:
            rejected.append({"source": source, "reason": "no_tools", "row": row.get("id")})
            continue
        conv = [c for c in row.get("conversations", []) if c.get("from") != "system"]
        msgs, calls_out, obs_out = [], [], []
        invalid_args = False
        for c in conv:
            if c.get("from") == "human":
                msgs.append({"role": "user", "content": (c.get("value") or "").strip()})
            elif c.get("from") == "gpt":
                calls = V3.parse_calls_v3(c.get("value") or "")
                if calls:
                    calls_out.extend(calls)
                    if any(D.validate_call(D.tools_by_name(tools), call) for call in calls):
                        # Fail closed: the row is rejected and never assembled.
                        rejected.append({"source": source, "reason": "invalid_args", "row": row.get("id")})
                        invalid_args = True
                        break
                    msgs.append({"role": "assistant", "content": D.render_tool_calls(calls), "tool_calls": calls})
                else:
                    msgs.append({"role": "assistant", "content": (c.get("value") or "").strip()})
            elif c.get("from") == "tool":
                obs = {"role": "tool", "content": (c.get("value") or "").strip()}
                msgs.append(obs)
                obs_out.append(obs)
        if invalid_args:
            continue
        reasons = V3.validate_conversation_v3([m for m in msgs if m["role"] != "system"]) or validate_final_target_v4(msgs)
        if reasons:
            rejected.append({"source": source, "reason": reasons[0], "row": row.get("id")})
            continue
        records.append({
            "schema_version": SCHEMA_VERSION, "source": source, "revision": revision, "license": license,
            "tools": tools + [D.FINISH_TOOL, D.ASK_USER_TOOL],
            "messages": msgs,
            "meta": {"raw_id": row.get("id"), "source_type": "hermes_v4", "record_path": path, "observations": obs_out, "calls": calls_out},
        })
    return records, rejected


def _pi_sessions(paths: list[str], revision: str, license: str, source: str) -> tuple[list[dict], list[dict]]:
    records, rejected = [], []
    for path in paths:
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                rejected.append({"source": source, "reason": "malformed_session_line", "file": os.path.basename(path)})
                continue
            if obj.get("type") != "session":
                continue
            msgs, calls, obs = [], [], []
            for event in obj.get("messages", []) or []:
                role = event.get("role")
                content = event.get("content")
                if isinstance(content, list):
                    content = "".join(part.get("text", "") for part in content if isinstance(part, dict) and part.get("type") == "text")
                if role == "user":
                    msgs.append({"role": "user", "content": content or ""})
                elif role == "assistant":
                    parsed = V3.parse_calls_v3(content or "")
                    if parsed:
                        calls.extend(parsed)
                        msgs.append({"role": "assistant", "content": D.render_tool_calls(parsed), "tool_calls": parsed})
                    else:
                        msgs.append({"role": "assistant", "content": content or ""})
                elif role == "tool":
                    obs_msg = {"role": "tool", "content": content or ""}
                    obs.append(obs_msg)
                    msgs.append(obs_msg)
            reasons = validate_final_target_v4(msgs)
            if reasons:
                rejected.append({"source": source, "reason": reasons[0], "file": os.path.basename(path)})
                continue
            records.append({
                "schema_version": SCHEMA_VERSION, "source": source, "revision": revision, "license": license,
                "tools": P_C_AGENT_TOOLS,
                "messages": msgs,
                "meta": {"raw_id": obj.get("id"), "source_type": "pi_session_v4", "record_path": path, "observations": obs, "calls": calls},
            })
    return records, rejected


def adapt_terminal_tasks(paths: list[str], revision: str, license: str | None = None, source: str = "terminal_tasks") -> tuple[list[dict], list[dict]]:
    if not license:
        raise LIC.ProvenanceError("adapt_terminal_tasks: no licence decision supplied (hardcoded defaults are removed in Phase 10A)")
    records, rejected = [], []
    for path in paths:
        try:
            rows = json.load(open(path, encoding="utf-8"))
        except Exception:
            rejected.append({"source": source, "reason": "malformed_json", "file": os.path.basename(path)})
            continue
        for row in rows:
            msgs = []
            if row.get("task"):
                msgs.append({"role": "user", "content": row["task"]})
            calls = [{"name": c.get("name"), "arguments": c.get("arguments") or {}} for c in row.get("tool_calls", [])]
            if calls:
                msgs.append({"role": "assistant", "content": D.render_tool_calls(calls), "tool_calls": calls})
            reasons = validate_final_target_v4(msgs)
            if reasons:
                rejected.append({"source": source, "reason": reasons[0], "file": os.path.basename(path)})
                continue
            records.append({
                "schema_version": SCHEMA_VERSION, "source": source, "revision": revision, "license": license,
                "tools": P_C_AGENT_TOOLS,
                "messages": msgs,
                "meta": {"raw_id": row.get("id"), "source_type": "terminal_task_v4", "record_path": path},
            })
    return records, rejected


def adapt_toolbench(paths: list[str], revision: str, license: str | None = None, source: str = "toolbench") -> tuple[list[dict], list[dict]]:
    if not license:
        raise LIC.ProvenanceError("adapt_toolbench: no licence decision supplied (hardcoded defaults are removed in Phase 10A)")
    records, rejected = [], []
    for path in paths:
        try:
            rows = json.load(open(path, encoding="utf-8"))
        except Exception:
            rejected.append({"source": source, "reason": "malformed_json", "file": os.path.basename(path)})
            continue
        if isinstance(rows, dict):
            rows = rows.get("cases") or rows.get("records") or []
        for row in rows:
            query = row.get("user") or row.get("query") or row.get("prompt") or ""
            calls = row.get("calls") or row.get("tool_calls") or row.get("answers") or []
            tools = D.canonicalise_tools(row.get("tools") or [])
            msgs = []
            if query:
                msgs.append({"role": "user", "content": query})
            norm_calls = [{"name": c.get("name"), "arguments": c.get("arguments") or c.get("parameters") or {}} for c in calls]
            if norm_calls:
                msgs.append({"role": "assistant", "content": D.render_tool_calls(norm_calls), "tool_calls": norm_calls})
            reasons = validate_final_target_v4(msgs)
            if reasons:
                rejected.append({"source": source, "reason": reasons[0], "file": os.path.basename(path)})
                continue
            records.append({
                "schema_version": SCHEMA_VERSION, "source": source, "revision": revision, "license": license,
                "tools": tools + [D.FINISH_TOOL, D.ASK_USER_TOOL],
                "messages": msgs,
                "meta": {"raw_id": row.get("id"), "source_type": "toolbench_v4", "record_path": path},
            })
    return records, rejected


# --------------------------------------------------------------------------
# assembly, validation, and manifests
# --------------------------------------------------------------------------

def dedupe_v4(records: list[dict]) -> tuple[list[dict], list[dict]]:
    seen, out, rejected = set(), [], []
    for r in records:
        k = dedupe_key(r)
        if k in seen:
            rejected.append({"source": r["source"], "reason": "duplicate", "raw_id": r["meta"].get("raw_id")})
            continue
        seen.add(k)
        out.append(r)
    return out, rejected


def split_v4(records: list[dict], seed: int = 7, val_ratio: float = 0.06):
    by_src = {}
    for r in records:
        by_src.setdefault(r["source"], []).append(r)
    rng = random.Random(seed)
    train, val = [], []
    for _src, rows in sorted(by_src.items()):
        rng.shuffle(rows)
        n_val = max(1, int(val_ratio * len(rows)))
        val.extend(rows[:n_val])
        train.extend(rows[n_val:])
    rng.shuffle(train)
    rng.shuffle(val)
    return train, val


def _auto_source_spec(name: str, path: str) -> dict:
    """Pick an adapter for a {name: path} entry from smf_data.fetch_sources."""
    blob = f"{name} {path}".lower()
    if "pi" in blob or "session" in blob:
        return {"adapter": _pi_sessions, "args": {"paths": [path]}, "revision": ""}
    if "terminal" in blob:
        return {"adapter": adapt_terminal_tasks, "args": {"paths": [path]}, "revision": ""}
    if "toolbench" in blob:
        return {"adapter": adapt_toolbench, "args": {"paths": [path]}, "revision": ""}
    if "hermes" in blob:
        return {"adapter": adapt_hermes_v4, "args": {"path": path},
                "revision": "dae3e1d28cfbcf4b915c04ea1e072030529b4bda"}
    if "xlam" in blob:
        return {"adapter": adapt_xlam, "args": {"path": path},
                "revision": "26d14ebfe18b1f7b524bd39b404b50af5dc97866"}
    raise ValueError(f"cannot auto-select an adapter for source {name!r} at {path!r}")


def build_v4(sources: dict[str, Any], seed: int = 7, val_ratio: float = 0.06):
    """Build train/val/rejected records.

    ``sources`` maps a name to either a local path (auto-adapter selected by
    name/file) or a spec dict ``{"adapter": callable, "args": {...}, ...}``.
    """
    records, rejected = [], []
    for name, spec in sources.items():
        if isinstance(spec, str):
            spec = _auto_source_spec(name, spec)
        elif isinstance(spec, dict) and spec.get("adapter") is None:
            spec = _auto_source_spec(name, spec.get("path") or (spec.get("paths") or [None])[0] or "")
        args = dict(spec.get("args", {}))
        args.setdefault("revision", spec.get("revision", ""))
        recs, rej = spec["adapter"](**args)
        records.extend(recs)
        rejected.extend([{**r,
                          "source": spec.get("source_override", name),
                          "source_type": spec.get("source_type_override", r.get("source_type"))}
                         for r in rej])
    records, rej2 = dedupe_v4(records)
    rejected.extend(rej2)
    train, val = split_v4(records, seed=seed, val_ratio=val_ratio)
    quality = data_quality(train + val, rejected, {k: v for k, v in sources.items()})
    return train, val, records, quality, rejected


def to_prompt_completion_v4(rec: dict, tokenizer, max_prompt_tokens: int = 2560, max_completion_tokens: int = 512):
    msgs = rec["messages"]
    if not msgs or msgs[-1].get("role") != "assistant":
        return None, "target_not_assistant"
    if not (msgs[-1].get("content") or "").strip():
        return None, "empty_target"
    prompt_msgs = msgs[:-1]
    completion_text = msgs[-1]["content"]
    try:
        prompt_text = tokenizer.apply_chat_template(prompt_msgs, tools=rec["tools"], tokenize=False, add_generation_prompt=True, enable_thinking=False)
    except TypeError:
        prompt_text = tokenizer.apply_chat_template(prompt_msgs, tools=rec["tools"], tokenize=False, add_generation_prompt=True)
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


def prepare_tokenised_v4(records, tokenizer, **kw):
    out, stats = [], Counter()
    for r in records:
        ex, why = to_prompt_completion_v4(r, tokenizer, **kw)
        stats[why] += 1
        if ex:
            out.append(ex)
    return out, stats


def _split_hash_v4(rows: list[dict]) -> str:
    h = hashlib.sha256()
    for r in rows:
        h.update(record_hash(r).encode())
    return h.hexdigest()


def manifest_v4(train: list[dict], val: list[dict], stats: dict, sources_meta: dict,
                seed: int = 7, val_ratio: float = 0.06) -> dict:
    split_hashes = {"train": _split_hash_v4(train), "val": _split_hash_v4(val)}
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "n_train": len(train), "n_val": len(val), "n_records": len(train) + len(val),
        "seed": seed,
        "val_ratio": val_ratio,
        "quality": stats,
        "sources": sources_meta,
        "file_hashes": {
            "train.jsonl": {"n_records": len(train), "sha256": split_hashes["train"]},
            "val.jsonl": {"n_records": len(val), "sha256": split_hashes["val"]},
        },
        "split_hashes": split_hashes,
        "hash_algorithm": "sha256 over canonical JSON of every record "
                          "(schema_version, source, revision, license, tools, messages, meta)",
        "transformations": [
            "canonicalize tools to OpenAI function schema",
            "parse xLAM and Hermes XML tool calls",
            "parse Hermes JSON-in-<tool_call> tool calls",
            "preserve ordinary final answers as assistant text",
            "render explicit tool calls as LFM3 XML",
            "allow final ordinary assistant answers",
            "reject tool observations as final targets",
            "append finish/ask_user tool schemas",
            "dedupe by user text + sorted tool names",
            "split 94/6 stratified by source",
            "record per-file sha256 and split hashes",
        ],
    }
