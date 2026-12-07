"""Canonical, versioned data engine for the Phase 9 corpus (V6).

V6 = V5 + additional, partitioned, lifecycle-complete real sources:

- `whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces`
  (CC-BY-4.0): Pi-shaped sessions (``messages`` is a JSON string of
  OpenAI-style messages, ``tools`` a JSON string). Ingested via
  ``adapt_whitecircle_openai``.
- `nebius/SWE-rebench-openhands-trajectories` (CC-BY-4.0): OpenHands
  executions. Only ``resolved == 1`` rows are kept and a genuine native
  ``finish`` tool call becomes a canonical ``finish`` record
  (``message`` -> ``summary``). ``think`` and ``task_tracker`` planning
  calls are dropped; ``execute_bash`` maps to ``shell_run``;
  ``str_replace_editor`` maps to ``fs_read`` / ``fs_list`` / ``fs_write``
  when the new full file content can be reconstructed from a full
  ``view``/``create`` plus exact unique replacements.
- `israellaguan/codex-tool-use-trajectories` (MIT): genuine
  ``request_user_input`` clarification segments become canonical
  ``ask_user`` records via ``adapt_codex_ask_user``.
- fable5 (MIT): static tool-use, ingested through V5.

Design rules (see PHASE_9_V6_ADAPTERS_AND_PARTITIONS.md):

- No synthetic ``finish``/``ask_user`` labels: every canonical lifecycle
  call originates from a native source tool call or observation.
- Records carry ``meta.partitions`` for behavioral views and are tagged
  ``train``/``val`` by whole-group, trajectory-level split.
"""
from __future__ import annotations

import collections
import datetime
import hashlib
import inspect
import json
import os
import random
import re
from collections import Counter
from typing import Any

import smf_data as D
import smf_data_v4 as V4
import smf_data_v5 as V5
import smf_license as LIC

SCHEMA_VERSION = "v4"
CORPUS_VERSION = "v6"

WHITECIRCLE_DS = "whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces"
OPENHANDS_DS = "nebius/SWE-rebench-openhands-trajectories"
CODEX_DS = "israellaguan/codex-tool-use-trajectories"

PARTITIONS = [
    "real_trajectories",
    "execution_verified_real",
    "successful_trace",
    "static_tool_use",
    "completion_trajectories",
    "clarification_trajectories",
    "recovery",
    "teacher_generated",
    "preference_data",
]

# ---------------------------------------------------------------------------
# lifecycle-aware final-target classification
# ---------------------------------------------------------------------------

STRONG_COMPLETION_PHRASES = [
    r"\b(all|the) (tests? )?(passed|pass|green)\b",
    r"\btask (is )?(complete|done)\b",
    r"\b(i )?(successfully )?(finished|completed|resolved)\b",
    r"\bno (more|further|remaining) (issues?|errors?|tasks?)\b",
    r"\bthe (final|revised) (state|implementation|version) is in place\b",
    r"\bdone:?\s*$",
    r"\bstatus:.*(success|ok|passed)",
]

AMBIGUOUS_QUESTION_PHRASES = [
    r"\b(do you want me to|should i|would you like me to)\b",
    r"\b(could you|can you) (tell me|give me|provide|share|point out)\b",
    r"\bplease (clarify|confirm|tell me)\b",
    r"\b(any preferences|what (format|language|tool)|which one|which should I)\b",
    r"\b(maybe|perhaps|if you like)\b",
]


def _match_any(text: str, patterns: list[str]) -> bool:
    return any(re.search(p, text or "", re.I) for p in patterns)


def target_tools() -> list[dict]:
    return list(V5.target_tools())


def _final_call_names(rec: dict) -> list[str]:
    """Names of tool calls on the final assistant message only."""
    if not rec["messages"]:
        return []
    final = rec["messages"][-1]
    if final.get("role") != "assistant":
        return []
    return [D.tool_name(c) for c in final.get("tool_calls", [])]


def classify_final_v6(rec: dict) -> str:
    """Classify the final target, without looking back past the final message.

    A genuine ``ask_user`` that is followed by an answer and more assistant text
    is a mid-trajectory clarification, not a terminal ask_user target. Reporting
    it as terminal overstates lifecycle coverage.
    """
    names = _final_call_names(rec)
    if names:
        if len(names) == 1 and names[0] == "finish":
            return "explicit_finish"
        if len(names) == 1 and names[0] == "ask_user":
            return "explicit_ask_user"
        if any(n not in ("finish", "ask_user") for n in names):
            return "tool_call"
        return "mixed_lifecycle"
    v5_cls = V5.classify_final_target(rec)
    if v5_cls in ("explicit_finish", "explicit_ask_user", "tool_call"):
        return v5_cls
    final = rec["messages"][-1]
    text = final.get("content", "") or ""
    if not text.strip():
        return "empty"
    return ("finish_like" if _match_any(text, STRONG_COMPLETION_PHRASES)
            else "ask_like" if _match_any(text, AMBIGUOUS_QUESTION_PHRASES)
            else "ordinary_final")


def lifecycle_events_v6(rec: dict) -> dict:
    """Count native lifecycle calls anywhere and at the terminal position."""
    msgs = rec.get("messages") or []
    finish_positions, ask_positions = [], []
    for i, m in enumerate(msgs):
        if m.get("role") != "assistant":
            continue
        for c in m.get("tool_calls", []):
            nm = D.tool_name(c)
            if nm == "finish":
                finish_positions.append(i)
            elif nm == "ask_user":
                ask_positions.append(i)
    last = len(msgs) - 1
    return {
        "finish_calls": len(finish_positions),
        "ask_user_calls": len(ask_positions),
        "finish_terminal": bool(finish_positions) and finish_positions[-1] == last,
        "ask_user_terminal": bool(ask_positions) and ask_positions[-1] == last,
        "finish_midtrajectory": sum(1 for p in finish_positions if p != last),
        "ask_user_midtrajectory": sum(1 for p in ask_positions if p != last),
    }


def validate_lifecycle_v6(rec: dict) -> list[str]:
    """Structural validation of a canonical lifecycle-complete record."""
    msgs = rec["messages"]
    if not msgs:
        return ["empty_messages"]
    problems = V4.validate_final_target_v4(msgs)
    if problems:
        return problems
    tools_by = D.tools_by_name(V5.target_tools())
    for m in msgs:
        if m["role"] != "assistant":
            continue
        for c in m.get("tool_calls", []):
            p = D.validate_call(tools_by, c)
            if p:
                problems.append(f"invalid_call:{c.get('name')}:{';'.join(p[:2])}")
    # Every non-terminal tool call must be followed by its observation(s).
    # A terminal ``finish`` or ``ask_user`` may legitimately have no
    # observation: the episode ends on the call.
    last_idx = len(msgs) - 1
    for i, m in enumerate(msgs):
        if m["role"] != "assistant" or not m.get("tool_calls"):
            continue
        names = [D.tool_name(c) for c in m["tool_calls"]]
        expected = 0
        for n in names:
            if n == "finish":
                continue
            if n == "ask_user" and i == last_idx:
                continue
            expected += 1
        k = i + 1
        observed = 0
        while k < len(msgs) and msgs[k]["role"] == "tool":
            observed += 1
            k += 1
        if observed < expected:
            required = [n for n in names
                        if n != "finish" and not (n == "ask_user" and i == last_idx)]
            missing = required[0] if required else "tool"
            problems.append(f"missing_observation:{missing}")
            break
    final = msgs[-1]
    if final["role"] == "assistant":
        final_calls = [D.tool_name(c) for c in final.get("tool_calls", [])]
        non_lifecycle = [n for n in final_calls if n not in ("finish", "ask_user")]
        if non_lifecycle:
            problems.append(f"final_tool_call:{non_lifecycle[0]}")
        if len(final_calls) > 1 and all(n in ("finish", "ask_user") for n in final_calls):
            problems.append("final_multiple_lifecycle_calls")
        if "finish" in final_calls and "ask_user" in final_calls:
            problems.append("final_mixed_lifecycle_calls")
    return problems


def behavior_coverage_v6(recs: list[dict]) -> dict:
    """V5 shape plus structured lifecycle/recovery/verification counters.

    The legacy keyword counters are retained under an explicit ``legacy_`` name
    for comparison only; the headline ``recovery_after_error`` and
    ``verification_after_write`` are structured and fail closed on ambiguity.
    """
    cov = dict(V5.behavior_coverage_v5(recs))
    cov["legacy_recovery_after_error"] = cov.pop("recovery_after_error", 0)
    cov["legacy_verification_after_write"] = cov.pop("verification_after_write", 0)
    finals = Counter(classify_final_v6(r) for r in recs)
    cov["final_targets_v6"] = dict(finals)
    cov["finish_like"] = finals.get("finish_like", 0)
    cov["ask_like"] = finals.get("ask_like", 0)
    cov["explicit_finish"] = finals.get("explicit_finish", 0)
    cov["explicit_ask_user"] = finals.get("explicit_ask_user", 0)
    cov["tool_call_targets"] = finals.get("tool_call", 0)
    cov["ordinary_final_targets"] = finals.get("ordinary_final", 0)
    cov["mixed_lifecycle_targets"] = finals.get("mixed_lifecycle", 0)
    life = [lifecycle_events_v6(r) for r in recs]
    cov["finish_calls_anywhere"] = sum(e["finish_calls"] for e in life)
    cov["ask_user_calls_anywhere"] = sum(e["ask_user_calls"] for e in life)
    cov["ask_user_terminal"] = sum(e["ask_user_terminal"] for e in life)
    cov["ask_user_midtrajectory"] = sum(e["ask_user_midtrajectory"] for e in life)
    rec = [evaluate_recovery_v6(r) for r in recs]
    cov["recovery_candidates"] = sum(1 for e in rec if e["error_detected"])
    cov["recovery_verified"] = sum(1 for e in rec if e["verified"])
    cov["recovery_unverified"] = sum(1 for e in rec if e["error_detected"] and not e["verified"])
    cov["recovery_diagnosis_present"] = sum(1 for e in rec if e["diagnosis_present"])
    cov["recovery_verification_present"] = sum(1 for e in rec if e["verification_present"])
    cov["recovery_after_error"] = cov["recovery_verified"]
    write_detail = verification_after_write_v6(recs)
    cov["verification_after_write"] = write_detail["verified"]
    cov["verification_after_write_detail"] = write_detail
    return cov


# ---------------------------------------------------------------------------
# shared helpers for OpenAI-shaped adapters
# ---------------------------------------------------------------------------


def _openai_calls(m: dict) -> list[dict]:
    """Return [{'name','arguments','id'}] from an OpenAI-style message."""
    tcs = m.get("tool_calls") or []
    if isinstance(tcs, dict):
        tcs = [tcs]
    out = []
    for tc in tcs:
        fn = tc.get("function") or tc
        a = fn.get("arguments")
        if isinstance(a, str):
            try:
                a = json.loads(a)
            except Exception:
                a = None
        out.append({"name": fn.get("name"), "arguments": a if isinstance(a, dict) else {}, "id": tc.get("id")})
    return [c for c in out if c["name"]]


