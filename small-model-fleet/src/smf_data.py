"""Dataset preparation for the LFM3 PC-agent SFT experiment.

Runs on Kaggle. Downloads public sources, normalises them into one canonical
record shape, validates every tool call against its own schema, de-duplicates,
splits, and pre-tokenises prompt/completion pairs with the assistant span
masked so the loss is computed on the answer only.

Canonical record:
    {"source": str, "tools": [openai tool dicts], "messages": [
        {"role": "system"|"user"|"assistant"|"tool", "content": str}], "meta": {...}}

Transformations applied (all documented in experiments/datasets/dataset-audit.md):
  * every source tool, flat or already OpenAI-wrapped, becomes one canonical
    ``{"type": "function", "function": {...}}`` entry with JSON-Schema parameters
  * assistant tool calls are re-rendered from JSON into LFM3's native XML form
  * `finish` and `ask_user` are added to every tool list
  * a trailing assistant text answer that follows a tool result is re-rendered
    as a `finish` call so the model learns completion detection
  * records whose tool call does not validate against its own schema are dropped
  * records whose final turn is not a tool-calling assistant message are dropped
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
from collections import Counter

import smf_paths as paths

# --------------------------------------------------------------------------
# constants
# --------------------------------------------------------------------------

FINISH_TOOL = {
    "type": "function",
    "function": {
        "name": "finish",
        "description": "Declare the task complete and report the outcome. Call only when the task is actually done.",
        "parameters": {
            "type": "object",
            "properties": {"summary": {"type": "string", "description": "One or two sentences describing what was achieved"}},
            "required": ["summary"],
        },
    },
}

ASK_USER_TOOL = {
    "type": "function",
    "function": {
        "name": "ask_user",
        "description": "Ask the user for information you cannot obtain with another tool.",
        "parameters": {
            "type": "object",
            "properties": {"question": {"type": "string", "description": "A single specific question"}},
            "required": ["question"],
        },
    },
}

TRAIN_SYSTEM_PROMPT = (
    "You are pc_agent, a local worker of a small agent fleet.\n"
    "Every action goes through one of the provided tools. Never claim an action happened unless a tool result confirms it.\n"
    "Emit exactly one tool call per turn, with arguments that match the schema exactly.\n"
    "Read the tool result before deciding the next call. If a result is an error, do not pretend it succeeded: "
    "fix the cause, retry once, or ask the user.\n"
    "When the task is complete, call finish with a summary of at most two sentences.\n"
    "If the request is ambiguous or needs a fact you cannot obtain with a tool, call ask_user instead of guessing."
)

# Revisions observed on the Hub on 2026-11-18. Pinning them makes the exact data
# an experiment used recoverable; fetching by branch would let the source drift
# between a dry-run and the training run.
SOURCE_SPECS = {
    "xlam": {
        "repo": "lockon/xlam-function-calling-60k",
        "file": "xlam_function_calling_60k.json",
        "license": "cc-by-4.0",
        "revision": "26d14ebfe18b1f7b524bd39b404b50af5dc97866",
        "upstream": "Salesforce/xlam-function-calling-60k",
    },
    "hermes": {
        "repo": "NousResearch/hermes-function-calling-v1",
        "file": "func-calling.json",
        "license": "apache-2.0",
        "revision": "dae3e1d28cfbcf4b915c04ea1e072030529b4bda",
        "upstream": None,
    },
}

HF_BASE = "https://huggingface.co"


class LeakageError(RuntimeError):
    """Raised when the benchmark overlap check cannot prove the data is clean."""


# --------------------------------------------------------------------------
# download
# --------------------------------------------------------------------------


def source_meta(revisions=None):
    """Registry metadata with the revision actually requested."""
    revisions = revisions or {}
    out = {}
    for name, spec in SOURCE_SPECS.items():
        out[name] = {
            "repo": spec["repo"],
            "file": spec["file"],
            "license": spec["license"],
            "revision_requested": revisions.get(name, spec["revision"]),
        }
        if spec.get("upstream"):
            out[name]["upstream"] = spec["upstream"]
    return out


def fetch_sources(cache_dir=None, sources=None, revisions=None):
    """Download the raw dataset files at pinned revisions. Returns {name: local_path}.

    A relative or off-drive ``cache_dir`` is rejected on Windows before any
    network call, so a local data run cannot fall back to ``C:``.
    """
    from huggingface_hub import hf_hub_download

    if cache_dir is None:
        cache_dir = paths.cache_dir("smf-data")
    else:
        cache_dir = paths.assert_under(os.path.abspath(cache_dir), purpose="dataset cache")
    os.makedirs(cache_dir, exist_ok=True)

    revisions = revisions or {}
    sources = sources or {name: (spec["repo"], spec["file"]) for name, spec in SOURCE_SPECS.items()}
    out = {}
    for name, (repo, filename) in sources.items():
        revision = revisions.get(name, SOURCE_SPECS.get(name, {}).get("revision"))
        out[name] = hf_hub_download(
            repo_id=repo, filename=filename, repo_type="dataset", revision=revision, cache_dir=cache_dir
        )
        print(f"fetched {name}@{revision}: {out[name]} ({os.path.getsize(out[name])} bytes)")
    return out


# --------------------------------------------------------------------------
# rendering helpers
# --------------------------------------------------------------------------


def _render_value(v):
    if isinstance(v, str):
        return v
    if isinstance(v, bool):
        return "true" if v else "false"
    if v is None:
        return "null"
    if isinstance(v, (int, float)):
        return repr(v) if isinstance(v, float) else str(v)
    return json.dumps(v, ensure_ascii=False)


def render_tool_call(name: str, arguments: dict) -> str:
    """LFM3 native tool-call serialisation."""
    body = [f"<tool_call>\n<function={name}>\n"]
    for k, v in (arguments or {}).items():
        body.append(f"<parameter={k}>\n{_render_value(v)}\n</parameter>\n")
    body.append("</function>\n</tool_call>")
    return "".join(body)


def render_tool_calls(calls) -> str:
    return "\n".join(render_tool_call(c.get("name"), c.get("arguments") or {}) for c in calls)


_TAG_CALL = re.compile(r"<tool_call>(.*?)</tool_call>", re.DOTALL)
_FN = re.compile(r"<function=([^>\s]+)>(.*?)</function>", re.DOTALL)
_PARAM = re.compile(r"<parameter=([^>\s]+)>(.*?)</parameter>", re.DOTALL)


def parse_calls_any(text: str):
    """Parse either the JSON or the XML tool-call form into [{'name','arguments'}]."""
    calls = []
    for block in _TAG_CALL.findall(text or ""):
        fn = _FN.search(block)
        if fn:
            args = {}
            for k, v in _PARAM.findall(fn.group(2)):
                v = v.strip()
                try:
                    args[k.strip()] = json.loads(v)
                except Exception:
                    args[k.strip()] = v
            calls.append({"name": fn.group(1).strip(), "arguments": args})
            continue
        try:
            obj = json.loads(block.strip())
        except Exception:
            continue
        if isinstance(obj, dict) and obj.get("name"):
            a = obj.get("arguments", {})
            if isinstance(a, str):
                try:
                    a = json.loads(a)
                except Exception:
                    a = {"_raw": a}
            calls.append({"name": obj["name"], "arguments": a if isinstance(a, dict) else {}})
    return calls


def _type_ok(spec, value):
    t = spec.get("type")
    if t == "string":
        return isinstance(value, str)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if t == "boolean":
        return isinstance(value, bool)
    if t == "array":
        return isinstance(value, list)
    if t == "object":
        return isinstance(value, dict)
    return True


def validate_call(tools_by_name, call) -> list[str]:
    """Return a list of validation problems (empty means valid)."""
    problems = []
    name = call.get("name")
    if name not in tools_by_name:
        return [f"unknown tool {name}"]
    spec = tools_by_name[name]
    fn = spec.get("function") if isinstance(spec.get("function"), dict) else spec
    params = fn.get("parameters") or {}
    props = params.get("properties", {}) if isinstance(params, dict) else {}
    args = call.get("arguments") or {}
    if not isinstance(args, dict):
        return ["arguments not an object"]
    for req in params.get("required", []) if isinstance(params, dict) else []:
        if req not in args:
            problems.append(f"missing {req}")
    for k, v in args.items():
        if k in props and not _type_ok(props[k], v):
            problems.append(f"bad type {k}")
    return problems


# --------------------------------------------------------------------------
# tool canonicalisation
# --------------------------------------------------------------------------

_TYPE_ALIASES = {
    "str": "string",
    "string": "string",
    "int": "integer",
    "integer": "integer",
    "float": "number",
    "number": "number",
    "bool": "boolean",
    "boolean": "boolean",
    "dict": "object",
    "object": "object",
    "list": "array",
    "array": "array",
}


def _normalise_property(spec):
    if not isinstance(spec, dict):
        return {"type": "string"}
    out = dict(spec)
    t = out.get("type")
    if isinstance(t, str):
        head = t.split(",")[0].strip().lower()
        out["type"] = _TYPE_ALIASES.get(head, head)
    return out


def _upgrade_parameters(params):
    """Return JSON-Schema parameters from either the xLAM or OpenAI shape.

    xLAM writes ``{"city": {"type": "str", "description": ...}}``: a map of
    property name to property spec, with no ``type: object`` wrapper and no
    ``required`` list. A property with no ``default`` is treated as required.
    """
    if not isinstance(params, dict):
        return {"type": "object", "properties": {}}
    if isinstance(params.get("properties"), dict):
        out = dict(params)
        out.setdefault("type", "object")
        out["properties"] = {k: _normalise_property(v) for k, v in params["properties"].items()}
        return out
    props, required = {}, []
    for name, spec in params.items():
        if not isinstance(spec, dict):
            continue
        props[name] = _normalise_property({k: v for k, v in spec.items() if k != "default"})
        if "default" not in spec:
            required.append(name)
    out = {"type": "object", "properties": props}
    if required:
        out["required"] = required
    return out


def canonicalise_tools(tools):
    """Convert flat or wrapped tool records into one canonical OpenAI list.

    Duplicate names are removed (first wins) because the validator and the
    prompt renderer both key tools by name; keeping two entries with the same
    name makes validation ambiguous.
    """
    out, seen = [], set()
    for t in tools or []:
        if not isinstance(t, dict):
            continue
        fn = t.get("function") if isinstance(t.get("function"), dict) else t
        name = fn.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        name = name.strip()
        if name in seen:
            continue
        seen.add(name)
        entry = {
            "type": "function",
            "function": {
                "name": name,
                "description": fn.get("description") or "",
                "parameters": _upgrade_parameters(fn.get("parameters") or {}),
            },
        }
        out.append(entry)
    return out


def tool_name(t):
    fn = t.get("function") if isinstance(t.get("function"), dict) else t
    return fn.get("name")


def tools_by_name(tools):
    return {tool_name(t): t for t in tools if tool_name(t)}


# --------------------------------------------------------------------------
# source normalisers
# --------------------------------------------------------------------------


def _dedupe_key(rec) -> str:
    user = next((m["content"] for m in rec["messages"] if m["role"] == "user"), "")
    tools = ",".join(sorted(tool_name(t) for t in rec["tools"] if tool_name(t)))
    return hashlib.sha256((user.strip() + "|" + tools).encode()).hexdigest()


def validate_conversation(msgs, require_final_call=True):
    """Return reason codes for a training conversation that cannot be used.

    The final turn must be a non-empty assistant message. When
    ``require_final_call`` is set it must also contain a rendered tool call,
    since the whole benchmark format is tool calling; a plain-text target would
    teach the model to answer outside the protocol.
    """
    if not msgs:
        return ["empty"]
    roles = [m.get("role") for m in msgs]
    if roles[0] != "user":
        return ["first_not_user"]
    last = msgs[-1]
    if last.get("role") != "assistant":
        return ["ends_with_tool" if last.get("role") == "tool" else "last_not_assistant"]
    if not (last.get("content") or "").strip():
        return ["empty_target"]
    if require_final_call and "<tool_call>" not in last.get("content", ""):
        return ["target_without_call"]
    saw_assistant = False
    for msg in msgs:
        role = msg.get("role")
        if role == "user":
            saw_assistant = False
        elif role == "assistant":
            saw_assistant = True
        elif role == "tool" and not saw_assistant:
            return ["orphan_tool"]
    if any(m.get("role") == "user" and not (m.get("content") or "").strip() for m in msgs):
        return ["empty_user"]
    return []


def normalise_xlam(path, limit=None, rng=None):
    """xLAM: single-turn, flat tool list, expected calls, no observations."""
    raw = json.load(open(path, encoding="utf-8"))
    rng = rng or random.Random(0)
    if limit and len(raw) > limit:
        raw = rng.sample(raw, limit)
    out, stats = [], Counter()
    stats["source_rows"] = len(raw)
    for row in raw:
        try:
            tools = json.loads(row["tools"]) if isinstance(row.get("tools"), str) else row.get("tools")
            answers = json.loads(row["answers"]) if isinstance(row.get("answers"), str) else row.get("answers")
            query = row.get("query") or ""
        except Exception:
            stats["dropped_malformed"] += 1
            continue
        if not tools or not answers or not query:
            stats["dropped_empty"] += 1
            continue
        tools = canonicalise_tools(tools)
        if not tools:
            stats["dropped_no_tools"] += 1
            continue
        calls = [{"name": a.get("name"), "arguments": a.get("arguments") or {}} for a in answers if isinstance(a, dict)]
        if not calls:
            stats["dropped_no_calls"] += 1
            continue
        by_name = tools_by_name(tools)
        problems = [p for c in calls for p in validate_call(by_name, c)]
        if problems:
            stats["dropped_invalid_args"] += 1
            continue
        if len(calls) > 4:
            stats["dropped_shape"] += 1
            continue
        tools = tools + [FINISH_TOOL, ASK_USER_TOOL]
        out.append({
            "source": "xlam",
            "tools": tools,
            "messages": [
                {"role": "system", "content": TRAIN_SYSTEM_PROMPT},
                {"role": "user", "content": query},
                {"role": "assistant", "content": render_tool_calls(calls)},
            ],
            "meta": {"n_tools": len(tools), "n_calls": len(calls)},
        })
        stats["kept"] += 1
    return out, stats


def normalise_hermes(path, limit=None, rng=None):
    """Hermes FC: multi-turn with real observations and a closing text answer."""
    raw = json.load(open(path, encoding="utf-8"))
    rng = rng or random.Random(0)
    if limit and len(raw) > limit:
        raw = rng.sample(raw, limit)
    out, stats = [], Counter()
    stats["source_rows"] = len(raw)
    for row in raw:
        try:
            tools = json.loads(row["tools"]) if isinstance(row.get("tools"), str) else row.get("tools")
        except Exception:
            stats["dropped_malformed_tools"] += 1
            continue
        tools = canonicalise_tools(tools or [])
        if not tools:
            stats["dropped_no_tools"] += 1
            continue
        conv = row.get("conversations") or []
        # strip the dataset's own system turn, we use ours
        conv = [c for c in conv if c.get("from") != "system"]
        msgs, n_calls, n_obs = [], 0, 0
        for c in conv:
            frm, val = c.get("from"), (c.get("value") or "").strip()
            if frm == "human":
                msgs.append({"role": "user", "content": val})
            elif frm == "gpt":
                calls = parse_calls_any(val)
                if calls:
                    n_calls += len(calls)
                    msgs.append({"role": "assistant", "content": render_tool_calls(calls)})
                else:
                    if n_calls and msgs and msgs[-1]["role"] == "tool":
                        # closing answer after observations -> teach completion detection
                        msgs.append({"role": "assistant", "content": render_tool_call("finish", {"summary": val[:400]})})
                    else:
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
        # a refusal / no-call answer is a useful negative example only if it is the last turn
        if n_calls == 0 and len(msgs) > 2:
            stats["dropped_no_calls_midconv"] += 1
            continue
        by_name = tools_by_name(tools)
        bad = False
        for m in msgs:
            if m["role"] == "assistant":
                for c in parse_calls_any(m["content"]):
                    if c["name"] in ("finish", "ask_user"):
                        continue
                    if validate_call(by_name, c):
                        bad = True
        if bad:
            stats["dropped_invalid_args"] += 1
            continue
        reasons = validate_conversation(msgs)
        if reasons:
            stats["dropped_" + reasons[0]] += 1
            continue
        tools = tools + [FINISH_TOOL, ASK_USER_TOOL]
        out.append({
            "source": "hermes_func_calling",
            "tools": tools,
            "messages": [{"role": "system", "content": TRAIN_SYSTEM_PROMPT}] + msgs,
            "meta": {"n_calls": n_calls, "n_observations": n_obs},
        })
        stats["kept"] += 1
    return out, stats


# --------------------------------------------------------------------------
# assembled dataset
# --------------------------------------------------------------------------


def build_dataset(sources, xlam_limit=2600, hermes_limit=None, seed=7):
    rng = random.Random(seed)
    records, stats = [], {}
    if "xlam" in sources:
        recs, st = normalise_xlam(sources["xlam"], limit=xlam_limit, rng=rng)
        records += recs
        stats["xlam"] = dict(st)
    if "hermes" in sources:
        recs, st = normalise_hermes(sources["hermes"], limit=hermes_limit, rng=rng)
        records += recs
        stats["hermes"] = dict(st)
    stats["records_before_dedupe"] = len(records)

    # global de-duplication
    seen, deduped = set(), []
    for r in records:
        k = _dedupe_key(r)
        if k in seen:
            continue
        seen.add(k)
        deduped.append(r)
    stats["duplicates_removed"] = len(records) - len(deduped)

    # last line of defence: a record that somehow ends in a tool observation
    # would train the model to generate that observation as its own answer.
    clean, rejected = [], []
    for r in deduped:
        reasons = validate_conversation([m for m in r["messages"] if m["role"] != "system"])
        if reasons:
            rejected.append({"source": r.get("source"), "reason": reasons[0]})
            continue
        clean.append(r)
    stats["target_integrity_rejected"] = len(rejected)
    if rejected:
        stats["target_integrity_reasons"] = dict(Counter(x["reason"] for x in rejected))
    deduped = clean

    # deterministic split, stratified by source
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


def to_prompt_completion(rec, tokenizer, max_prompt_tokens=2560, max_completion_tokens=512):
    """Render one record into a masked (input_ids, labels) pair using the model's own template."""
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


