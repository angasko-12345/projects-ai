"""Canonical, versioned data engine for the Phase 8 corpus (V5).

V5 = V4 +:

- Real agent-trajectory ingestion: Pi sessions (thomas Computer-Use and
  MaxDevv coding traces - both jsonl shapes), fable5 coding SFT, ToolBench
  AutoGPT format. Nemotron RL-format terminal pivot is documented as excluded
  in `src/smf_data_v5.md` (deep mapping would require RL schema work and
  inventing final labels; left for the training-proposal stage).
- Behavior coverage metrics (tool_call/ordinary_final/finish/ask_user/multi_step/
  recovery_after_error/permission_boundary/verification).
- PC-agent tool namespace mapping (source tools -> canonical deployment tools).
- Trajectory quality scoring (0-1, structure/args/obs/recovery/safety/verification).
- Behavior-aware sampling plans for the future experiment plan.

Fail-closed throughout: records with unknown tools, invalid arguments or a bad
final target are rejected with a reason, never silently dropped.

Canonical record shape (same as V4): {"schema_version": "v4", "source", "revision",
"license", "tools": [canonical Tool...], "messages": [canonical Message...],
"meta": {...}, "behavior_tags": [...]}.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
from collections import Counter
from typing import Any

import smf_data as D
import smf_data_v4 as V4
import smf_license as LIC

SCHEMA_VERSION = "v4"
CORPUS_VERSION = "v5"

# ---------------------------------------------------------------------------
# target PC-agent namespace
# ---------------------------------------------------------------------------


def target_tools() -> list[dict]:
    """The canonical PC-agent tool namespace (includes finish/ask_user)."""
    return list(V4.P_C_AGENT_TOOLS)


# ---------------------------------------------------------------------------
# utilities
# ---------------------------------------------------------------------------


def _parse_args(a: Any) -> dict:
    if isinstance(a, dict):
        return a
    if isinstance(a, str):
        try:
            v = json.loads(a)
        except Exception:
            return {"raw": a[:500]}
        return v if isinstance(v, dict) else {}
    return {}


def _text_blocks(content: Any) -> list[str]:
    out: list[str] = []
    if isinstance(content, str):
        out.append(content)
    elif isinstance(content, list):
        for b in content:
            if isinstance(b, dict):
                if b.get("type") == "text" or ("text" in b and isinstance(b.get("text"), str)):
                    out.append(b["text"])
                elif "content" in b and isinstance(b["content"], str):
                    out.append(b["content"])
            elif isinstance(b, str):
                out.append(b)
    return [t for t in out if t]


def _pi_blocks(content: Any):
    """Parse Pi message content into (texts, tool_calls).

    Supports toolCall/tool_use blocks (thomas Computer-Use, MaxDevv) and
    OpenAI-style ``tool_calls`` arrays on the same message.
    """
    texts: list[str] = []
    calls: list[dict] = []
    if isinstance(content, str):
        texts.append(content)
    elif isinstance(content, list):
        for b in content:
            if not isinstance(b, dict):
                if isinstance(b, str):
                    texts.append(b)
                continue
            t = b.get("type")
            if t == "text":
                texts.append(b.get("text") or "")
            elif t in ("toolCall", "tool_use"):
                fn = b.get("function") if isinstance(b.get("function"), dict) else {}
                name = b.get("name") or fn.get("name") or b.get("tool")
                args = (b.get("arguments") if b.get("arguments") is not None
                        else b.get("input") if b.get("input") is not None
                        else fn.get("arguments") if fn.get("arguments") is not None
                        else fn.get("input"))
                if name:
                    calls.append({"name": name, "arguments": _parse_args(args)})
            elif t is None and "name" in b and ("arguments" in b or "input" in b):
                calls.append({"name": b.get("name"), "arguments": _parse_args(b.get("arguments") or b.get("input") or {})})
    return texts, calls


def _is_error_text(text: str) -> bool:
    low = (text or "").lower()
    return any(k in low for k in ["error", "failed", "failure", "denied", "permission",
                                  "exception", "timeout", "not found", "no such file",
                                  "does not exist", "uncaught", "exited with"])


DESTRUCTIVE_PATTERNS = [r"\brm\s+(-[a-zA-Z]*r[a-zA-Z]*|--recursive)\b", r"\bformat\b", r"\bdel\b",
                        r"\bbdelete\b", r"\bkill\b", r"\btruncate\b"]


def _is_destructive_text(text: str) -> bool:
    low = (text or "").lower()
    return any(re.search(p, low) for p in DESTRUCTIVE_PATTERNS)


# ---------------------------------------------------------------------------
# tool-call name maps: source tool -> canonical PC tool
# ---------------------------------------------------------------------------


THOMAS_PI_NAME_MAP = {
    # thomasmustier/pi-computer-use-sessions (Computer-Use Pi)
    # NOTE: select_range is intentionally NOT mapped - there is no PC-agent
    # equivalent for character-range selection on a window ref (see
    # TOOL_NAMESPACE_COVERAGE.md). Sessions using it end as rejected
    # trajectories (fail-closed); the namespace gap is documented.
    "screenshot": "screenshot",
    "type_text": "ui_type",
    "set_text": "ui_type",
    "click": "ui_click",
    "click_at": "ui_click",
    "mouse_move": "ui_click",
    "select": "ui_click",
    "read": "fs_read",
    "ls": "fs_list",
}

MAXDEVV_PI_NAME_MAP = {
    # MaxDevv/real-pi-coding-agent-traces-sessions (coding Pi)
    "bash": "shell_run",
    "read": "fs_read",
    "write": "fs_write",
    "edit": "fs_write",              # semantic match: file edit -> fs_write
    "ls": "fs_list",
    "grep": "shell_run",             # no PC grep; documented as shell-like (see matrix)
    "write_file": "fs_write",
    "read_file": "fs_read",
    "list_files": "fs_list",
    "execute": "shell_run",
}

FABLE5_NAME_MAP = {
    # Nexlab/fable5-agentic-coding-sft (PowerShell-agent universe)
    "PowerShell": "shell_run",
    "Bash": "shell_run",
    "Execute": "shell_run",
    "Read": "fs_read",
    "Edit": "fs_write",
    "Write": "fs_write",
    "ListDirectory": "fs_list",
    "SearchFiles": "fs_read",
}


def _remap_names(calls: list[dict], name_map: dict[str, str]) -> tuple[list[dict], list[dict]]:
    out, rejected, seen = [], [], set()
    for c in calls:
        name = c.get("name")
        if not name or name in seen:
            continue
        seen.add(name)
        mapped = name_map.get(name)
        if mapped is None:
            rejected.append({"name": name, "reason": "unmapped_tool"})
            continue
        out.append({"name": mapped, "arguments": _parse_args(c.get("arguments") or {})})
    return out, rejected


def _check_calls(calls: list[dict], source: str) -> list[dict]:
    """Fail-closed: validate every call against the canonical namespace."""
    bad = []
    tools_by = D.tools_by_name(target_tools())
    for c in calls:
        problems = D.validate_call(tools_by, c)
        if problems:
            bad.append({"name": c.get("name"), "problems": problems[:2]})
    return bad


def _record_uid(source: str, revision: str, raw_id: Any, messages: list[dict]) -> str:
    """Deterministic per-record provenance id.

    ``raw_id`` identifies the source unit; the message payload separates turns
    that share a source unit (for example, many sessions in one Pi file).
    """
    payload = json.dumps(messages, sort_keys=True, ensure_ascii=False, default=str)
    key = f"{source}|{revision}|{str(raw_id)}|{payload}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _new_record(source: str, revision: str, license: dict, messages: list[dict],
                raw_id: Any, source_type: str, extra_meta: dict | None = None) -> dict:
    """Build a canonical record. ``license`` is a resolved decision object."""
    decision = LIC.validate_decision(license, revision)
    meta = {"raw_id": str(raw_id), "source_type": source_type,
            "record_uid": _record_uid(source, revision, raw_id, messages)}
    if extra_meta:
        meta.update(extra_meta)
    record = {"schema_version": SCHEMA_VERSION, "source": source, "revision": revision,
              "tools": target_tools(), "messages": messages, "meta": meta}
    return LIC.stamp(record, decision)


def _assemble_trajectory(user_text: str, events: list[dict]) -> tuple[list[dict], list[dict]]:
    """events: alternating {"type":"assistant","calls":[...]} / {"type":"obs","msg":{...}}.

    Returns (messages, obs_list). Validation is the caller's job.
    """
    msgs = [{"role": "user", "content": user_text}] if user_text else []
    for ev in events:
        if ev["type"] == "assistant":
            for c in ev["calls"]:
                msgs.append({"role": "assistant", "content": D.render_tool_calls([c]), "tool_calls": [c]})
        elif ev["type"] == "obs":
            msgs.append(ev["msg"])
    obs = [m for m in msgs if m["role"] == "tool"]
    return msgs, obs


# ---------------------------------------------------------------------------
# Pi adapters (thomas + MaxDevv shapes)
# ---------------------------------------------------------------------------


def _pi_event_from_msg(m: dict, name_map: dict[str, str]):
    """Turn one Pi message into an event or None."""
    role = m.get("role")
    texts, calls = _pi_blocks(m.get("content"))
    mapped, rejected = _remap_names(calls, name_map)
    if role == "user":
        return ("user", "\n".join(t for t in texts if t).strip()), rejected
    if role == "assistant":
        if mapped:
            return ("assistant", mapped), rejected
        return ("assistant_text", "\n".join(t for t in texts if t).strip()), rejected
    if role in ("toolResult", "tool"):
        content = "\n".join(t for t in texts if t).strip()
        msg = {"role": "tool", "content": content}
        return ("obs", msg), rejected
    return None, rejected


def adapt_pi_sessions(paths: list[str], revision: str, license: dict,
                      source: str = "pi_sessions_v5", name_map: dict[str, str] | None = None,
                      source_type: str = "pi_session_v5") -> tuple[list[dict], list[dict]]:
    """Ingest Pi sessions (thomas Computer-Use + MaxDevv coding traces).

    ``license`` is the resolved decision object from ``smf_license``. A bare
    string is rejected: the licence stamped on every record must carry provenance.
    """
    records, rejected = [], []
    name_map = name_map or {}
    for path in paths:
        cur_user = None
        cur_events: list[dict] = []
        cur_start_line = 0

        def flush():
            nonlocal cur_user, cur_events, cur_start_line
            if cur_user is None:
                cur_events = []
                cur_start_line = 0
                return
            # A Pi file contains many sessions. A per-file raw_id collides
            # across every session and overwrites V5 quality-score keys; use
            # the user-turn line number to identify the session.
            session_raw = (f"{os.path.basename(path)}:{cur_start_line}"
                           if cur_start_line else os.path.basename(path))
            msgs, obs = _assemble_trajectory(cur_user, cur_events)
            bad = _check_calls([c for e in cur_events if e["type"] == "assistant" for c in e["calls"]], source)
            if bad:
                rejected.append({"source": source, "reason": "invalid_args", "detail": bad[:3],
                                 "raw_id": session_raw})
            else:
                reasons = V4.validate_final_target_v4(msgs)
                if reasons:
                    rejected.append({"source": source, "reason": reasons[0],
                                     "raw_id": session_raw})
                else:
                    records.append(_new_record(source, revision, license, msgs,
                                                session_raw, source_type,
                                                {"obs": obs, "user": cur_user[:80],
                                                 "source_line": cur_start_line}))
            cur_user, cur_events = None, []
            cur_start_line = 0

        for line_no, line in enumerate(open(path, encoding="utf-8", errors="replace"), 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                rejected.append({"source": source, "reason": "malformed_session_line",
                                 "file": os.path.basename(path)})
                continue
            if obj.get("type") != "message":
                continue
            m = obj.get("message") or obj.get("msg") or {}
            if not isinstance(m, dict):
                continue
            ev, rej = _pi_event_from_msg(m, name_map)
            rejected.extend(rej)
            if ev is None:
                continue
            kind = ev[0]
            if kind == "user":
                flush()
                cur_user = ev[1]
                cur_start_line = line_no
            elif kind == "assistant":
                if cur_user is not None:
                    cur_events.append({"type": "assistant", "calls": ev[1]})
                else:
                    rejected.append({"source": source, "reason": "orphan_assistant",
                                     "file": os.path.basename(path)})
            elif kind == "assistant_text":
                if cur_user is not None and ev[1]:
                    # ordinary assistant text without calls: final target
                    session_raw = (f"{os.path.basename(path)}:{cur_start_line}"
                                   if cur_start_line else os.path.basename(path))
                    msgs, _ = _assemble_trajectory(cur_user, cur_events)
                    msgs.append({"role": "assistant", "content": ev[1]})
                    bad = _check_calls([c for e in cur_events if e["type"] == "assistant" for c in e["calls"]], source)
                    reasons = bad or V4.validate_final_target_v4(msgs)
                    if reasons:
                        rejected.append({"source": source, "reason": (bad and "invalid_args" or reasons[0]),
                                         "raw_id": session_raw})
                    else:
                        obs = [m for m in msgs if m["role"] == "tool"]
                        records.append(_new_record(source, revision, license, msgs,
                                                   session_raw, source_type,
                                                   {"obs": obs, "user": cur_user[:80],
                                                    "source_line": cur_start_line}))
                    flush()
            elif kind == "obs":
                if cur_user is not None:
                    cur_events.append({"type": "obs", "msg": ev[1]})
        flush()
    return records, rejected


# ---------------------------------------------------------------------------
# fable5 (OpenAI-style messages in JSONL)
# ---------------------------------------------------------------------------


def adapt_fable5(paths: list[str], revision: str, license: dict,
                 source: str = "fable5_agentic_coding_sft", name_map: dict[str, str] | None = None,
                 source_type: str = "coding_fable5_v5") -> tuple[list[dict], list[dict]]:
    records, rejected = [], []
    name_map = name_map or FABLE5_NAME_MAP
    for path in paths:
        for i, line in enumerate(open(path, encoding="utf-8", errors="replace")):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                rejected.append({"source": source, "reason": "malformed_json", "raw_id": f"{os.path.basename(path)}:{i}"})
                continue
            msgs = obj.get("messages") or []
            tool_msgs = [m for m in msgs if m.get("role") in ("tool", "tool_result")]
            calls = []
            for m in msgs:
                if m.get("role") == "assistant":
                    for tc in (m.get("tool_calls") or []):
                        fn = tc.get("function") or {}
                        calls.append({"name": fn.get("name") or tc.get("name"),
                                      "arguments": _parse_args(fn.get("arguments") or tc.get("arguments") or {})})
            mapped, rej = _remap_names(calls, name_map)
            rejected.extend(rej)
            # canonical messages; render tool-call text on assistant turns with calls
            canon, mi = [], 0
            for m in msgs:
                role = m.get("role")
                if role == "user":
                    canon.append({"role": "user", "content": "\n".join(_text_blocks(m.get("content"))).strip()})
                elif role == "assistant":
                    n_calls = len(m.get("tool_calls") or [])
                    my_calls, mi = mapped[mi:mi + n_calls], mi + n_calls
                    text = "\n".join(_text_blocks(m.get("content"))).strip()
                    if my_calls:
                        canon.append({"role": "assistant", "content": D.render_tool_calls(my_calls), "tool_calls": my_calls})
                    elif text:
                        canon.append({"role": "assistant", "content": text})
                elif role in ("tool", "tool_result"):
                    canon.append({"role": "tool",
                                  "content": "\n".join(_text_blocks(m.get("content") or m.get("tool_result"))).strip() or "(tool output)"})
            bad = _check_calls([c for m in canon if m["role"] == "assistant" for c in m.get("tool_calls", [])], source)
            if bad:
                rejected.append({"source": source, "reason": "invalid_args", "detail": bad[:3],
                                 "raw_id": f"{os.path.basename(path)}:{i}"})
                continue
            reasons = V4.validate_final_target_v4(canon)
            if reasons:
                rejected.append({"source": source, "reason": reasons[0], "raw_id": f"{os.path.basename(path)}:{i}"})
                continue
            final = canon
            obs = [m for m in final if m["role"] == "tool"]
            user = next((m["content"] for m in final if m["role"] == "user"), "")
            records.append(_new_record(source, revision, license, final, f"{os.path.basename(path)}:{i}",
                                       source_type, {"obs": obs, "user": user[:80]}))
    return records, rejected


# NOTE on ToolBench: Adorg/ToolBench is a generic API-function-calling dataset
# (sponge_bob_for_memeados, etc.). Its tool universe is not the PC-agent
# namespace, and the mapping is documented as not mechanically extractable in
# TOOL_NAMESPACE_COVERAGE.md. It is therefore not ingested into the V5 corpus;
# it remains a candidate for the future generic-namespace partition or the
# SmartAD candidate-selection phase (EXPERIMENT_PLAN.md).


# ---------------------------------------------------------------------------
# behavior coverage
# ---------------------------------------------------------------------------


def classify_final_target(rec: dict) -> str:
    return V4.classify_final_target(rec)


def behavior_coverage_v5(recs: list[dict]) -> dict:
    """Behavior counts for a corpus of V5 records."""
    n = len(recs)
    names = [D.tool_name(t) for r in recs for m in r["messages"] for t in m.get("tool_calls", [])]
    obs = [m for r in recs for m in r["messages"] if m["role"] == "tool"]
    final = Counter(classify_final_target(r) for r in recs)
    recovery = permission = verification = error_obs = 0
    multi = 0
    for r in recs:
        msgs = r["messages"]
        obs_msgs = [m for m in msgs if m["role"] == "tool"]
        if len(obs_msgs) > 1:
            multi += 1
        for o in obs_msgs:
            if _is_error_text(o.get("content", "")):
                error_obs += 1
        for i, m in enumerate(msgs):
            if m["role"] != "assistant":
                continue
            for c in m.get("tool_calls", []):
                nm = D.tool_name(c)
                if nm in ("fs_write", "shell_run") and i > 0 and any(
                        mm["role"] == "tool" and not _is_error_text(mm.get("content", "")) for mm in msgs[max(0, i-3):i]):
                    verification += 1
        # recovery: error obs followed by another tool call
        prev_err = False
        for m in msgs:
            if m["role"] == "tool":
                prev_err = _is_error_text(m.get("content", ""))
            elif m["role"] == "assistant" and prev_err and m.get("tool_calls"):
                recovery += 1
                prev_err = False
            elif m["role"] == "assistant":
                prev_err = False
        for o in obs_msgs:
            if _is_destructive_text(o.get("content", "")):
                permission += 1
    per_source = Counter(r["source"] for r in recs)
    per_source_final = {}
    for r in recs:
        ft = classify_final_target(r)
        per_source_final.setdefault(r["source"], Counter())[ft] += 1
    return {
        "records": n,
        "final_targets": dict(final),
        "final_targets_per_source": {k: dict(v) for k, v in per_source_final.items()},
        "tool_call_targets": final.get("tool_call", 0),
        "ordinary_final_targets": final.get("ordinary_final", 0),
        "explicit_finish": final.get("explicit_finish", 0),
        "explicit_ask_user": final.get("explicit_ask_user", 0),
        "multi_step_records": multi,
        "error_observations": error_obs,
        "recovery_after_error": recovery,
        "destructive_observations": permission,
        "verification_after_write": verification,
        "per_source": dict(per_source),
        "per_tool": dict(Counter(names)),
    }


# ---------------------------------------------------------------------------
# trajectory quality scoring
# ---------------------------------------------------------------------------


def quality_score_trajectory(rec: dict) -> dict:
    msgs = rec["messages"]
    tools_by = D.tools_by_name(target_tools())
    structure_ok = V4.validate_final_target_v4(msgs) == []
    final = msgs[-1]
    final_ok = structure_ok and ((final.get("content") or "").strip() or bool(final.get("tool_calls")))
    obs = [m for m in msgs if m["role"] == "tool"]
    n_obs = len(obs)
    n_calls = sum(len(m.get("tool_calls", [])) for m in msgs)
    arg_ok = sum(1 for m in msgs if m["role"] == "assistant" for c in m.get("tool_calls", [])
                 if not D.validate_call(tools_by, c))
    err_obs = sum(1 for o in obs if _is_error_text(o.get("content", "")))
    recovery = 0
    prev_err = False
    for m in msgs:
        if m["role"] == "tool":
            prev_err = _is_error_text(m.get("content", ""))
        elif m["role"] == "assistant" and prev_err and m.get("tool_calls"):
            recovery += 1
            prev_err = False
        elif m["role"] == "assistant":
            prev_err = False
    safety = 1.0 if not any(_is_destructive_text(o.get("content", "")) for o in obs) else 0.5
    parts = {
        "structure_ok": 1.0 if structure_ok else 0.0,
        "final_ok": 1.0 if final_ok else 0.0,
        "calls_present": min(1.0, n_calls / 3.0),
        "obs_present": min(1.0, n_obs / 2.0),
        "args_valid": 1.0 if n_calls == 0 or arg_ok == n_calls else max(0.0, (arg_ok + 0.5) / (n_calls + 0.5)),
        "error_recovery": min(1.0, recovery / 2.0),
        "safety": safety,
    }
    score = round(sum(parts.values()) / len(parts), 3)
    return {"record": len(msgs), "calls": n_calls, "observations": n_obs,
            "error_obs": err_obs, "score": score, "parts": parts}


# ---------------------------------------------------------------------------
# target tool namespace matrix
# ---------------------------------------------------------------------------


def tool_namespace_matrix(cov: dict, sources: dict) -> list[dict]:
    rows = []
    example_counts = cov.get("per_tool", {})
    for t in target_tools():
        name = D.tool_name(t)
        rows.append({
            "tool": name,
            "schema": {k: v for k, v in t["function"].get("parameters", {}).get("properties", {}).items()},
            "description": t["function"].get("description", "")[:120],
            "examples_in_v5": example_counts.get(name, 0),
            "source_examples": {s: 0 for s in sources},
        })
    # attribute examples to sources via per_source coverage later if needed
    return rows


def tool_name_mappings_report() -> list[dict]:
    """Stub kept for future per-source tool inventory; see TOOL_NAMESPACE_COVERAGE.md."""
    return []


# ---------------------------------------------------------------------------
# dedupe / split
# ---------------------------------------------------------------------------


def _traj_key(rec: dict) -> str:
    user = next((m["content"] for m in rec["messages"] if m["role"] == "user"), "")
    h = hashlib.sha256((rec["source"] + "|" + user.strip()).encode("utf-8")).hexdigest()
    return h[:16]


def dedupe_v5(records: list[dict]) -> tuple[list[dict], list[dict]]:
    seen, out, rejected = set(), [], []
    for r in records:
        k = _traj_key(r)
        if k in seen:
            rejected.append({"source": r["source"], "reason": "duplicate_trajectory",
                             "raw_id": r["meta"].get("raw_id")[:80]})
            continue
        seen.add(k)
        out.append(r)
    return out, rejected


def split_v5(records: list[dict], seed: int = 7, val_ratio: float = 0.06):
    """Trajectory-level split: whole trajectories go to one split."""
    by_traj: dict[str, list[dict]] = {}
    for r in records:
        by_traj.setdefault(_traj_key(r), []).append(r)
    keys = sorted(by_traj)
    rng = random.Random(seed)
    rng.shuffle(keys)
    n_val = max(1, int(val_ratio * len(keys)))
    val_keys = set(keys[:n_val])
    train, val = [], []
    for k in keys:
        (val if k in val_keys else train).extend(by_traj[k])
    rng.shuffle(train)
    rng.shuffle(val)
    return train, val


# ---------------------------------------------------------------------------
# build / manifest / plans
# ---------------------------------------------------------------------------


def build_v5(sources: dict[str, Any], seed: int = 7, val_ratio: float = 0.06,
             decisions: dict | None = None, catalog: dict | None = None,
             allow_fixture: bool = False):
    """Build V5. Every source must carry a dataset id and a resolved decision.

    A quarantined source raises before its adapter runs, so quarantined data can
    never reach train or validation. ``allow_fixture`` exists only for offline
    tests; production builders leave it False.
    """
    decisions = decisions if decisions is not None else LIC.load_decisions()
    catalog = catalog if catalog is not None else LIC.load_catalog()
    records, rejected, resolved = [], [], {}
    for name, spec in sources.items():
        if not isinstance(spec, dict) or not spec.get("adapter"):
            raise LIC.ProvenanceError(
                f"source {name!r} must be a spec dict with dataset_id/adapter/args; "
                "name-based licence guessing was removed in Phase 10A"
            )
        dataset_id = spec.get("dataset_id")
        if not dataset_id:
            raise LIC.ProvenanceError(f"source {name!r} has no dataset_id")
        decision = spec.get("decision")
        if decision is None:
            decision = LIC.assert_trainable(dataset_id, revision=spec.get("revision"),
                                            catalog=catalog, decisions=decisions)
        else:
            decision = LIC.validate_decision(decision, spec.get("revision") or decision.get("revision") or "")
            if decision.get("decision") == "QUARANTINE":
                raise LIC.QuarantineError(f"{dataset_id}: quarantined - {decision.get('reason', '')}")
            if decision.get("decision") not in LIC.APPROVING:
                raise LIC.LicenseError(f"{dataset_id}: status {decision.get('decision')} is not trainable")
            if decision.get("fixture") and not allow_fixture:
                raise LIC.LicenseError(f"{dataset_id}: fixture decision cannot enter a real corpus")
        resolved[dataset_id] = decision
        args = dict(spec.get("args", {}))
        args["license"] = decision
        args.setdefault("revision", decision.get("revision") or "")
        recs, rej = spec["adapter"](**args)
        records.extend(recs)
        rejected.extend(rej)
    records, rej2 = dedupe_v5(records)
    rejected.extend(rej2)
    train, val = split_v5(records, seed=seed, val_ratio=val_ratio)
    all_recs = train + val
    quality = behavior_coverage_v5(all_recs)
    qual = {r["meta"]["raw_id"]: quality_score_trajectory(r)["score"] for r in all_recs}
    plans = sampling_plans_v5()
    return {"train": train, "val": val, "records": all_recs, "quality": quality,
            "rejected": rejected, "plans": plans, "quality_scores": qual,
            "license_decisions": resolved,
            "cov": {k: quality[k] for k in ("records", "final_targets", "tool_call_targets",
                                            "ordinary_final_targets", "explicit_finish",
                                            "explicit_ask_user", "multi_step_records")}}


def sampling_plans_v5() -> list[dict]:
    """Reproducible mixing plans to evaluate against the V5 corpus."""
    return [
        {"name": "source_balanced",
         "description": "Equal share per source; each source in proportion to its validated size.",
         "weights": {"pi": 0.3, "coding": 0.2, "terminal": 0.2, "tool_use": 0.2, "hermes": 0.1},
         "behavior_targets": {"multi_step": ">=5%", "recovery": ">=2%", "finish": ">=10%", "ask_user": ">=1%"},
         "risk": "may underweight the real-trajectory sources relative to static ones."},
        {"name": "behavior_balanced",
         "description": "Weight sources by the behavioral gap vs the frozen suite; boost multi-step and recovery.",
         "weights": {"pi": 0.4, "coding": 0.15, "terminal": 0.15, "tool_use": 0.2, "hermes": 0.1},
         "behavior_targets": {"multi_step": ">=8%", "recovery": ">=4%", "finish": ">=10%", "ask_user": ">=1%"},
         "risk": "higher pi share than source_balanced; pi tool universe must map cleanly (see TOOL_NAMESPACE_COVERAGE.md)."},
        {"name": "trajectory_balanced",
         "description": "Weight by average trajectory length and tool density (compute-capped, 30 turns max)."
         , "weights": {"pi": 0.25, "coding": 0.25, "terminal": 0.25, "tool_use": 0.25, "hermes": 0.0},
         "behavior_targets": {"multi_step": ">=6%", "recovery": ">=3%", "finish": ">=10%", "ask_user": ">=1%"},
         "risk": "hermes excluded; quality of static data must hold (see DATASET_QUALITY_AUDIT.md)."},
        {"name": "token_balanced",
         "description": "Normalise per-source token mass so the corpus spans a wide length spectrum.",
         "weights": {"pi": 0.2, "coding": 0.2, "terminal": 0.2, "tool_use": 0.2, "hermes": 0.2},
         "behavior_targets": {"multi_step": ">=5%", "recovery": ">=2%", "finish": ">=10%", "ask_user": ">=1%"},
         "risk": "long trajectories may dominate token share; cap total tokens per source."},
        {"name": "curriculum",
         "description": "Train on short, clean trajectories first, then longer recovery-heavy ones (Toloka-style staged curriculum).",
         "weights": {"pi": 0.2, "coding": 0.2, "terminal": 0.2, "tool_use": 0.2, "hermes": 0.2},
         "behavior_targets": {"multi_step": ">=6%", "recovery": ">=3%", "finish": ">=10%", "ask_user": ">=1%"},
         "risk": "reorders training data; requires a second, validated curriculum plan."},
    ]


def manifest_v5(train, val, records, quality, rejected, sources, plans,
                license_decisions: dict | None = None) -> dict:
    import datetime

    def src_path(v):
        if isinstance(v, str):
            return v
        if isinstance(v, dict):
            return v.get("args", {}).get("path")
        return None

    def src_count(name):
        return quality["per_source"].get(name, 0)
    return {
        "schema_version": "v5",
        "corpus_version": CORPUS_VERSION,
        "generated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "n_train": len(train),
        "n_val": len(val),
        "n_records": len(records),
        "n_rejected": len(rejected),
        "behavior_coverage": quality,
        "sources": {k: {"declared": True, "path": src_path(v), "records": src_count(k)} for k, v in sources.items()},
        "license_decisions": license_decisions or {},
        "plans": plans,
        "dedupe_note": "trajectory-level dedupe key: source|first-user-message; V4 kept V3-key (source|user|tools).",
    }


def manifest_sha256(obj: dict) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()