def _openai_text(m: dict) -> str:
    return "\n".join(V5._text_blocks(m.get("content"))).strip()


def _strip_catn(text: str) -> tuple[str, bool]:
    """Strip the `cat -n` line-number header OpenHands view observations use.

    Returns (content, full): full is False when the observation was truncated
    (partial prefix of the file) or when the first numbered line is not line 1
    (a ranged view that does not announce itself with a truncation marker)."""
    text = text or ""
    m = re.match(r"^Here's the result of running `cat -n` on [^\n]*:\n", text, re.I)
    if m:
        text = text[m.end():]
    out = []
    first_num = None
    for line in text.splitlines():
        mm = re.match(r"^\s*(\d+)\t(.*)$", line)
        if mm:
            if first_num is None:
                first_num = int(mm.group(1))
            out.append(mm.group(2))
        else:
            out.append(line)
    truncated = bool(re.search(r"\[(?:Showing lines [^\]]*|[\d,]+ more lines in file[^\]]*)\]\s*$", text, re.I))
    starts_at_one = first_num is None or first_num == 1
    return "\n".join(out), not truncated and starts_at_one


_MUT_RE = re.compile(
    r"(^|[^<>=|&;])(>{1,2}|\b(sed\s+-i|mv\b|cp\b|rm\b|tee\b|touch\b|truncate\b|cat\s*[^|<]*>|"
    r"patch\b|git\s+(apply|checkout|reset|clean)|zsh)\b|python[0-9.]*\s+-\s*<<)", re.I)


def _is_mutation_cmd(cmd: str) -> bool:
    return bool(_MUT_RE.search(cmd or ""))


def _apply_edit(content: str, old: Any, new: Any) -> str | None:
    """Return content after replacing ``old`` with ``new`` (exactly once).

    Fail closed on non-string or empty arguments. An empty ``old`` would make
    ``str.replace`` insert text at an arbitrary position, which is invented file
    content; ``None`` previously raised ``TypeError`` in the production build.
    """
    if not isinstance(content, str) or not isinstance(old, str) or not isinstance(new, str):
        return None
    if not old:
        return None
    if content.count(old) == 1:
        return content.replace(old, new, 1)
    if (content + "\n").count(old) == 1:
        return (content + "\n").replace(old, new, 1)
    return None


def _truncated(text: str) -> bool:
    return bool(re.search(r"\[(?:Showing lines [^\]]*|[\d,]+ more lines in file[^\]]*)\]\s*$", text or "", re.I))


def _observation_is_error(text: str | None) -> bool:
    """True when an observation is an explicit tool error, not file content."""
    return bool(re.match(r"(?i)^\s*(?:error|invalid|fatal|traceback|exception)\b", text or ""))


class _FileState:
    """Tracks a path's last known file content while replaying a stream.

    ``full`` is True when we have the complete file; otherwise the stored text
    is a known prefix of the file (read with limit, or a truncated view). A
    partial view never replaces an already-known full base: it is a subset of
    the same file, and keeping the full base is what makes a later edit
    reconstructible without inventing unseen lines."""

    def __init__(self):
        self.state: dict[str, tuple[str, bool]] = {}

    def set(self, path: str, content: str, full: bool):
        prev = self.state.get(path)
        if prev is not None and prev[1] and not full:
            return
        self.state[path] = (content, full)

    def pop(self, path: str):
        self.state.pop(path, None)

    def get(self, path: str) -> tuple[str, bool] | None:
        return self.state.get(path)


def _new_record(source: str, revision: str, license: str, messages: list[dict],
                raw_id: Any, source_type: str, extra_meta: dict | None = None) -> dict:
    return V5._new_record(source, revision, license, messages, raw_id, source_type, extra_meta)


def canonical_tool_names() -> list[str]:
    return [D.tool_name(t) for t in target_tools()]


def _canonical_properties() -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for tool in target_tools():
        fn = tool.get("function") if isinstance(tool.get("function"), dict) else tool
        params = fn.get("parameters") or {}
        out[fn.get("name")] = set((params.get("properties") or {}).keys())
    return out


def strict_call_problems(tools_by: dict, call: dict) -> list[str]:
    """Validate a call against the canonical interface, including unknown keys.

    ``smf_data.validate_call`` checks required keys and types but tolerates
    extra properties. A canonical corpus must not carry source-specific keys,
    so this wrapper rejects them. Malformed JSON arguments are carried by the
    Pi parser as ``__malformed__`` and are rejected here.
    """
    problems = list(D.validate_call(tools_by, call))
    args = call.get("arguments")
    if not isinstance(args, dict):
        return problems or ["arguments not an object"]
    if "__malformed__" in args:
        problems.append("malformed arguments")
    name = call.get("name")
    spec = tools_by.get(name) or {}
    fn = spec.get("function") if isinstance(spec.get("function"), dict) else spec
    params = fn.get("parameters") or {}
    props = params.get("properties") or {}
    extra = sorted(set(args) - set(props))
    if extra:
        problems.append("unknown args: " + ",".join(extra[:4]))
    return problems


def _validate_calls(calls: list[dict], source: str) -> list[dict]:
    tools_by = D.tools_by_name(target_tools())
    bad = []
    for c in calls:
        problems = strict_call_problems(tools_by, c)
        if problems:
            bad.append({"name": c.get("name"), "problems": problems[:3]})
    return bad


def _init_adapter_stats(stats: dict) -> None:
    for key in ("raw_files", "raw_bytes", "raw_rows", "raw_units", "filtered",
                "rejected", "malformed", "accepted_by_adapter"):
        stats.setdefault(key, 0)
    for key in ("filter_reasons", "reject_reasons", "malformed_reasons"):
        stats.setdefault(key, {})


def _bump(stats: dict, key: str, n: int = 1) -> None:
    stats[key] = stats.get(key, 0) + n


def _bump_reason(stats: dict, bucket: str, reason: str) -> None:
    counts = stats.setdefault(bucket, {})
    counts[reason] = counts.get(reason, 0) + 1


def _canonical_messages_from_events(user_text: str, events: list[dict]) -> list[dict]:
    """events: [{'call': {...}|None, 'obs': str|None, 'text': str|None}]."""
    out: list[dict] = []
    if user_text:
        out.append({"role": "user", "content": user_text})
    for ev in events:
        c = ev.get("call")
        if c:
            out.append({"role": "assistant", "content": D.render_tool_calls([c]), "tool_calls": [c]})
            # Preserve an empty observation (a command can succeed with no
            # output). Only a missing observation (None) is omitted here; the
            # adapters reject missing observations for non-terminal calls.
            if ev.get("obs") is not None:
                out.append({"role": "tool", "content": ev["obs"]})
        t = ev.get("text")
        if t:
            out.append({"role": "assistant", "content": t})
    return out


def _first_user_text(msgs: list[dict]) -> str:
    return next((_openai_text(m) for m in msgs if m.get("role") == "user"), "")


# ---------------------------------------------------------------------------
# whitecircle (Pi OpenAI-shaped) adapter
# ---------------------------------------------------------------------------

WHITECIRCLE_TOOL_MAP = {
    "read": ("fs_read", "EXACT"),
    "bash": ("shell_run", "EXACT"),
    "write": ("fs_write", "EXACT"),
    "edit": ("fs_write", "TRANSFORMABLE"),
}


def _whitecircle_canon_call(name: str, args: dict, state: _FileState,
                            obs: str | None = None) -> tuple[dict | None, str | None]:
    mapped = WHITECIRCLE_TOOL_MAP.get(name)
    if mapped is None:
        return None, f"unmapped_tool:{name}"
    target, _mode = mapped
    args = args or {}
    if target == "fs_read":
        path = args.get("path")
        if not isinstance(path, str) or not path:
            return None, "invalid_args:read_path"
        if obs is None or not obs.strip():
            return None, "missing_observation"
        if _observation_is_error(obs):
            # An unreadable path or invalid range is not file content.
            return {"name": "fs_read", "arguments": {"path": path}}, None
        # A bounded read (offset or limit) is a slice, never full file state,
        # even if the observation format does not carry a truncation marker.
        full = not _truncated(obs) and not args.get("offset") and not args.get("limit")
        state.set(path, obs, full)
        return {"name": "fs_read", "arguments": {"path": path}}, None
    if target == "shell_run":
        cmd = args.get("command")
        if not isinstance(cmd, str) or not cmd.strip():
            return None, "invalid_args:bash_command"
        if _is_mutation_cmd(cmd):
            state.state.clear()
        return {"name": "shell_run", "arguments": {"command": cmd}}, None
    if target == "fs_write":
        path = args.get("path")
        content = args.get("content")
        if isinstance(path, str) and isinstance(content, str):
            # plain write: full file
            if not _observation_is_error(obs):
                state.set(path, content, full=True)
            return {"name": "fs_write", "arguments": {"path": path, "content": content}}, None
        # edit: reconstruct full content from the known base
        if not isinstance(path, str):
            return None, "invalid_args:edit_path"
        base = state.get(path)
        if base is None or not base[1]:
            return None, "edit_without_base_content"
        cur = base[0]
        edits = args.get("edits")
        if not isinstance(edits, list) or not edits:
            return None, "invalid_args:edit_edits"
        for e in edits:
            if not isinstance(e, dict) or not isinstance(e.get("oldText"), str) or not isinstance(e.get("newText"), str):
                return None, "invalid_args:edit_edits"
            new_cur = _apply_edit(cur, e["oldText"], e["newText"])
            if new_cur is None:
                return None, "edit_without_base_content"
            cur = new_cur
        if not _observation_is_error(obs):
            state.set(path, cur, full=True)
        return {"name": "fs_write", "arguments": {"path": path, "content": cur}}, None
    return None, f"invalid_args:unhandled:{name}"