def prepare_tokenised(records, tokenizer, **kw):
    out, stats = [], Counter()
    for r in records:
        ex, why = to_prompt_completion(r, tokenizer, **kw)
        stats[why] += 1
        if ex:
            out.append(ex)
    return out, stats


# --------------------------------------------------------------------------
# leakage control
# --------------------------------------------------------------------------


def _bench_texts(bench_root):
    bench_texts, missing = [], []
    for kind in ("planner", "specialist"):
        path = os.path.join(bench_root, "bench", kind, "cases.json")
        if not os.path.exists(path):
            missing.append(path)
            continue
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        for case in doc.get("cases", []):
            if case.get("input"):
                bench_texts.append((f"{case['id']}:input", case["input"]))
            for i, t in enumerate(case.get("turns", []) or []):
                if t.get("user"):
                    bench_texts.append((f"{case['id']}:turn{i}", t["user"]))
            for i, m in enumerate(case.get("context", []) or []):
                if m.get("role") == "user":
                    bench_texts.append((f"{case['id']}:ctx{i}", m["content"]))
    return bench_texts, missing


def check_bench_overlap(records, bench_root=None, ngram=6, threshold=0.6):
    """Lexical leakage check between all training text and the held-out bench.

    Every role is inspected: a leaked benchmark prompt can arrive as a user
    message, an assistant target, a tool observation, or inside a tool schema.
    The result is fail-closed: missing or empty benchmark data is an error, not
    a silent pass. Use :func:`assert_no_leakage` to enforce it.
    """
    bench_root = bench_root or os.environ.get("SMF_BENCH_ROOT")
    result = {
        "ok": False,
        "error": None,
        "bench_root": bench_root,
        "bench_prompts_checked": 0,
        "train_texts_checked": 0,
        "train_ngrams": 0,
        "threshold": threshold,
        "n_over_threshold": 0,
        "n_exact": 0,
        "findings": [],
    }
    if not bench_root:
        result["error"] = "bench_root_unset"
        return result
    if not os.path.isdir(bench_root):
        result["error"] = f"bench_root_missing: {bench_root}"
        return result
    bench_texts, missing = _bench_texts(bench_root)
    if not bench_texts:
        result["error"] = f"bench_empty: {', '.join(missing) or bench_root}"
        return result
    result["bench_prompts_checked"] = len(bench_texts)

    def normalise(text):
        return " ".join(re.findall(r"[a-z0-9]+", text.lower()))

    def grams(text):
        words = normalise(text).split()
        return {" ".join(words[i:i + ngram]) for i in range(max(0, len(words) - ngram + 1))}

    corpora = {"user": [], "assistant": [], "tool": [], "tools": []}
    for r in records:
        for m in r.get("messages", []):
            role = m.get("role")
            if role in corpora:
                corpora[role].append(m.get("content") or "")
        corpora["tools"].append(json.dumps(r.get("tools") or [], ensure_ascii=False, sort_keys=True))

    train_grams = set()
    train_blob_parts = []
    for role, texts in corpora.items():
        for text in texts:
            if not text:
                continue
            train_grams |= grams(text)
            train_blob_parts.append((role, normalise(text)))
    result["train_texts_checked"] = sum(1 for texts in corpora.values() for t in texts if t)
    result["train_ngrams"] = len(train_grams)

    findings = []
    for name, text in bench_texts:
        norm = normalise(text)
        g = grams(text)
        overlap = len(g & train_grams) / len(g) if g else 0.0
        exact = len(norm.split()) >= 3 and any(norm in blob for _role, blob in train_blob_parts if blob)
        if overlap >= threshold or exact:
            role = next((r for r, blob in train_blob_parts if norm and norm in blob), "ngram")
            findings.append({
                "bench_item": name,
                "role": role,
                "overlap": round(overlap, 3),
                "exact": bool(exact),
                "text": text[:200],
            })
    findings.sort(key=lambda x: (-int(x["exact"]), -x["overlap"]))
    result["n_over_threshold"] = len(findings)
    result["n_exact"] = sum(1 for f in findings if f["exact"])
    result["findings"] = findings[:20]
    result["ok"] = not findings
    return result