def adapt_whitecircle_openai(paths: list[str], revision: str, license: dict,
                             source: str = WHITECIRCLE_DS,
                             source_type: str = "whitecircle_openai_v6",
                             stats: dict | None = None) -> tuple[list[dict], list[dict]]:
    """Ingest Pi sessions from the whitecircle dataset.

    ``license`` is the resolved decision object from ``smf_license``.

    Tool mapping verdicts (see PHASE_9_V6_ADAPTERS_AND_PARTITIONS.md):
    ``read`` EXACT, ``bash`` EXACT, ``write`` EXACT, ``edit`` TRANSFORMABLE
    (reconstructs full file content from prior full reads; sessions where
    the base content is not reconstructible are rejected with
    ``edit_without_base_content``).
    """
    records, rejected = [], []
    stats = stats if stats is not None else {}
    _init_adapter_stats(stats)
    for path in paths:
        raw_id = os.path.basename(path)
        _bump(stats, "raw_files")
        try:
            stats["raw_bytes"] += os.path.getsize(path)
        except OSError:
            pass
        for i, line in enumerate(open(path, encoding="utf-8", errors="replace")):
            line = line.strip()
            if not line:
                continue
            _bump(stats, "raw_rows")
            _bump(stats, "raw_units")
            try:
                row = json.loads(line)
            except Exception:
                _bump(stats, "malformed")
                _bump_reason(stats, "malformed_reasons", "malformed_session_line")
                rejected.append({"source": source, "stage": "adapter",
                                 "reason": "malformed_session_line", "file": raw_id, "line": i})
                continue
            try:
                msgs = row["messages"]
                if isinstance(msgs, str):
                    msgs = json.loads(msgs)
                msgs = msgs or []
            except Exception:
                _bump(stats, "malformed")
                _bump_reason(stats, "malformed_reasons", "bad_messages")
                rejected.append({"source": source, "stage": "adapter",
                                 "reason": "bad_messages", "raw_id": raw_id, "line": i})
                continue
            # A task can have more than one accepted trajectory. The line
            # number keeps the per-record provenance id unique; group_id still
            # carries the task identity used by the split.
            row_raw_id = f"{row.get('task_id') or raw_id}:{i + 1}"
            user_text = _first_user_text(msgs)
            state = _FileState()
            # Pre-pass: index tool observations by id.
            obs_by_id: dict[str, str] = {}
            fallback_obs: list[str] = []
            for m in msgs:
                if m.get("role") == "tool":
                    tid = m.get("tool_call_id")
                    content = m.get("content") or ""
                    if tid is not None:
                        obs_by_id[str(tid)] = content
                    else:
                        fallback_obs.append(content)
            fallback_obs = collections.deque(fallback_obs)
            # Build canonical events in message order.
            events: list[dict] = []
            ok = True
            reason = ""
            for m in msgs:
                if m.get("role") != "assistant":
                    continue
                text = _openai_text(m)
                calls = _openai_calls(m)
                if not calls:
                    if text:
                        events.append({"call": None, "obs": None, "text": text})
                    continue
                for c in calls:
                    obs = obs_by_id.get(str(c.get("id"))) if c.get("id") is not None else None
                    if obs is None and fallback_obs and c["name"] in ("read", "edit", "write"):
                        obs = fallback_obs.popleft()
                    events.append({"call": None, "obs": obs, "text": None,
                                   "_pi": c["name"], "_pi_args": c["arguments"], "_state": state})
            for ev in events:
                if ev.get("_pi") is None:
                    continue
                call, r = _whitecircle_canon_call(ev["_pi"], ev["_pi_args"], ev["_state"], ev["obs"])
                if call is None:
                    ok = False
                    reason = r or "unmapped_tool"
                    break
                if ev["obs"] is None:
                    ok = False
                    reason = "missing_observation"
                    break
                ev["call"] = call
            if not ok:
                _bump(stats, "rejected")
                _bump_reason(stats, "reject_reasons", reason)
                rejected.append({"source": source, "stage": "adapter", "reason": reason,
                                 "raw_id": row_raw_id, "line": i})
                continue
            msgs_out = _canonical_messages_from_events(user_text, events)
            all_calls = [ev["call"] for ev in events if ev["call"]]
            bad = _validate_calls(all_calls, source)
            if bad:
                _bump(stats, "rejected")
                _bump_reason(stats, "reject_reasons", "invalid_args")
                rejected.append({"source": source, "stage": "adapter", "reason": "invalid_args",
                                 "detail": bad[:3], "raw_id": row_raw_id, "line": i})
                continue
            problems = V4.validate_final_target_v4(msgs_out)
            if problems:
                _bump(stats, "rejected")
                _bump_reason(stats, "reject_reasons", problems[0])
                rejected.append({"source": source, "stage": "adapter", "reason": problems[0],
                                 "raw_id": row_raw_id, "line": i})
                continue
            # Whitecircle is a successful-trace corpus: the record must end with
            # assistant text (no trailing tool calls) and must not admit failure.
            last = msgs_out[-1] if msgs_out else None
            if not last:
                reason = "empty_target"
            elif last["role"] != "assistant":
                reason = "last_not_assistant"
            elif not (last.get("content") or "").strip():
                reason = "empty_target"
            elif last.get("tool_calls"):
                reason = "ends_with_tool"
            elif _FINAL_FAILURE_ADMISSION_RE.search((last.get("content") or "")[:400]):
                reason = "final_failure_admission"
            else:
                reason = ""
            if reason:
                _bump(stats, "rejected")
                _bump_reason(stats, "reject_reasons", reason)
                rejected.append({"source": source, "stage": "adapter", "reason": reason,
                                 "raw_id": row_raw_id, "line": i})
                continue
            records.append(_new_record(source, revision, license, msgs_out, row_raw_id, source_type,
                                       {"group_id": _whitecircle_group(row),
                                        "source_line": i + 1,
                                        "obs": sum(1 for m in msgs_out if m["role"] == "tool")}))
            _bump(stats, "accepted_by_adapter")
    return records, rejected


def _whitecircle_group(row: dict) -> str:
    tid = row.get("task_id") or ""
    m = re.match(r"^(?P<owner>[^_]+__[^-]+)(?:-\d+)?$", tid)
    return m.group("owner") if m else tid


# ---------------------------------------------------------------------------
# openhands (resolved == 1 native finish) adapter
# ---------------------------------------------------------------------------


def _openhands_canon_call(name: str, args: dict, state: _FileState, obs: str) -> tuple[dict | None, str | None]:
    if name in ("think", "task_tracker"):
        return None, None
    if name == "execute_bash":
        cmd = args.get("command")
        if not isinstance(cmd, str) or not cmd.strip():
            return None, "invalid_args:bash_command"
        if _is_mutation_cmd(cmd):
            state.state.clear()
        return {"name": "shell_run", "arguments": {"command": cmd}}, None
    if name == "finish":
        msg = args.get("message")
        if not isinstance(msg, str) or not msg.strip():
            return None, "finish_without_message"
        return {"name": "finish", "arguments": {"summary": msg}}, None
    if name == "str_replace_editor":
        return _openhands_editor_canon(args, obs, state)
    return None, f"unmapped_tool:{name}"


def _openhands_editor_canon(args: dict, obs: str | None, state: _FileState):
    path = args.get("path")
    if not isinstance(path, str) or not path:
        return None, "invalid_args:missing_path"
    cmd = args.get("command")
    if cmd is None:
        # Some OpenHands rows omit `command` for the default str_replace or
        # for create. Infer only when the argument shape is unambiguous.
        if isinstance(args.get("file_text"), str):
            cmd = "create"
        elif "old_str" in args or "new_str" in args:
            cmd = "str_replace"
    obs_error = _observation_is_error(obs)
    if cmd == "view":
        if obs is None or not str(obs).strip():
            return None, "missing_observation"
        is_dir = bool(re.match(r"^Here's the files and directories", obs, re.I))
        if is_dir:
            return {"name": "fs_list", "arguments": {"path": path}}, None
        if obs_error:
            # An invalid view_range or unreadable path is not file content.
            return {"name": "fs_read", "arguments": {"path": path}}, None
        content, full = _strip_catn(obs)
        view_range = args.get("view_range")
        if view_range is not None:
            # Any explicit range is partial unless it is provably the whole
            # file: start at line 1, end at EOF, and no truncation marker.
            is_whole = (isinstance(view_range, (list, tuple)) and len(view_range) == 2
                        and view_range[0] == 1 and view_range[1] == -1)
            full = bool(full and is_whole)
        state.set(path, content, full)
        return {"name": "fs_read", "arguments": {"path": path}}, None
    if cmd == "create":
        text = args.get("file_text")
        if not isinstance(text, str):
            return None, "invalid_args:create_file_text"
        if not obs_error:
            state.set(path, text, full=True)
        return {"name": "fs_write", "arguments": {"path": path, "content": text}}, None
    if cmd == "str_replace":
        old = args.get("old_str")
        new = args.get("new_str")
        if not isinstance(old, str) or not old:
            return None, "invalid_args:old_str"
        if not isinstance(new, str):
            return None, "invalid_args:new_str"
        base = state.get(path)
        if base is None or not base[1]:
            return None, "edit_without_base_content"
        new_content = _apply_edit(base[0], old, new)
        if new_content is None:
            return None, "edit_without_base_content"
        if not obs_error:
            state.set(path, new_content, full=True)
        return {"name": "fs_write", "arguments": {"path": path, "content": new_content}}, None
    return None, f"unmapped_tool:str_replace_editor:{cmd}"