def assert_no_leakage(result):
    """Validate and enforce a leakage result; raise :class:`LeakageError` on any doubt."""
    if not isinstance(result, dict):
        raise LeakageError(f"malformed leakage result: {type(result).__name__}")
    required = {"ok", "error", "n_over_threshold", "threshold", "bench_prompts_checked", "findings"}
    missing = sorted(required - set(result))
    if missing:
        raise LeakageError(f"malformed leakage result, missing keys: {missing}")
    if result.get("error"):
        raise LeakageError(f"leakage check could not run: {result['error']}")
    if not isinstance(result.get("n_over_threshold"), int) or result["n_over_threshold"] < 0:
        raise LeakageError(f"malformed n_over_threshold: {result.get('n_over_threshold')!r}")
    if not isinstance(result.get("bench_prompts_checked"), int) or result["bench_prompts_checked"] <= 0:
        raise LeakageError("leakage check inspected zero benchmark prompts")
    if not result.get("ok") or result["n_over_threshold"] > 0 or result.get("n_exact", 0) > 0:
        top = "; ".join(
            f"{f.get('bench_item')} ({f.get('role')}, overlap={f.get('overlap')})"
            for f in (result.get("findings") or [])[:5]
        )
        raise LeakageError(
            f"{result['n_over_threshold']} benchmark item(s) overlap training text above "
            f"threshold {result.get('threshold')}: {top}"
        )
    return result


# --------------------------------------------------------------------------
# manifest
# --------------------------------------------------------------------------


def record_hash(rec) -> str:
    """Content hash covering the target, the tool schemas and the transcript."""
    payload = {
        "source": rec.get("source"),
        "tools": rec.get("tools"),
        "messages": rec.get("messages"),
        "meta": rec.get("meta") or {},
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def _split_hash(rows):
    h = hashlib.sha256()
    for r in rows:
        h.update(record_hash(r).encode())
    return h.hexdigest()


def manifest(train, val, stats, sources_meta, seed=7, token_stats=None, extra=None):
    doc = {
        "n_train": len(train),
        "n_val": len(val),
        "n_records": len(train) + len(val),
        "source_counts_train": dict(Counter(r["source"] for r in train)),
        "source_counts_val": dict(Counter(r["source"] for r in val)),
        "source_counts_all": dict(Counter(r["source"] for r in list(train) + list(val))),
        "split_hash_train": _split_hash(train),
        "split_hash_val": _split_hash(val),
        "hash_algorithm": "sha256 over canonical JSON of every record (source, tools, messages including the assistant target, meta)",
        "prep_stats": stats,
        "sources": sources_meta,
        "seed": seed,
        "token_stats": token_stats or {},
        "transformations": [
            "flat and OpenAI-wrapped tools canonicalised to {type: function, function: {...}}",
            "xLAM flat parameter maps converted to JSON Schema with required = no default",
            "assistant tool calls re-rendered into LFM3 native XML <tool_call><function=...> form",
            "finish and ask_user appended to every tool list",
            "trailing assistant answer after a tool result re-rendered as a finish call",
            "records with schema-invalid tool arguments dropped",
            "records whose final turn is not a tool-calling assistant dropped",
            "conversation-level de-duplication on (user text, tool-name set)",
            "prompt tokens masked with -100; loss on completion only",
        ],
    }
    if extra:
        doc.update(extra)
    return doc