def adapt_openhands_completion(paths: list[str], revision: str, license: dict,
                               source: str = OPENHANDS_DS,
                               source_type: str = "openhands_finish_v6",
                               stats: dict | None = None) -> tuple[list[dict], list[dict]]:
    """Ingest OpenHands executions ending in a native ``finish`` call.
    ``license`` is the resolved decision object from ``smf_license``.

    Only ``resolved == 1`` rows are ingested. Mappings:
    ``execute_bash`` -> ``shell_run`` (EXACT), ``finish.message`` ->
    ``finish.summary`` (TRANSFORMABLE), ``str_replace_editor`` ->
    ``fs_read``/``fs_list``/``fs_write`` (TRANSFORMABLE; requires full
    content), ``think``/``task_tracker`` -> dropped (NOT_MAPPED).

    Acceptance requires the harness to have recorded ``exit_status == "submit"``
    as well as ``resolved == 1``. A trajectory that ends in ``finish`` after the
    agent hit the iteration cap, timed out, or raised is a failed execution and
    must not be emitted as a successful completion, even when the benchmark
    still marks the instance resolved.
    """
    records, rejected = [], []
    stats = stats if stats is not None else {}
    _init_adapter_stats(stats)
    for path in paths:
        raw_id = os.path.basename(path)
        _bump(stats, "raw_files")
        try:
            stats["raw_bytes"] += os.path.getsize(path)
        except OSError:
            pass
        for i, line in enumerate(open(path, encoding="utf-8", errors="replace")):
            line = line.strip()
            if not line:
                continue
            _bump(stats, "raw_rows")
            _bump(stats, "raw_units")
            try:
                row = json.loads(line)
            except Exception:
                _bump(stats, "malformed")
                _bump_reason(stats, "malformed_reasons", "malformed_row")
                rejected.append({"source": source, "stage": "adapter", "reason": "malformed_row",
                                 "file": raw_id, "line": i})
                continue
            # Multiple resolved attempts for one instance are legitimate
            # trajectories; append the source line so raw_id cannot collide.
            row_raw_id = f"{row.get('instance_id') or raw_id}:{i + 1}"
            if row.get("resolved") != 1:
                _bump(stats, "filtered")
                _bump_reason(stats, "filter_reasons", "resolved_not_1")
                rejected.append({"source": source, "stage": "adapter", "reason": "resolved_not_1",
                                 "raw_id": row_raw_id, "exit_status": str(row.get("exit_status"))})
                continue
            exit_status = str(row.get("exit_status"))
            if exit_status != "submit":
                _bump(stats, "filtered")
                _bump_reason(stats, "filter_reasons", "exit_status_not_submit")
                rejected.append({"source": source, "stage": "adapter",
                                 "reason": "exit_status_not_submit", "raw_id": row_raw_id,
                                 "exit_status": exit_status[:120]})
                continue
            traj = row.get("trajectory") or []
            if isinstance(traj, str):
                try:
                    traj = json.loads(traj)
                except Exception:
                    _bump(stats, "malformed")
                    _bump_reason(stats, "malformed_reasons", "bad_trajectory")
                    rejected.append({"source": source, "stage": "adapter", "reason": "bad_trajectory",
                                     "raw_id": row_raw_id})
                    continue
            obs_by_id: dict[str, str] = {}
            for m in traj:
                if m.get("role") == "tool":
                    tid = m.get("tool_call_id")
                    if tid is not None:
                        obs_by_id[str(tid)] = m.get("content") or ""
            state = _FileState()
            events: list[dict] = []
            dropped = 0
            ok, reason = True, ""
            for m in traj:
                if m.get("role") != "assistant":
                    continue
                for c in _openai_calls(m):
                    obs = obs_by_id.get(str(c.get("id"))) if c.get("id") is not None else None
                    call, r = _openhands_canon_call(c["name"], c["arguments"], state, obs)
                    if call is None and r is None:
                        dropped += 1
                        continue
                    if call is None:
                        ok, reason = False, r or "unmapped_tool"
                        break
                    if call["name"] not in ("finish", "ask_user") and obs is None:
                        ok, reason = False, "missing_observation"
                        break
                    obs_out = None if call["name"] in ("finish", "ask_user") else obs
                    events.append({"call": call, "obs": obs_out})
                if not ok:
                    break
            if not ok:
                _bump(stats, "rejected")
                _bump_reason(stats, "reject_reasons", reason)
                rejected.append({"source": source, "stage": "adapter", "reason": reason,
                                 "raw_id": row_raw_id, "line": i})
                continue
            if dropped:
                _bump(stats, "filtered_calls", dropped)
            if not any(ev["call"]["name"] == "finish" for ev in events if ev.get("call")):
                _bump(stats, "rejected")
                _bump_reason(stats, "reject_reasons", "missing_native_finish")
                rejected.append({"source": source, "stage": "adapter",
                                 "reason": "missing_native_finish", "raw_id": row_raw_id})
                continue
            if not events or events[-1]["call"]["name"] != "finish":
                _bump(stats, "rejected")
                _bump_reason(stats, "reject_reasons", "finish_not_final")
                rejected.append({"source": source, "stage": "adapter", "reason": "finish_not_final",
                                 "raw_id": row_raw_id})
                continue
            finish_calls = [ev for ev in events if ev["call"]["name"] == "finish"]
            if len(finish_calls) != 1:
                _bump(stats, "rejected")
                _bump_reason(stats, "reject_reasons", "missing_native_finish")
                rejected.append({"source": source, "stage": "adapter",
                                 "reason": "missing_native_finish", "raw_id": row_raw_id})
                continue
            summary = finish_calls[0]["call"]["arguments"]["summary"]
            if not isinstance(summary, str) or not summary.strip():
                _bump(stats, "rejected")
                _bump_reason(stats, "reject_reasons", "finish_without_summary")
                rejected.append({"source": source, "stage": "adapter",
                                 "reason": "finish_without_summary", "raw_id": row_raw_id})
                continue
            msgs_out = _canonical_messages_from_events(_first_user_text(traj), events)
            bad = _validate_calls([ev["call"] for ev in events if ev.get("call")], source)
            if bad:
                _bump(stats, "rejected")
                _bump_reason(stats, "reject_reasons", "invalid_args")
                rejected.append({"source": source, "stage": "adapter", "reason": "invalid_args",
                                 "detail": bad[:3], "raw_id": row_raw_id})
                continue
            problems = V4.validate_final_target_v4(msgs_out)
            if problems:
                _bump(stats, "rejected")
                _bump_reason(stats, "reject_reasons", problems[0])
                rejected.append({"source": source, "stage": "adapter", "reason": problems[0],
                                 "raw_id": row_raw_id})
                continue
            guard = finish_after_failed_observation_v6({"messages": msgs_out})
            if guard:
                _bump(stats, "rejected")
                _bump_reason(stats, "reject_reasons", guard)
                rejected.append({"source": source, "stage": "adapter", "reason": guard,
                                 "raw_id": row_raw_id})
                continue
            records.append(_new_record(source, revision, license, msgs_out, row_raw_id, source_type,
                                       {"instance_id": row.get("instance_id"), "repo": row.get("repo"),
                                        "exit_status": row.get("exit_status"), "resolved": 1,
                                        "trajectory_id": row.get("trajectory_id"),
                                        "source_line": i + 1,
                                        "group_id": row.get("repo"),
                                        "dropped_planning_calls": dropped,
                                        "finish_summary_chars": len(summary),
                                        "verification_source": "resolved_flag+exit_status_submit"}))
            _bump(stats, "accepted_by_adapter")
    return records, rejected


# ---------------------------------------------------------------------------
# codex `request_user_input` clarification adapter
# ---------------------------------------------------------------------------


def _codex_questions(args: dict) -> list[tuple[str, str, list[str]]]:
    out = []
    for q in args.get("questions") or []:
        if not isinstance(q, dict):
            continue
        text = str(q.get("question") or "")
        labels = [str(o.get("label", "")) for o in q.get("options") or [] if isinstance(o, dict)]
        out.append((str(q.get("id") or ""), text, labels))
    return out


def _codex_question_string(qid: str, text: str, labels: list[str]) -> str:
    if not labels:
        return text
    return f"{text} Options: {' / '.join(labels)}"


def _codex_answer_obs(answer: Any) -> str:
    if isinstance(answer, dict) and "answers" in answer:
        answer = answer["answers"]
    if isinstance(answer, dict):
        parts = []
        for k, v in answer.items():
            if isinstance(v, dict) and "answers" in v:
                v = v["answers"]
            if isinstance(v, (list, tuple)):
                v = "; ".join(str(x) for x in v)
            parts.append(f"{k}: {v}")
        return "\n".join(parts) if parts else ""
    return str(answer or "")


def adapt_codex_ask_user(paths: list[str], revision: str, license: dict,
                         source: str = CODEX_DS,
                         source_type: str = "codex_request_user_input_v6",
                         limit: int | None = None,
                         stats: dict | None = None) -> tuple[list[dict], list[dict]]:
    """Ingest genuine ``request_user_input`` clarification segments as canonical
    ``ask_user`` records: ``questions[].question`` -> ``ask_user.question``.
    ``license`` is the resolved decision object from ``smf_license``.
    (with option labels serialized in), the tool result -> the following tool
    observation, and the next assistant message closes the segment.
    """
    records, rejected = [], []
    stats = stats if stats is not None else {}
    _init_adapter_stats(stats)
    n = 0
    for path in paths:
        raw_id = os.path.basename(path)
        _bump(stats, "raw_files")
        try:
            stats["raw_bytes"] += os.path.getsize(path)
        except OSError:
            pass
        for i, line in enumerate(open(path, encoding="utf-8", errors="replace")):
            if limit is not None and n >= limit:
                break
            line = line.strip()
            if not line:
                continue
            _bump(stats, "raw_rows")
            _bump(stats, "raw_units")
            try:
                obj = json.loads(line)
            except Exception:
                _bump(stats, "malformed")
                _bump_reason(stats, "malformed_reasons", "malformed_row")
                continue
            msgs = obj.get("messages") or []
            obs_by_id: dict[str, str] = {}
            for m in msgs:
                if m.get("role") == "tool":
                    tid = m.get("tool_call_id")
                    if tid is not None:
                        obs_by_id[str(tid)] = _openai_text(m)
            hit_idx = None
            for j, m in enumerate(msgs):
                calls = _openai_calls(m)
                if any(c["name"] == "request_user_input" for c in calls):
                    hit_idx = j
                    break
            if hit_idx is None:
                _bump(stats, "filtered")
                _bump_reason(stats, "filter_reasons", "no_request_user_input")
                continue
            calls = _openai_calls(msgs[hit_idx])
            rui = next((c for c in calls if c["name"] == "request_user_input"), None)
            if rui is None:
                _bump(stats, "filtered")
                _bump_reason(stats, "filter_reasons", "no_request_user_input")
                continue
            # Append the line: ids can repeat across files, and one id can
            # cover more than one clarification segment.
            record_raw_id = f"{obj.get('id') or raw_id}:{i + 1}"
            qs = _codex_questions(rui["arguments"])
            if not qs:
                _bump(stats, "rejected")
                _bump_reason(stats, "reject_reasons", "ask_without_questions")
                rejected.append({"source": source, "stage": "adapter", "reason": "ask_without_questions",
                                 "raw_id": record_raw_id, "line": i})
                continue
            # user answer: first tool message after the ask
            obs = ""
            for k in range(hit_idx + 1, min(len(msgs), hit_idx + 8)):
                if msgs[k].get("role") == "tool":
                    obs = _openai_text(msgs[k]) or obs_by_id.get(str(rui.get("id")), "")
                    if obs:
                        break
            if not obs:
                _bump(stats, "rejected")
                _bump_reason(stats, "reject_reasons", "ask_without_answer")
                rejected.append({"source": source, "stage": "adapter", "reason": "ask_without_answer",
                                 "raw_id": record_raw_id, "line": i})
                continue
            question = "\n".join(_codex_question_string(qid, text, labels) for qid, text, labels in qs)
            ask_call = {"name": "ask_user", "arguments": {"question": question}}
            bad = _validate_calls([ask_call], source)
            if bad:
                _bump(stats, "rejected")
                _bump_reason(stats, "reject_reasons", "invalid_args")
                rejected.append({"source": source, "stage": "adapter", "reason": "invalid_args",
                                 "detail": bad[:2], "raw_id": record_raw_id, "line": i})
                continue
            events = [
                {"call": ask_call, "obs": obs},
            ]
            after = ""
            for k in range(hit_idx + 1, min(len(msgs), hit_idx + 10)):
                if msgs[k].get("role") == "assistant":
                    after = _openai_text(msgs[k])
                    break
            if after:
                events.append({"call": None, "obs": None, "text": after})
            msgs_out = _canonical_messages_from_events(_first_user_text(msgs), events)
            problems = V4.validate_final_target_v4(msgs_out)
            if problems:
                _bump(stats, "rejected")
                _bump_reason(stats, "reject_reasons", problems[0])
                rejected.append({"source": source, "stage": "adapter", "reason": problems[0],
                                 "raw_id": record_raw_id, "line": i})
                continue
            records.append(_new_record(source, revision, license, msgs_out,
                                       record_raw_id, source_type,
                                       {"cwd": str(obj.get("cwd") or ""), "group_id": str(obj.get("cwd") or ""),
                                        "n_questions": len(qs), "codex_turn_id": obj.get("turn_id"),
                                        "source_line": i + 1}))
            _bump(stats, "accepted_by_adapter")
            n += 1
    return records, rejected


# ---------------------------------------------------------------------------
# Pi Thomas sessions (V5 parser + strict V6 canonicalisation)
# ---------------------------------------------------------------------------


def _pi_segments(paths: list[str], name_map: dict[str, str] | None) -> dict:
    """Count Pi accounting units (terminal segments) independently of the parser.

    A Pi file is an event stream: one user turn can close more than one segment
    because V5 flushes on every terminal assistant text. The accounting unit is
    therefore a *terminal segment*: a user turn closed by an assistant text, by
    the next user turn, or by end of file. Counting it here, with the same
    segmentation rule and without calling the adapter, lets the build prove
    ``segments == accepted + rejected`` instead of trusting the adapter's own
    counts.
    """
    stats = {"raw_files": len(paths), "raw_bytes": 0, "raw_rows": 0,
             "raw_units": 0, "raw_user_turns": 0, "malformed": 0,
             "malformed_lines": 0, "filtered": 0, "filtered_events": 0}
    for path in paths:
        try:
            stats["raw_bytes"] += os.path.getsize(path)
        except OSError:
            pass
        cur_user = None
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if not line.strip():
                    continue
                stats["raw_rows"] += 1
                try:
                    obj = json.loads(line)
                except Exception:
                    stats["malformed_lines"] += 1
                    continue
                if obj.get("type") != "message":
                    stats["filtered_events"] += 1
                    continue
                msg = obj.get("message") or obj.get("msg") or {}
                if not isinstance(msg, dict):
                    continue
                ev, _ = V5._pi_event_from_msg(msg, name_map or {})
                if ev is None:
                    continue
                kind = ev[0]
                if kind == "user":
                    if cur_user is not None:
                        stats["raw_units"] += 1
                    cur_user = ev[1]
                    stats["raw_user_turns"] += 1
                elif kind == "assistant_text":
                    if cur_user is not None and ev[1]:
                        stats["raw_units"] += 1
                        cur_user = None
        if cur_user is not None:
            stats["raw_units"] += 1
    return stats


def _canonicalise_pi_args(name: str, args: dict) -> tuple[dict | None, list[str], str | None]:
    if not isinstance(args, dict):
        return None, [], "arguments_not_object"
    if "__malformed__" in args or set(args) == {"raw"}:
        return None, [], "malformed_arguments"
    allowed = _canonical_properties().get(name, set())
    dropped = sorted(k for k in args if k not in allowed)
    out = {k: v for k, v in args.items() if k in allowed}
    return out, dropped, None


def adapt_pi_sessions_v6(paths: list[str], revision: str, license: dict,
                         source: str = "pi_thomas",
                         name_map: dict[str, str] | None = None,
                         source_type: str = "pi_session_v6",
                         stats: dict | None = None) -> tuple[list[dict], list[dict]]:
    """Pi sessions through V5, then canonicalise args to the 14-tool interface.

    The V5 parser maps source tools to canonical names but passes their
    arguments through unchanged. Thomas Computer-Use calls carry ``app``,
    ``window`` and ``ref`` keys that have no canonical equivalent. Those keys
    are dropped and recorded in ``meta.dropped_argument_keys``; required keys
    and types are then validated strictly. A record that cannot be made
    canonical is rejected rather than silently emitted.
    """
    stats = stats if stats is not None else {}
    _init_adapter_stats(stats)
    stats.update(_pi_segments(paths, name_map))
    records, rejected = V5.adapt_pi_sessions(
        paths, revision=revision, license=license, source=source,
        name_map=name_map, source_type=source_type)
    # V5 emits a record on a terminal assistant text and then calls flush(),
    # which re-examines the same segment without that text and appends a
    # spurious "ends_with_tool" rejection under the same raw_id. Suppress only
    # rejections that name a segment already emitted as a record; genuine
    # session rejections have no matching record.
    emitted = {(rec.get("meta") or {}).get("raw_id") for rec in records}
    kept, suppressed = [], []
    for r in rejected:
        if r.get("raw_id") and r.get("raw_id") in emitted:
            suppressed.append(r)
            continue
        kept.append(r)
    rejected = kept
    stats["duplicate_rejections_suppressed"] = len(suppressed)
    for r in rejected:
        r.setdefault("stage", "adapter")
    accepted: list[dict] = []
    canonical_rejected: list[dict] = []
    for rec in records:
        dropped_all: dict[str, list[str]] = {}
        ok = True
        for m in rec.get("messages") or []:
            if m.get("role") != "assistant" or not m.get("tool_calls"):
                continue
            new_calls = []
            for c in m["tool_calls"]:
                name = c.get("name")
                if name not in _canonical_properties():
                    ok = False
                    canonical_rejected.append({
                        "source": source, "stage": "adapter", "reason": "unmapped_tool",
                        "raw_id": (rec.get("meta") or {}).get("raw_id"), "detail": name})
                    break
                args, dropped, reason = _canonicalise_pi_args(name, c.get("arguments") or {})
                if reason:
                    ok = False
                    canonical_rejected.append({
                        "source": source, "stage": "adapter", "reason": reason,
                        "raw_id": (rec.get("meta") or {}).get("raw_id"), "detail": name})
                    break
                if dropped:
                    dropped_all[name] = dropped
                new_calls.append({"name": name, "arguments": args})
            if not ok:
                break
            m["tool_calls"] = new_calls
            m["content"] = D.render_tool_calls(new_calls)
        if not ok:
            continue
        problems = validate_canonical_v6(rec)
        if problems:
            canonical_rejected.append({
                "source": source, "stage": "adapter", "reason": "canonical_validation_failed",
                "raw_id": (rec.get("meta") or {}).get("raw_id"), "problems": problems[:3]})
            continue
        meta = rec.setdefault("meta", {})
        if dropped_all:
            meta["dropped_argument_keys"] = dropped_all
        meta["record_uid"] = V5._record_uid(rec["source"], rec["revision"],
                                            meta.get("raw_id"), rec["messages"])
        accepted.append(rec)
    rejected.extend(canonical_rejected)
    stats["accepted_by_adapter"] = len(accepted)
    session_rejections = [r for r in rejected
                          if r.get("stage") == "adapter" and r.get("raw_id")]
    event_rejections = [r for r in rejected
                        if r.get("stage") == "adapter" and not r.get("raw_id")]
    stats["rejected"] = len(session_rejections)
    stats["rejected_events"] = len(event_rejections)
    for r in session_rejections:
        _bump_reason(stats, "reject_reasons", str(r.get("reason")))
    for r in event_rejections:
        _bump_reason(stats, "event_reject_reasons", str(r.get("reason")))
    # Every segment either becomes a record, a session rejection, or (only on a
    # parser defect) nothing. The residual is normally zero; it is still
    # accounted for explicitly so a silent drop cannot pass the build gate.
    stats["filtered"] = max(0, stats["raw_units"] - len(session_rejections) - len(accepted))
    return accepted, rejected


# ---------------------------------------------------------------------------
# partitions / split / dedupe / audit / integrity
# ---------------------------------------------------------------------------


_EXIT_STRUCTURED_RE = re.compile(
    r"(?i)\[(?:the command (?:completed|finished)|command (?:completed|finished))"
    r" with exit code\s+(-?\d+)\]"
)
_EXIT_CODE_RE = re.compile(
    r"(?i)\b(?:exit code|exit status|returncode|return code|exited with(?: code)?|"
    r"command exited with(?: code)?)\s*[:=]?\s*(-?\d+)\b"
)
_ERROR_LINE_RE = re.compile(
    r"(?im)^\s*(?:error|fatal|traceback \(most recent call last\)|exception|"
    r"failed|fail:|fatal:|permission denied|no such file or directory|"
    r"command not found|modulenotfounderror|importerror|syntaxerror|typeerror|"
    r"valueerror|assertionerror|enoent)\b"
)
_PYTEST_FAIL_RE = re.compile(
    r"(?m)^(?:=+\s*failures\s*=+|\s*FAILED\s+\S+|E\s+\w*(?:Error|Exception):)"
)
_SUCCESS_LINE_RE = re.compile(
    r"(?im)^\s*(?:ok|passed|success|successfully|done|all tests passed|tests passed|"
    r"build succeeded)\b|^\s*=+\s*\d+\s+passed\b|^\s*✓"
)
_CHECK_COMMAND_RE = re.compile(
    r"(?i)\b(?:pytest|py\.test|tox|nox|npm(?:\s+run)?\s+test|yarn\s+test|pnpm\s+test|"
    r"cargo\s+test|go\s+test|make|cmake|python[0-9.]*|node|bun|deno|ruff|flake8|"
    r"mypy|tsc|eslint|gradle|mvn)\b"
)
_DIAGNOSIS_RE = re.compile(
    r"(?i)\b(?:because|due to|root cause|the issue|the problem|missing|not installed|"
    r"not found|instead|needs? to|failed because|the failure)\b"
)


def _parse_exit_code(text: str) -> int | None:
    for pat in (_EXIT_STRUCTURED_RE, _EXIT_CODE_RE):
        m = pat.search(text or "")
        if m:
            try:
                return int(m.group(1))
            except (TypeError, ValueError):
                return None
    return None


def classify_observation_v6(text: str, call_name: str | None = None,
                            command: str | None = None) -> dict:
    """Classify one observation as error/success using structured signals.

    Exit codes are authoritative only for shell executions. File content that
    happens to contain the words "exit code 1" must not turn a read into a
    failed execution, so non-shell observations never parse exit codes. Without
    an exit code, an error is only recognised for a shell command that looks
    like a check/build/run command and whose output has a line-leading
    error/exception/failure marker.
    """
    text = text or ""
    if call_name in ("shell_run", None):
        code = _parse_exit_code(text)
        if code is not None:
            return {"error": code != 0, "success": code == 0, "exit_code": code,
                    "signals": [f"exit_code:{code}"]}
    success = bool(_SUCCESS_LINE_RE.search(text))
    if call_name not in ("shell_run", None):
        return {"error": False, "success": success, "exit_code": None,
                "signals": ["success_text"] if success else []}
    if call_name == "shell_run" and not _CHECK_COMMAND_RE.search(command or ""):
        return {"error": False, "success": success, "exit_code": None,
                "signals": ["success_text"] if success else []}
    error = bool(_ERROR_LINE_RE.search(text) or _PYTEST_FAIL_RE.search(text))
    if error:
        success = False
    return {"error": error, "success": success, "exit_code": None,
            "signals": (["error_text"] if error else []) + (["success_text"] if success else [])}


def _observation_calls(msgs: list[dict]) -> dict[int, dict]:
    """Map tool-observation message index -> the call that produced it."""
    pending: list[dict] = []
    out: dict[int, dict] = {}
    for i, m in enumerate(msgs):
        if m.get("role") == "assistant":
            pending.extend(m.get("tool_calls", []))
        elif m.get("role") == "tool" and pending:
            out[i] = pending.pop(0)
    return out


_FINAL_FAILURE_ADMISSION_RE = re.compile(
    r"(?i)^\s*(?:i\s+)?(?:was\s+)?(?:unable|could not|couldn't|failed)\s+to\s+"
    r"(?:fix|resolve|complete|finish|implement|repair)\b"
)


def finish_after_failed_observation_v6(rec: dict) -> str | None:
    """Return a reason when a terminal finish follows a failed action.

    The final ``finish`` must not claim completion immediately after a failed
    shell execution or a failed write. Neutral or successful observations are
    allowed; the check is deliberately narrow so a file read whose content
    mentions an error cannot be misclassified.
    """
    msgs = rec.get("messages") or []
    if not msgs:
        return None
    final = msgs[-1]
    if final.get("role") != "assistant":
        return None
    names = [D.tool_name(c) for c in final.get("tool_calls") or []]
    if names != ["finish"]:
        return None
    obs_calls = _observation_calls(msgs)
    for i in range(len(msgs) - 2, -1, -1):
        m = msgs[i]
        if m.get("role") != "tool":
            continue
        call = obs_calls.get(i) or {}
        name = call.get("name")
        args = call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
        if name == "shell_run":
            cls = classify_observation_v6(m.get("content", ""), name, args.get("command"))
            if cls["error"]:
                return "finish_after_failed_shell_run"
            return None
        if name == "fs_write":
            if _observation_is_error(m.get("content", "")):
                return "finish_after_failed_fs_write"
            return None
        return None
    return None


def validate_canonical_v6(rec: dict) -> list[str]:
    """Strict canonical-interface and lifecycle validation for one record."""
    problems = validate_lifecycle_v6(rec)
    expected = canonical_tool_names()
    tools = rec.get("tools") or []
    got = [D.tool_name(t) for t in tools]
    if got != expected:
        problems.append("tools_not_canonical_14")
    tools_by = D.tools_by_name(tools)
    for m in rec.get("messages") or []:
        if m.get("role") != "assistant":
            continue
        for c in m.get("tool_calls") or []:
            p = strict_call_problems(tools_by, c)
            if p:
                problems.append(f"invalid_call:{c.get('name')}:{';'.join(p[:2])}")
    reason = finish_after_failed_observation_v6(rec)
    if reason:
        problems.append(reason)
    final = (rec.get("messages") or [])[-1] if rec.get("messages") else None
    if final and final.get("role") == "assistant":
        text = final.get("content") or ""
        summary = ""
        for c in final.get("tool_calls") or []:
            if D.tool_name(c) == "finish":
                args = c.get("arguments") if isinstance(c.get("arguments"), dict) else {}
                summary = str(args.get("summary") or "")
                break
        if _FINAL_FAILURE_ADMISSION_RE.search((summary or text)[:400]):
            problems.append("final_failure_admission")
    return problems


def evaluate_recovery_v6(rec: dict) -> dict:
    """Structured error -> diagnosis -> action -> verification evaluator.

    ``verified`` is True only when a structured error is followed by an
    assistant tool action and then an explicit success/verification signal.
    Ambiguous or unverified sequences stay ``verified=False``.
    """
    msgs = rec.get("messages") or []
    obs_calls = _observation_calls(msgs)
    errors = []
    for i, m in enumerate(msgs):
        if m.get("role") != "tool":
            continue
        call = obs_calls.get(i) or {}
        args = call.get("arguments") or {}
        cls = classify_observation_v6(m.get("content", ""), call.get("name"),
                                      args.get("command") if isinstance(args, dict) else None)
        if cls["error"]:
            errors.append((i, cls))
    events = []
    for err_idx, _err_cls in errors:
        action_idx = None
        diagnosis = False
        for j in range(err_idx + 1, len(msgs)):
            m = msgs[j]
            if m.get("role") == "assistant" and _DIAGNOSIS_RE.search(m.get("content") or ""):
                diagnosis = True
            if m.get("role") == "assistant" and m.get("tool_calls"):
                action_idx = j
                break
        if action_idx is None:
            events.append({"error_index": err_idx, "action": False, "diagnosis": diagnosis,
                           "verified": False, "reason": "no_action"})
            continue
        verified = False
        saw_non_error = False
        for k in range(action_idx + 1, len(msgs)):
            m = msgs[k]
            if m.get("role") != "tool":
                continue
            call = obs_calls.get(k) or {}
            args = call.get("arguments") or {}
            cls = classify_observation_v6(m.get("content", ""), call.get("name"),
                                          args.get("command") if isinstance(args, dict) else None)
            if cls["success"]:
                verified = True
                break
            if cls["error"]:
                break
            saw_non_error = True
        events.append({"error_index": err_idx, "action": True, "diagnosis": diagnosis,
                       "verified": verified,
                       "reason": "verified" if verified else
                                 ("action_not_verified" if saw_non_error else "no_verification")})
    return {
        "error_detected": bool(errors),
        "error_observations": len(errors),
        "action_taken": any(e["action"] for e in events),
        "diagnosis_present": any(e["diagnosis"] for e in events),
        "verification_present": any(e["verified"] for e in events),
        "verified": any(e["verified"] for e in events),
        "events": events,
    }


def verification_after_write_v6(recs: list[dict]) -> dict:
    """Count write/shell calls whose own observation has an explicit success."""
    calls = verified = unverified = 0
    for rec in recs:
        msgs = rec.get("messages") or []
        obs_calls = _observation_calls(msgs)
        for i, m in enumerate(msgs):
            if m.get("role") != "tool":
                continue
            call = obs_calls.get(i) or {}
            name = call.get("name")
            if name not in ("fs_write", "shell_run"):
                continue
            calls += 1
            args = call.get("arguments") or {}
            cls = classify_observation_v6(m.get("content", ""), name,
                                          args.get("command") if isinstance(args, dict) else None)
            if cls["success"]:
                verified += 1
            elif not cls["error"]:
                unverified += 1
    return {"calls": calls, "verified": verified, "unverified": unverified}


def record_partitions_v6(rec: dict) -> list[str]:
    parts = set()
    src = rec["source"]
    if src == OPENHANDS_DS:
        parts.add("execution_verified_real")
        parts.add("completion_trajectories")
    elif src == WHITECIRCLE_DS:
        parts.add("real_trajectories")
        parts.add("successful_trace")
    elif src == CODEX_DS:
        parts.add("clarification_trajectories")
    elif "fable5" in src:
        parts.add("static_tool_use")
    else:
        parts.add("real_trajectories")
    if evaluate_recovery_v6(rec)["verified"]:
        parts.add("recovery")
    return sorted(parts)


def group_key_v6(rec: dict) -> str:
    src = rec["source"]
    m = rec.get("meta") or {}
    for k in ("group_id", "repo", "repo_id", "instance_id", "task_id"):
        if m.get(k):
            return f"{src}|{m[k]}"
    user = next((mm["content"] for mm in rec["messages"] if mm["role"] == "user"), "")
    return f"{src}|{hashlib.sha256(user.encode('utf-8')).hexdigest()[:24]}"


def trajectory_key_v6(rec: dict) -> str:
    payload = json.dumps(rec.get("messages", []), sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256((rec["source"] + "|" + payload).encode("utf-8")).hexdigest()


def dedupe_v6(records: list[dict]) -> tuple[list[dict], list[dict]]:
    """Reject duplicate provenance ids and duplicate trajectories.

    ``record_uid`` is the per-record provenance key. A duplicate uid means two
    records claim the same source unit and payload; that is a provenance bug,
    not a sampling choice, so it is rejected separately from trajectory dupes.
    """
    seen, seen_uid, out, rejected = set(), set(), [], []
    for r in records:
        meta = r.get("meta") or {}
        uid = meta.get("record_uid")
        k = trajectory_key_v6(r)
        if k in seen:
            rejected.append({"source": r["source"], "reason": "duplicate_trajectory",
                             "raw_id": str(meta.get("raw_id"))[:80]})
            continue
        if uid and uid in seen_uid:
            rejected.append({"source": r["source"], "reason": "duplicate_record_uid",
                             "raw_id": str(meta.get("raw_id"))[:80]})
            continue
        seen.add(k)
        if uid:
            seen_uid.add(uid)
        out.append(r)
    return out, rejected


def split_v6(records: list[dict], seed: int = 7, val_ratio: float = 0.06) -> tuple[list[dict], list[dict]]:
    """Whole-group, trajectory-level split (independent train/val partitions)."""
    groups: dict[str, list[dict]] = {}
    for r in records:
        groups.setdefault(group_key_v6(r), []).append(r)
    keys = sorted(groups)
    rng = random.Random(seed)
    rng.shuffle(keys)
    n_val = max(1, min(int(val_ratio * len(keys)), len(keys) - 1))
    val_keys = set(keys[:n_val])
    train, val = [], []
    for k in keys:
        (val if k in val_keys else train).extend(groups[k])
    train.sort(key=lambda r: (r["source"], str((r.get("meta") or {}).get("raw_id", ""))))
    val.sort(key=lambda r: (r["source"], str((r.get("meta") or {}).get("raw_id", ""))))
    return train, val


def lifecycle_audit_v6(records: list[dict]) -> dict:
    counts = Counter(classify_final_v6(r) for r in records)
    life = [lifecycle_events_v6(r) for r in records]
    recovery = [evaluate_recovery_v6(r) for r in records]
    invalid = [r for r in records if validate_lifecycle_v6(r)]
    audit = {
        "final_targets": dict(counts),
        "explicit_finish": counts.get("explicit_finish", 0),
        "explicit_ask_user": counts.get("explicit_ask_user", 0),
        "finish_like": counts.get("finish_like", 0),
        "ask_like": counts.get("ask_like", 0),
        "tool_call_targets": counts.get("tool_call", 0),
        "ordinary_final_targets": counts.get("ordinary_final", 0),
        "mixed_lifecycle_targets": counts.get("mixed_lifecycle", 0),
        "finish_calls_anywhere": sum(e["finish_calls"] for e in life),
        "ask_user_calls_anywhere": sum(e["ask_user_calls"] for e in life),
        "ask_user_terminal": sum(e["ask_user_terminal"] for e in life),
        "ask_user_midtrajectory": sum(e["ask_user_midtrajectory"] for e in life),
        "finish_terminal": sum(e["finish_terminal"] for e in life),
        "finish_midtrajectory": sum(e["finish_midtrajectory"] for e in life),
        "recovery_candidates": sum(1 for e in recovery if e["error_detected"]),
        "recovery_records": sum(1 for e in recovery if e["verified"]),
        "recovery_unverified": sum(1 for e in recovery if e["error_detected"] and not e["verified"]),
        "invalid_records": len(invalid),
        "explicit_finish_valid": sum(
            1 for r in records if classify_final_v6(r) == "explicit_finish" and not validate_lifecycle_v6(r)),
        "explicit_ask_user_valid": sum(
            1 for r in records if classify_final_v6(r) == "explicit_ask_user" and not validate_lifecycle_v6(r)),
    }
    return audit


def bench_contamination_v6(records: list[dict], bench_path: str) -> dict:
    """Exact substring scan of record user texts against frozen bench cases."""
    bench_texts: list[str] = []
    try:
        data = json.load(open(bench_path, encoding="utf-8"))
        for c in data.get("cases", []):
            for t in c.get("turns", []):
                if t.get("user"):
                    bench_texts.append(t["user"])
    except Exception:
        pass
    bench_lower = [b.lower() for b in bench_texts]
    hits = []
    for r in records:
        for m in r["messages"]:
            if m["role"] != "user":
                continue
            t = (m.get("content") or "").lower()
            if any(b and b in t for b in bench_lower):
                hits.append({"source": r["source"], "record": str((r.get("meta") or {}).get("raw_id", ""))[:60]})
    return {"bench_cases": len(bench_lower), "hits": hits}


def token_stats_v6(records: list[dict]) -> dict:
    n_calls = sum(len(m.get("tool_calls", [])) for r in records for m in r["messages"]
                  if m["role"] == "assistant")
    n_obs = sum(1 for r in records for m in r["messages"] if m["role"] == "tool")
    n_users = sum(1 for r in records for m in r["messages"] if m["role"] == "user")
    chars = sum(len(str(m.get("content") or "")) for r in records for m in r["messages"])
    words = sum(len(str(m.get("content") or "").split()) for r in records for m in r["messages"])
    return {"records": len(records), "calls": n_calls, "observations": n_obs, "users": n_users,
            "chars": chars, "words": words, "avg_words_per_record": round(words / max(1, len(records)), 1)}


def tool_matrix_v6(cov: dict) -> list[dict]:
    return [{"tool": D.tool_name(t), "examples_in_v6": cov.get("per_tool", {}).get(D.tool_name(t), 0)}
            for t in V5.target_tools()]


def sampling_plans_v6() -> list[dict]:
    plans = V5.sampling_plans_v5()
    plans.append({
        "name": "lifecycle_partition_mix",
        "description": "Weight real trajectories and completion/recovery; downweight static tool-use.",
        "weights": {"static_tool_use": 0.1, "real_trajectories": 0.4, "execution_verified_real": 0.2,
                    "completion_trajectories": 0.15, "recovery": 0.1, "clarification_trajectories": 0.05},
        "behavior_targets": {"explicit_finish": ">=5%", "explicit_ask_user": ">=1%",
                             "recovery": ">=5%", "ordinary_final": "<=50%"},
        "risk": "fable5 dominates by record count; downweight is mandatory or the PC-agent model overfits static syntax.",
    })
    return plans


def manifest_v6(train, val, records, quality, rejected, sources, partitions, lifecycle_audit,
                contamination, token_stats, corpus_sha256, train_sha256, val_sha256,
                partitions_sha256, plans, tool_matrix, license_decisions: dict | None = None,
                artifact_inventory: dict | None = None,
                source_stats: dict | None = None, by_source: dict | None = None) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "corpus_version": CORPUS_VERSION,
        "generated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "n_train": len(train),
        "n_val": len(val),
        "n_records": len(records),
        "n_rejected": len(rejected),
        "behavior_coverage": quality,
        "lifecycle_audit": lifecycle_audit,
        "bench_contamination": contamination,
        "token_stats": token_stats,
        "tool_matrix": tool_matrix,
        "sources": sources,
        "source_stats": source_stats or {},
        "by_source": by_source if by_source is not None else dict(Counter(r["source"] for r in records)),
        "partitions": partitions,
        "integrity": {
            "corpus_sha256": corpus_sha256,
            "train_sha256": train_sha256,
            "val_sha256": val_sha256,
            "partitions_sha256": partitions_sha256,
            "schema_note": "train + val == records; groups disjoint across splits; "
                           "every written artifact is listed in `artifacts` with size and sha256",
        },
        "artifacts": artifact_inventory or {},
        "output_schema": {
            "record_keys": ["schema_version", "source", "revision", "license",
                            "license_decision", "tools", "messages", "meta"],
            "tool_interface": canonical_tool_names(),
            "message_roles": ["user", "assistant", "tool"],
            "meta_keys": ["raw_id", "record_uid", "partitions", "split", "group_id",
                          "source_type"],
            "split_tag": "meta.split ∈ {train, val}; v6_train.jsonl and v6_val.jsonl "
                         "carry the same partition",
        },
        "plans": plans,
        "license_decisions": license_decisions or {},
        "method_notes": [
            "V6 sources: whitecircle Pi traces, OpenHands resolved=1 finish trajectories, "
            "Codex request_user_input clarifications (MIT), V5 sources (MaxDevv/Thomas Pi/fable5).",
            "No synthetic finish/ask_user labels: canonical lifecycle calls originate from "
            "native source tool calls (e.g., OpenHands finish -> canonical finish).",
            "Tool mappings with verdicts are documented in PHASE_9_V6_ADAPTERS_AND_PARTITIONS.md.",
            "Split: whole-group (repo/task/cwd), trajectory-level, seed 7, val_ratio 0.06.",
            "Per-source accounting: raw_units = malformed + filtered + rejected_total + "
            "accepted_in_corpus, enforced by source_accounting_v6.",
        ],
    }


def _count_jsonl_rows(path: str) -> int:
    n = 0
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.strip():
                n += 1
    return n


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_manifest_v6(out_dir: str) -> dict:
    """Verify every artifact listed in ``v6_manifest.json``.

    Checks existence, byte size, SHA-256 and (for jsonl) row count, then checks
    the structural corpus counts. Returns ``{"ok", "errors", "checked"}``; it
    never rewrites anything.
    """
    errors: list[str] = []
    checked: list[str] = []
    manifest_path = os.path.join(out_dir, "v6_manifest.json")
    if not os.path.exists(manifest_path):
        return {"ok": False, "errors": [f"missing:{manifest_path}"], "n_checked": 0,
                "checked": []}
    with open(manifest_path, encoding="utf-8") as fh:
        manifest = json.load(fh)
    artifacts = manifest.get("artifacts") or {}
    if not artifacts:
        errors.append("manifest has no artifact inventory")
    root = os.path.realpath(out_dir)
    for rel, meta in sorted(artifacts.items()):
        path = os.path.realpath(os.path.join(out_dir, rel))
        if os.path.commonpath([root, path]) != root:
            errors.append(f"path_escape:{rel}")
            continue
        if not os.path.exists(path):
            errors.append(f"missing:{rel}")
            continue
        size = os.path.getsize(path)
        if meta.get("bytes") is not None and size != meta["bytes"]:
            errors.append(f"size_mismatch:{rel}:{size}!={meta['bytes']}")
        if meta.get("sha256") and _sha256_file(path) != meta["sha256"]:
            errors.append(f"sha256_mismatch:{rel}")
        if meta.get("rows") is not None and rel.endswith(".jsonl"):
            rows = _count_jsonl_rows(path)
            if rows != meta["rows"]:
                errors.append(f"row_mismatch:{rel}:{rows}!={meta['rows']}")
        checked.append(rel)
    n_train = manifest.get("n_train")
    n_val = manifest.get("n_val")
    n_records = manifest.get("n_records")
    if None not in (n_train, n_val, n_records) and n_train + n_val != n_records:
        errors.append(f"count_mismatch:train+val={n_train}+{n_val}!=records={n_records}")
    for rel, key in (("v6_corpus.jsonl", "n_records"),
                     ("v6_train.jsonl", "n_train"),
                     ("v6_val.jsonl", "n_val")):
        entry = artifacts.get(rel)
        if entry and entry.get("rows") is not None and manifest.get(key) is not None:
            if entry["rows"] != manifest[key]:
                errors.append(f"manifest_count_mismatch:{rel}:{entry['rows']}!={manifest[key]}")
    by_source = manifest.get("by_source")
    if isinstance(by_source, dict) and n_records is not None:
        if sum(by_source.values()) != n_records:
            errors.append(f"source_count_mismatch:{sum(by_source.values())}!={n_records}")
    source_stats = manifest.get("source_stats")
    corpus_path = os.path.join(out_dir, "v6_corpus.jsonl")
    corpus_sources: Counter = Counter()
    corpus_splits: Counter = Counter()
    corpus_split_tagged = 0
    if artifacts.get("v6_corpus.jsonl") and os.path.exists(corpus_path):
        with open(corpus_path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    errors.append("corpus_unparseable_line")
                    break
                corpus_sources[rec.get("source")] += 1
                split = (rec.get("meta") or {}).get("split")
                if split is not None:
                    corpus_split_tagged += 1
                    corpus_splits[split] += 1
    if isinstance(source_stats, dict) and source_stats:
        total = 0
        for name, st in sorted(source_stats.items()):
            acc = int(st.get("accepted_in_corpus") or 0)
            total += acc
            rec_source = st.get("source")
            if isinstance(by_source, dict) and rec_source is not None:
                if int(by_source.get(rec_source, 0)) != acc:
                    errors.append(f"source_count_mismatch:{name}:"
                                  f"by_source={by_source.get(rec_source, 0)}!=accepted={acc}")
            raw = int(st.get("raw_units") or 0)
            parts = (int(st.get("malformed") or 0) + int(st.get("filtered") or 0)
                     + int(st.get("rejected_total") or 0) + acc)
            if raw != parts:
                errors.append(f"source_accounting:{name}:raw_units={raw}"
                              f"!=malformed+filtered+rejected+accepted={parts}")
            if int(st.get("accepted_by_adapter") or 0) != acc + int(st.get("rejected_build") or 0):
                errors.append(f"source_accounting:{name}:accepted_by_adapter mismatch")
            if not st.get("inputs"):
                errors.append(f"source_inputs_missing:{name}")
            for inp in st.get("inputs") or []:
                if not inp.get("sha256"):
                    errors.append(f"input_hash_missing:{name}:{inp.get('path')}")
                if inp.get("bytes") is None:
                    errors.append(f"input_size_missing:{name}:{inp.get('path')}")
        if n_records is not None and total != n_records:
            errors.append(f"source_stats_total_mismatch:{total}!={n_records}")
        # The manifest's per-source counts must match the corpus's own counter.
        if corpus_sources:
            expected = {k: int(v) for k, v in (by_source or {}).items()}
            if dict(corpus_sources) != expected:
                errors.append(f"by_source_actual_mismatch:{dict(corpus_sources)}!={expected}")
    # Split membership must be identifiable inside the corpus file itself.
    # Older manifests have no output schema and no split tags; they are not
    # retro-actively failed, but a manifest that declares the tag must carry it.
    if (corpus_sources and n_records is not None
            and (corpus_split_tagged or manifest.get("output_schema"))):
        if corpus_split_tagged != n_records:
            errors.append(f"split_tag_missing:{corpus_split_tagged}!={n_records}")
        elif None not in (n_train, n_val):
            if corpus_splits.get("train", 0) != n_train:
                errors.append(f"split_count_mismatch:train="
                              f"{corpus_splits.get('train', 0)}!={n_train}")
            if corpus_splits.get("val", 0) != n_val:
                errors.append(f"split_count_mismatch:val="
                              f"{corpus_splits.get('val', 0)}!={n_val}")
    return {"ok": not errors, "errors": errors, "n_checked": len(checked),
            "checked": checked}


def _adapter_accepts(adapter, param: str) -> bool:
    try:
        return param in inspect.signature(adapter).parameters
    except (TypeError, ValueError):
        return False


def _input_inventory(paths: list[str], compute_hashes: bool) -> list[dict]:
    """Describe every raw input file: name, size, row count, optional SHA-256."""
    out: list[dict] = []
    for path in paths:
        entry: dict = {"path": os.path.basename(str(path)), "bytes": None,
                       "rows": None, "sha256": None}
        try:
            entry["bytes"] = os.path.getsize(path)
        except OSError:
            out.append(entry)
            continue
        if compute_hashes:
            entry["sha256"] = _sha256_file(path)
        try:
            entry["rows"] = _count_jsonl_rows(path)
        except OSError:
            pass
        out.append(entry)
    return out


def source_accounting_v6(entries: dict[str, dict]) -> list[str]:
    """Check each source's unit identity and cross-source totals.

    Every source declares an accounting basis. For line-oriented sources the
    unit is a non-empty JSONL line; for Pi it is one user turn. The identity is
    ``raw_units = malformed + filtered + rejected_total + accepted_in_corpus``
    and must hold exactly, so a silently dropped row cannot hide in the totals.
    """
    errors: list[str] = []
    for name, st in entries.items():
        total = (int(st.get("malformed", 0)) + int(st.get("filtered", 0))
                 + int(st.get("rejected_total", 0)) + int(st.get("accepted_in_corpus", 0)))
        if int(st.get("raw_units", 0)) != total:
            errors.append(f"source_accounting:{name}:raw_units={st.get('raw_units')}"
                          f"!=malformed+filtered+rejected+accepted={total}")
        if st.get("accepted_by_adapter") != (int(st.get("accepted_in_corpus", 0))
                                             + int(st.get("rejected_build", 0))):
            errors.append(f"source_accounting:{name}:accepted_by_adapter="
                          f"{st.get('accepted_by_adapter')}!=accepted+rejected_build="
                          f"{int(st.get('accepted_in_corpus', 0)) + int(st.get('rejected_build', 0))}")
        if sum((st.get("filter_reasons") or {}).values()) != int(st.get("filtered", 0)):
            errors.append(f"source_accounting:{name}:filter_reasons do not sum to filtered")
        if sum((st.get("reject_reasons") or {}).values()) != int(st.get("rejected_adapter", 0)):
            errors.append(f"source_accounting:{name}:reject_reasons do not sum to rejected_adapter")
    return errors


def build_v6(sources: dict[str, Any], seed: int = 7, val_ratio: float = 0.06,
             bench_cases_path: str | None = None,
             decisions: dict | None = None, catalog: dict | None = None,
             allow_fixture: bool = False,
             compute_input_hashes: bool = True) -> dict:
    """Build V6: adapt sources, validate, dedupe, group-split, tag partitions.

    Every source must carry ``dataset_id`` and, unless a decision is supplied,
    passes ``smf_license.assert_trainable`` (which refuses quarantined sources).

    Per-source accounting is recorded in ``source_stats``. Adapters that expose
    a ``stats`` parameter are instrumented; the identity
    ``raw_units = malformed + filtered + rejected + accepted`` is enforced.
    """
    decisions = decisions if decisions is not None else LIC.load_decisions()
    catalog = catalog if catalog is not None else LIC.load_catalog()
    records, rejected = [], []
    license_decisions: dict[str, dict] = {}
    source_stats: dict[str, dict] = {}
    for name, spec in sources.items():
        adapter = spec.get("adapter")
        if adapter is None:
            raise ValueError(f"no adapter for source {name}")
        dataset_id = spec.get("dataset_id")
        if not dataset_id:
            raise LIC.ProvenanceError(f"source {name!r} has no dataset_id")
        decision = spec.get("decision")
        if decision is None:
            decision = LIC.assert_trainable(dataset_id, revision=spec.get("revision"),
                                            catalog=catalog, decisions=decisions)
        else:
            decision = LIC.validate_decision(decision, spec.get("revision") or decision.get("revision") or "")
            if decision["decision"] == "QUARANTINE" or decision["decision"] not in LIC.APPROVING:
                raise LIC.LicenseError(f"{dataset_id}: status {decision['decision']} is not trainable")
            if decision.get("fixture") and not allow_fixture:
                raise LIC.LicenseError(f"{dataset_id}: fixture decision cannot enter a real corpus")
        license_decisions[dataset_id] = decision
        args = dict(spec.get("args", {}))
        args["license"] = decision
        stats: dict = {}
        tracked = _adapter_accepts(adapter, "stats")
        if tracked:
            args["stats"] = stats
        r, j = adapter(**args)
        records.extend(r)
        rejected.extend(j)
        input_paths = list(args.get("paths") or [])
        source_stats[name] = {
            "dataset_id": dataset_id,
            "source": spec.get("source") or spec.get("expected_source"),
            "revision": decision.get("revision"),
            "license": decision.get("license") or decision.get("declared_license"),
            "license_status": decision.get("decision"),
            "adapter": getattr(adapter, "__name__", str(adapter)),
            "source_type": args.get("source_type"),
            "accounting_basis": spec.get("accounting_basis") or (
                "terminal_segments" if args.get("name_map") is not None else "jsonl_rows"),
            "accounting_note": (
                "unit = terminal segment (user turn closed by assistant text, "
                "next user turn, or EOF); malformed_units=0 by construction, "
                "malformed JSONL lines are reported in malformed_lines"
                if args.get("name_map") is not None else
                "unit = non-empty JSONL row"),
            "input_schema": spec.get("input_schema"),
            "filtering_rules": list(spec.get("filtering_rules") or []),
            "inputs": _input_inventory(input_paths, compute_input_hashes),
            "stats_tracked": tracked,
            "raw_files": int(stats.get("raw_files", 0)),
            "raw_bytes": int(stats.get("raw_bytes", 0)),
            "raw_rows": int(stats.get("raw_rows", 0)),
            "raw_units": int(stats.get("raw_units", 0)),
            "raw_user_turns": int(stats.get("raw_user_turns", 0)),
            "malformed": int(stats.get("malformed", 0)),
            "malformed_lines": int(stats.get("malformed_lines", 0)),
            "malformed_reasons": dict(stats.get("malformed_reasons") or {}),
            "filtered": int(stats.get("filtered", 0)),
            "filtered_events": int(stats.get("filtered_events", 0)),
            "filter_reasons": dict(stats.get("filter_reasons") or {}),
            "rejected_adapter": int(stats.get("rejected", 0)),
            "reject_reasons": dict(stats.get("reject_reasons") or {}),
            "event_rejections": int(stats.get("rejected_events", 0)),
            "event_reject_reasons": dict(stats.get("event_reject_reasons") or {}),
            "duplicate_rejections_suppressed": int(stats.get("duplicate_rejections_suppressed", 0)),
            "accepted_by_adapter": int(stats.get("accepted_by_adapter", len(r))),
        }
    n_adapter_rejected = len(rejected)
    no_uid = [r for r in records if not (r.get("meta") or {}).get("record_uid")]
    for r in no_uid:
        rejected.append({"source": r["source"], "reason": "missing_record_uid",
                         "raw_id": str((r.get("meta") or {}).get("raw_id", ""))[:80]})
    records = [r for r in records if (r.get("meta") or {}).get("record_uid")]
    records, rej = dedupe_v6(records)
    rejected.extend(rej)
    for r in records:
        r.setdefault("meta", {})["partitions"] = record_partitions_v6(r)
    hard_rej = [r for r in records if validate_lifecycle_v6(r)]
    for r in hard_rej:
        rejected.append({"source": r["source"], "reason": "lifecycle_validation_failed",
                         "raw_id": str((r.get("meta") or {}).get("raw_id", ""))[:80],
                         "problems": validate_lifecycle_v6(r)[:3]})
    records = [r for r in records if not validate_lifecycle_v6(r)]
    # Attribute build-stage rejections (dedupe, lifecycle, missing uid) to the
    # source that produced them, then close each source's accounting identity.
    build_rej_by_source = Counter(x.get("source") for x in rejected[n_adapter_rejected:])
    accepted_by_source = Counter(r["source"] for r in records)
    for _name, st in source_stats.items():
        rec_source = st["source"]
        st["rejected_build"] = int(build_rej_by_source.get(rec_source, 0))
        st["rejected_total"] = int(st["rejected_adapter"]) + st["rejected_build"]
        st["accepted_in_corpus"] = int(accepted_by_source.get(rec_source, 0))
    train, val = split_v6(records, seed=seed, val_ratio=val_ratio)
    # The split must stay identifiable inside the single corpus file, not only
    # by which side file a record appears in.
    for r in train:
        r.setdefault("meta", {})["split"] = "train"
    for r in val:
        r.setdefault("meta", {})["split"] = "val"
    all_recs = train + val
    quality = behavior_coverage_v6(all_recs)
    cov_light = {k: quality[k] for k in ("records", "final_targets", "tool_call_targets",
                                         "ordinary_final_targets", "explicit_finish",
                                         "explicit_ask_user", "multi_step_records")}
    lifecycle = lifecycle_audit_v6(all_recs)
    contam = bench_contamination_v6(all_recs, bench_cases_path) if bench_cases_path else {
        "bench_cases": 0, "hits": [], "note": "bench cases path not provided"}
    tok = token_stats_v6(all_recs)
    partitions = {
        "partition_tags": sorted({p for r in all_recs for p in (r.get("meta", {}).get("partitions") or [])}),
        "counts": dict(Counter(p for r in all_recs for p in (r.get("meta", {}).get("partitions") or []))),
    }
    return {
        "train": train, "val": val, "records": all_recs,
        "quality": quality, "cov": cov_light, "lifecycle": lifecycle,
        "contamination": contam, "token_stats": tok, "partitions": partitions,
        "rejected": rejected, "plans": sampling_plans_v6(),
        "sources": sources, "license_decisions": license_decisions,
        "source_stats": source_stats,
        "by_source": dict(accepted_by_source),
    }
