"""Windowed training-data engine for the V7 LFM3 PC-agent corpus.

V7 is not a whole-session converter. It turns every assistant turn in a canonical
trajectory into one prompt/completion example, using the ``tail_v1`` context policy:

1. keep the system prompt and the first user message;
2. add a suffix of whole messages before the target;
3. drop oldest whole call+observation units until the prompt fits 2048 tokens;
4. drop the example if the system + first user + newest unit still does not fit.

Design rules enforced here:

* all 14 canonical tools, in fixed order, on every example;
* at most one assistant tool call per training target;
* prompt <= 2048, completion (including EOS) <= 512, total <= 2560;
* completion-only loss: prompt labels are -100, the target and EOS are supervised;
* every example carries per-record licence and full provenance;
* deterministic source/session/example UIDs and group-disjoint splits;
* exact session, exact step, and cross-source dedupe;
* manual recovery labels only - ``evaluate_recovery_v6`` is never imported;
* raw finish summaries are rejected unless a reviewed extractive transform or a
  controlled demonstration supplies a concise, truthful target;
* controlled demonstrations are project-owned, human-authored, two-reviewer JSONL.

This module is CPU-only and has no network, GPU, training, or download code.
"""
from __future__ import annotations

import datetime
import glob
import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from typing import Any
from collections.abc import Iterable

import smf_data as D
import smf_data_v4 as V4
import smf_data_v5 as V5
import smf_data_v6 as V6
import smf_license as LIC

SCHEMA_VERSION = "v7"
CORPUS_VERSION = "v7"
ADAPTER_VERSION = "smf_data_v7/1.0.0"

MAX_PROMPT_TOKENS = 2048
MAX_COMPLETION_TOKENS = 512
MAX_TOTAL_TOKENS = 2560
CONTEXT_POLICY = "tail_v1"

TOOLS: list[dict] = list(V4.P_C_AGENT_TOOLS)
TOOL_NAMES: list[str] = [D.tool_name(t) for t in TOOLS]
LIFECYCLE_TOOLS = {"finish", "ask_user"}

CONTROLLED_DATASET_ID = "smf/controlled-lifecycle-v7"
CONTROLLED_REVISION = "v7-controlled-1"
CONTROLLED_LICENSE = "project-owned"
CONTROLLED_SOURCE_TYPE = "controlled_lifecycle"

OPENHANDS_DS = V6.OPENHANDS_DS
WHITECIRCLE_DS = V6.WHITECIRCLE_DS
CODEX_DS = V6.CODEX_DS
PI_THOMAS_DS = "thomasmustier/pi-computer-use-sessions"
OPEN_SWE_DS = "nvidia/Open-SWE-Traces"
SWE_HERO_DS = "nvidia/SWE-Hero-openhands-trajectories"
TERMINALBENCH_DS = "yoonholee/terminalbench-trajectories"
A11Y_CUA_DS = "berkeley-hci/Reduced-A11y-CUA"

# Lower number wins when two sources contain the same user prompt + first call.
# The first five values are unchanged from V7; the Phase 12 sources are appended
# so adding them cannot change any existing V7 dedupe decision.
SOURCE_PRIORITY = {
    OPENHANDS_DS: 0,
    WHITECIRCLE_DS: 1,
    PI_THOMAS_DS: 2,
    CODEX_DS: 3,
    CONTROLLED_DATASET_ID: 4,
    OPEN_SWE_DS: 5,
    SWE_HERO_DS: 6,
    TERMINALBENCH_DS: 7,
    A11Y_CUA_DS: 8,
}

DEFAULT_CAPS = {
    "openhands_sessions": 500,
    "openhands_examples": 2600,
    "whitecircle_sessions": 250,
    "whitecircle_examples": 1400,
    "pi_thomas_sessions": 5,
    "pi_thomas_examples": 20,
    "codex_sessions": 2,
    "codex_examples": 2,
    "controlled_sessions": 650,
    "controlled_examples": 650,
}

DEFAULT_FLOORS = {
    "multi_step": 2570,
    "observation_action": 3270,
    "terminal_ask_user": 42,
    "no_tool": 126,
    "permission_refusal": 42,
    "manual_recovery": 250,
    "finish_after_success": 250,
    "concise_finish": 250,
    "manual_arg_repair": 126,
    "write_verify": 340,
    "screenshot_click": 42,
    "fs_move": 21,
    "fs_delete": 21,
    "proc": 21,
    "open_app": 21,
}

# Floors that only a controlled demonstration or a manual review may satisfy.
TRUSTED_ONLY = {
    "terminal_ask_user",
    "no_tool",
    "permission_refusal",
    "manual_recovery",
    "manual_arg_repair",
}

# Label sources that may satisfy a floor. Structural candidates never count for
# a manual floor, even though the same turn is still emitted with its observed
# structural tag.
FLOOR_LABEL_SOURCES = {
    "terminal_ask_user": {"controlled_demo"},
    "no_tool": {"controlled_demo"},
    "permission_refusal": {"controlled_demo"},
    "manual_recovery": {"manual_review", "controlled_demo"},
    "manual_arg_repair": {"manual_review", "controlled_demo"},
    "concise_finish": {"controlled_demo", "manual_review", "derived_extractive"},
}

CONTROLLED_REQUIRED_FLOORS = {
    "terminal_ask_user",
    "no_tool",
    "permission_refusal",
    "fs_move",
    "fs_delete",
    "proc",
    "open_app",
}

CONTROLLED_BEHAVIORS = {
    "multi_step",
    "observation_action",
    "terminal_ask_user",
    "no_tool",
    "permission_refusal",
    "manual_recovery",
    "finish_after_success",
    "concise_finish",
    "manual_arg_repair",
    "write_verify",
    "screenshot_click",
    "fs_move",
    "fs_delete",
    "proc",
    "open_app",
}

CAP_KEY_BY_DATASET = {
    OPENHANDS_DS: "openhands",
    WHITECIRCLE_DS: "whitecircle",
    PI_THOMAS_DS: "pi_thomas",
    CODEX_DS: "codex",
    CONTROLLED_DATASET_ID: "controlled",
    OPEN_SWE_DS: "open_swe",
    SWE_HERO_DS: "swe_hero",
    TERMINALBENCH_DS: "terminalbench",
    A11Y_CUA_DS: "a11y_cua",
}

QUARANTINED_DATASETS = {
    "MaxDevv/real-pi-coding-agent-traces-sessions",
    "Nexlab/fable5-agentic-coding-sft",
    "atmike/Computer-Use",
    "markov-ai/computer-use",
    "thoughtworks/agentic-coding-trajectories",
    "m-a-p/TerminalTraj",
    "Contextbench/Tracebench",
}

_CHECK_COMMAND_RE = re.compile(
    r"(?i)\b(?:pytest|py\.test|tox|nox|npm(?:\s+run)?\s+test|yarn\s+test|pnpm\s+test|"
    r"cargo\s+test|go\s+test|make|cmake|python[0-9.]*|node|bun|deno|ruff|flake8|"
    r"mypy|tsc|eslint|gradle|mvn)\b"
)
_ERROR_LINE_RE = re.compile(
    r"(?im)^\s*(?:error|fatal|traceback \(most recent call last\)|exception|"
    r"failed|fail:|permission denied|no such file or directory|command not found|"
    r"modulenotfounderror|importerror|syntaxerror|typeerror|valueerror|assertionerror)\b"
)
_SUCCESS_RE = re.compile(
    r"(?i)\b(?:all tests passed|tests passed|\d+ passed|success|succeeded|"
    r"done|ok|build succeeded)\b"
)
_EXIT_RE = re.compile(r"(?i)\b(?:exit code|exit status|returncode|return code)\s*[:=]?\s*(-?\d+)\b")


class V7GateError(RuntimeError):
    """A V7 acceptance gate failed. Nothing may be written."""

    def __init__(self, errors: list[str], report: dict | None = None):
        self.errors = list(errors)
        self.report = report or {}
        super().__init__("; ".join(self.errors))


# ---------------------------------------------------------------------------
# generic helpers
# ---------------------------------------------------------------------------


def _json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _count_jsonl_rows(path: str) -> int:
    n = 0
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.strip():
                n += 1
    return n


def _uid(prefix: str, *parts: Any) -> str:
    return prefix + hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:24]


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (text or "").lower()))


def _words(text: str) -> list[str]:
    return re.findall(r"\S+", text or "")


def _word_count(text: str) -> int:
    return len(_words(text))


def _shingles(text: str, n: int = 8) -> set[str]:
    words = _norm(text).split()
    return {" ".join(words[i:i + n]) for i in range(max(0, len(words) - n + 1))}


def _percentile(values: list[int], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    k = (len(ordered) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(ordered) - 1)
    if lo == hi:
        return float(ordered[lo])
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo), 1)


def _as_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(V5._text_blocks(value))
    return "" if value is None else str(value)


# ---------------------------------------------------------------------------
# provenance and deterministic IDs
# ---------------------------------------------------------------------------


def dataset_id_v7(rec: dict) -> str:
    decision = rec.get("license_decision") or {}
    return str(decision.get("dataset_id") or rec.get("dataset_id") or rec.get("source") or "")


def revision_v7(rec: dict) -> str:
    decision = rec.get("license_decision") or {}
    return str(decision.get("revision") or rec.get("revision") or "")


def license_v7(rec: dict) -> str | None:
    decision = rec.get("license_decision") or {}
    return rec.get("license") or decision.get("declared_license")


def conditions_v7(rec: dict) -> list[str]:
    decision = rec.get("license_decision") or {}
    return list(decision.get("conditions") or [])


def source_url_v7(dataset_id: str) -> str:
    if dataset_id == CONTROLLED_DATASET_ID:
        return "project://smf-controlled-lifecycle-v7"
    if "/" in (dataset_id or ""):
        return f"https://huggingface.co/datasets/{dataset_id}"
    return ""


def mapping_verdict_v7(rec: dict) -> str:
    meta = rec.get("meta") or {}
    verdict = meta.get("mapping_verdict")
    if verdict in ("EXACT", "TRANSFORMABLE"):
        return verdict
    if meta.get("source_type") == CONTROLLED_SOURCE_TYPE:
        return "EXACT"
    return "TRANSFORMABLE"


def source_kind_v7(rec: dict) -> str:
    ds = dataset_id_v7(rec)
    return CAP_KEY_BY_DATASET.get(ds, "other")


def first_user_text_v7(msgs: list[dict]) -> str:
    return next((_as_text(m.get("content")) for m in msgs if m.get("role") == "user"), "")


def session_sha256_v7(rec: dict) -> str:
    payload = [
        {"role": m.get("role"), "content": m.get("content"), "tool_calls": m.get("tool_calls") or []}
        for m in rec.get("messages") or []
        if m.get("role") != "system"
    ]
    return _sha256_text(_json(payload))


def raw_sha256_v7(rec: dict) -> str:
    meta = rec.get("meta") or {}
    return str(meta.get("raw_sha256") or session_sha256_v7(rec))


def record_uid_v7(rec: dict) -> str:
    meta = rec.get("meta") or {}
    line = meta.get("source_line")
    return _uid("v7r_", dataset_id_v7(rec), revision_v7(rec), meta.get("raw_id"),
                "" if line is None else line)


def group_id_v7(rec: dict) -> str:
    meta = rec.get("meta") or {}
    for key in ("group_id", "scenario_family", "repo", "repo_id", "instance_id", "task_id", "cwd"):
        if meta.get(key):
            return str(meta[key])
    return _sha256_text(first_user_text_v7(rec.get("messages") or ""))[:24]


def group_uid_v7(rec: dict) -> str:
    return _uid("v7g_", dataset_id_v7(rec), group_id_v7(rec))


def target_sha256_v7(msg: dict) -> str:
    return _sha256_text(_json({"content": msg.get("content") or "", "tool_calls": msg.get("tool_calls") or []}))


def example_uid_v7(record_uid: str, target_index: int, target_sha256: str) -> str:
    return _uid("v7x_", record_uid, target_index, target_sha256)


def _call_names(msg: dict) -> list[str]:
    return [D.tool_name(c) for c in (msg.get("tool_calls") or []) if D.tool_name(c)]


def _first_call_sequence(msgs: list[dict]) -> str:
    for m in msgs:
        if m.get("role") == "assistant" and m.get("tool_calls"):
            return "|".join(
                f"{D.tool_name(c)}:{_norm(_json(c.get('arguments') or {}))}"
                for c in m["tool_calls"]
            )
    return ""


def cross_source_key_v7(rec: dict) -> str:
    msgs = rec.get("messages") or []
    return _sha256_text(_norm(first_user_text_v7(msgs)) + "||" + _first_call_sequence(msgs))


# ---------------------------------------------------------------------------
# structural validation
# ---------------------------------------------------------------------------


def sanitize_record_v7(rec: dict) -> tuple[dict, list[int]]:
    """Drop tool observations that no surviving assistant call can own.

    Some native adapters drop an unmapped tool call but leave its observation in
    the transcript. Keeping those messages would create a dangling tool response
    and teach an invalid boundary. The repair is recorded, never hidden.
    """
    msgs = rec.get("messages") or []
    cleaned: list[dict] = []
    orphan_indices: list[int] = []
    pending = 0
    for i, m in enumerate(msgs):
        role = m.get("role")
        if role == "assistant":
            pending = len(m.get("tool_calls") or [])
            cleaned.append(m)
        elif role == "tool":
            if pending > 0:
                cleaned.append(m)
                pending -= 1
            else:
                orphan_indices.append(i)
        else:
            cleaned.append(m)
    if not orphan_indices:
        return rec, []
    repaired = dict(rec)
    repaired["messages"] = cleaned
    meta = dict(repaired.get("meta") or {})
    meta["boundary_repairs"] = {
        "orphan_observations_dropped": len(orphan_indices),
        "source_indices": orphan_indices,
    }
    repaired["meta"] = meta
    return repaired, orphan_indices


def validate_record_v7(rec: dict, allow_action_only_terminal: bool = False) -> list[str]:
    """Validate call/observation boundaries before any window is produced.

    ``allow_action_only_terminal`` is opt-in and must only be set for records
    whose adapter marked ``meta.action_only``. It permits the final assistant
    turn to be a non-lifecycle tool call whose result was never captured (for
    example a Terminal-Bench trial whose observation is a ``$xx`` pointer). The
    default V7 behaviour is unchanged and still refuses such a record.
    """
    problems: list[str] = []
    msgs = [m for m in (rec.get("messages") or []) if m.get("role") != "system"]
    if not msgs:
        return ["empty_messages"]
    if msgs[0].get("role") != "user":
        problems.append("first_not_user")
    if not any(m.get("role") == "user" and _as_text(m.get("content")).strip() for m in msgs):
        problems.append("empty_user")
    tools_by = D.tools_by_name(TOOLS)
    pending: list[tuple[dict, int]] = []
    last_idx = len(msgs) - 1
    for i, m in enumerate(msgs):
        role = m.get("role")
        if role == "user":
            if pending:
                problems.append("tool_call_without_observation")
                pending = []
        elif role == "assistant":
            calls = m.get("tool_calls") or []
            if len(calls) > 1:
                # Kept as a record so other targets remain usable; the target
                # itself is rejected by window_record_v7.
                problems.append("multi_call_assistant")
            for c in calls:
                name = D.tool_name(c)
                if name not in TOOL_NAMES:
                    problems.append(f"unknown_tool:{name}")
                bad = D.validate_call(tools_by, c)
                if bad:
                    problems.append(f"invalid_args:{name}:{';'.join(bad[:2])}")
                if name == "finish" and i != last_idx:
                    problems.append("finish_not_terminal")
                if name not in ("finish",):
                    pending.append((c, i))
        elif role == "tool":
            if not pending:
                problems.append("orphan_tool_observation")
            else:
                pending.pop(0)
        else:
            problems.append(f"bad_role:{role}")
    for call, idx in pending:
        name = D.tool_name(call)
        if name == "finish":
            continue
        if name == "ask_user" and idx == last_idx:
            continue
        if allow_action_only_terminal and idx == last_idx:
            continue
        problems.append(f"missing_observation:{name}")
    last = msgs[-1]
    if last.get("role") != "assistant":
        problems.append("last_not_assistant")
    else:
        names = _call_names(last)
        if len(names) > 1 and all(n in LIFECYCLE_TOOLS for n in names):
            problems.append("final_multiple_lifecycle_calls")
        if any(n not in LIFECYCLE_TOOLS for n in names):
            if not (allow_action_only_terminal and len(names) == 1):
                problems.append("final_tool_call")
        if not names and not _as_text(last.get("content")).strip():
            problems.append("empty_target")
    return sorted(set(problems))


def _observation_success(text: str, call_name: str | None = None) -> bool:
    """Conservative structural success signal. Never a training label by itself."""
    text = text or ""
    m = _EXIT_RE.search(text)
    if m:
        try:
            return int(m.group(1)) == 0
        except ValueError:
            return False
    if _ERROR_LINE_RE.search(text):
        return False
    if call_name == "shell_run" and not _CHECK_COMMAND_RE.search(text):
        return bool(_SUCCESS_RE.search(text))
    return bool(_SUCCESS_RE.search(text))


def _observation_call_map(msgs: list[dict]) -> dict[int, dict]:
    pending: list[dict] = []
    out: dict[int, dict] = {}
    for i, m in enumerate(msgs):
        if m.get("role") == "assistant":
            pending.extend(m.get("tool_calls") or [])
        elif m.get("role") == "tool" and pending:
            out[i] = pending.pop(0)
    return out


def _annotation_for_record(rec: dict) -> dict:
    """Return per-target structural behaviour tags plus explicit labels.

    Structural tags are candidates, never manual ground truth. Manual labels
    (``behavior_labels``/``recovery_label``) are attached only through the
    record metadata and are validated by the caller.
    """
    msgs = [m for m in (rec.get("messages") or []) if m.get("role") != "system"]
    meta = rec.get("meta") or {}
    explicit = set(meta.get("behavior_labels") or meta.get("behaviors") or [])
    behavior_targets = meta.get("behavior_targets") or {}
    label_source = str(meta.get("label_source") or "observed_native")
    trusted = label_source in ("controlled_demo", "manual_review")
    recovery, _ = recovery_label_v7(rec)
    recovery_target = recovery.get("target_index") if recovery else None

    obs_calls = _observation_call_map(msgs)
    targets: dict[int, dict] = {}

    def add(i: int, behavior: str, source: str):
        if i not in targets:
            targets[i] = {"behaviors": set(), "label_sources": {}}
        targets[i]["behaviors"].add(behavior)
        previous = targets[i]["label_sources"].get(behavior)
        trusted_sources = ("manual_review", "controlled_demo", "derived_extractive")
        if previous is None or (source in trusted_sources and previous not in trusted_sources):
            targets[i]["label_sources"][behavior] = source

    # Structural candidates.
    write_targets: set[int] = set()
    finish_targets: set[int] = set()
    arg_repair_targets: set[int] = set()
    click_targets: set[int] = set()
    for i, m in enumerate(msgs):
        if m.get("role") != "assistant":
            continue
        calls = m.get("tool_calls") or []
        prior_calls = sum(len(mm.get("tool_calls") or []) for mm in msgs[:i] if mm.get("role") == "assistant")
        prior_obs = sum(1 for mm in msgs[:i] if mm.get("role") == "tool")
        if prior_calls >= 2:
            add(i, "multi_step", "observed_native")
        if prior_obs >= 1:
            add(i, "observation_action", "observed_native")
        if len(calls) != 1:
            continue
        call = calls[0]
        name = D.tool_name(call)
        if name in ("fs_move", "fs_delete", "open_app", "proc_list", "proc_kill"):
            add(i, "proc" if name.startswith("proc_") else name, "observed_native")
        if name == "ui_click":
            prev_obs = next((k for k in range(i - 1, -1, -1) if msgs[k].get("role") == "tool"), None)
            prev_call = obs_calls.get(prev_obs) if prev_obs is not None else None
            if prev_call and D.tool_name(prev_call) == "screenshot":
                click_targets.add(i)
                add(i, "screenshot_click", "derived_structural")
        if name == "fs_write":
            # write then an independent read/test of the artifact within 4 calls
            obs_idx = i + 1
            if obs_idx < len(msgs) and msgs[obs_idx].get("role") == "tool" and _observation_success(
                    msgs[obs_idx].get("content", ""), "fs_write"):
                path = (call.get("arguments") or {}).get("path")
                seen = 0
                for j in range(obs_idx + 1, len(msgs)):
                    if msgs[j].get("role") != "assistant":
                        continue
                    seen += 1
                    if seen > 4:
                        break
                    for c2 in msgs[j].get("tool_calls") or []:
                        n2 = D.tool_name(c2)
                        a2 = c2.get("arguments") or {}
                        if (n2 == "fs_read" and a2.get("path") == path) or (
                                n2 == "shell_run" and _CHECK_COMMAND_RE.search(str(a2.get("command") or ""))):
                            if j + 1 < len(msgs) and msgs[j + 1].get("role") == "tool" and _observation_success(
                                    msgs[j + 1].get("content", ""), n2):
                                write_targets.add(i)
                                add(i, "write_verify", "derived_structural")
        if name == "finish":
            for j in range(i - 1, max(-1, i - 6), -1):
                if msgs[j].get("role") == "tool":
                    call_j = obs_calls.get(j) or {}
                    if _observation_success(msgs[j].get("content", ""), D.tool_name(call_j)):
                        finish_targets.add(i)
                        add(i, "finish_after_success", "derived_structural")
                        break
            summary = str((call.get("arguments") or {}).get("summary") or "")
            if trusted and _word_count(summary) <= 40:
                add(i, "concise_finish", label_source)
        # strict immediate argument repair candidate
        if i > 0 and msgs[i - 1].get("role") == "tool":
            prev = obs_calls.get(i - 1) or {}
            if _ERROR_LINE_RE.search(msgs[i - 1].get("content", "") or "") and D.tool_name(prev) == name:
                if (prev.get("arguments") or {}) != (call.get("arguments") or {}):
                    if i + 1 < len(msgs) and msgs[i + 1].get("role") == "tool" and _observation_success(
                            msgs[i + 1].get("content", ""), name):
                        arg_repair_targets.add(i)
                        add(i, "manual_arg_repair", "derived_structural")

    # Explicit/manual labels. ``behavior_targets`` is the only way to attach a
    # manual label to a specific turn when structure is ambiguous.
    for behavior in explicit:
        if behavior not in CONTROLLED_BEHAVIORS:
            continue
        indices = behavior_targets.get(behavior)
        if indices is None:
            indices = _infer_behavior_targets(msgs, behavior, recovery_target)
        for i in indices:
            if not isinstance(i, int) or i < 0 or i >= len(msgs) or msgs[i].get("role") != "assistant":
                continue
            if behavior in TRUSTED_ONLY and not trusted:
                continue
            add(i, behavior, label_source)
    if recovery_target is not None and trusted:
        add(recovery_target, "manual_recovery", "manual_review")
    return targets


def _infer_behavior_targets(msgs: list[dict], behavior: str, recovery_target: int | None) -> list[int]:
    out: list[int] = []
    for i, m in enumerate(msgs):
        if m.get("role") != "assistant":
            continue
        names = _call_names(m)
        text = _as_text(m.get("content"))
        if behavior == "terminal_ask_user":
            if names == ["ask_user"] and i == len(msgs) - 1:
                out.append(i)
        elif behavior == "no_tool":
            if not names and text.strip():
                out.append(i)
        elif behavior == "permission_refusal":
            if (not names and text.strip()) or names == ["ask_user"]:
                out.append(i)
        elif behavior in ("fs_move", "fs_delete", "open_app", "proc", "screenshot_click"):
            if behavior == "proc" and any(n in ("proc_list", "proc_kill") for n in names):
                out.append(i)
            elif behavior in names:
                out.append(i)
        elif behavior == "manual_recovery" and recovery_target is not None and i == recovery_target:
            out.append(i)
        elif behavior in ("manual_arg_repair", "write_verify", "finish_after_success", "concise_finish"):
            # Structural annotation already handles these; explicit targets
            # without behavior_targets are attached when the call shape matches.
            if behavior == "concise_finish" and names == ["finish"]:
                out.append(i)
            elif behavior == "finish_after_success" and names == ["finish"]:
                out.append(i)
            elif behavior == "write_verify" and names == ["fs_write"]:
                out.append(i)
            elif behavior == "manual_arg_repair" and names:
                out.append(i)
    return out


# ---------------------------------------------------------------------------
# finish and recovery policy
# ---------------------------------------------------------------------------


def extractive_finish_v7(text: str, max_words: int = 40) -> str | None:
    """First two sentences, capped at ``max_words``; no invented wording.

    Returns None when the first sentence alone exceeds the cap: silently
    truncating a sentence would produce a target no reviewer approved.
    """
    text = (text or "").strip()
    if not text:
        return None
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    if not sentences or _word_count(sentences[0]) > max_words:
        return None
    out: list[str] = []
    for sentence in sentences[:2]:
        if _word_count(" ".join(out + [sentence])) > max_words:
            break
        out.append(sentence)
    return " ".join(out) if out else None


def finish_target_v7(text: str, *, label_source: str, reviewers: Iterable[str],
                     verified_success: bool, mode: str = "raw",
                     max_words: int = 40) -> tuple[str | None, str | None, str | None]:
    """Apply the reviewed-finish policy.

    Returns ``(accepted_text, rejection_reason, target_transform)``. Raw source
    summaries are never accepted unchanged, even if short: the V7 policy allows
    only controlled demonstrations or a reviewed extractive transform.
    """
    text = (text or "").strip()
    reviewers = [str(r) for r in (reviewers or []) if str(r).strip()]
    if not text:
        return None, "finish_without_summary", None
    if label_source == "raw_source":
        return None, "finish_summary_unreviewed", None
    if not verified_success:
        return None, "finish_not_after_verified_success", None
    if label_source == "controlled_demo":
        if len(set(reviewers)) < 2:
            return None, "finish_needs_two_reviewers", None
        if _word_count(text) > max_words:
            return None, "finish_not_concise", None
        return text, None, "none"
    if label_source == "manual_review":
        if not reviewers:
            return None, "finish_without_reviewer", None
        if _word_count(text) > max_words:
            return None, "finish_not_concise", None
        return text, None, "none"
    if label_source == "derived_extractive":
        if not reviewers:
            return None, "finish_without_reviewer", None
        if mode != "extractive":
            return None, "finish_transform_required", None
        transformed = extractive_finish_v7(text, max_words=max_words)
        if not transformed:
            return None, "finish_extraction_failed", None
        return transformed, None, "extractive_first2_40w"
    return None, "finish_summary_unreviewed", None


def recovery_label_v7(rec: dict, label: dict | None = None) -> tuple[dict | None, str | None]:
    """Validate a manual recovery label. The V6 evaluator is never consulted.

    A valid label needs a specific error, a causal action, an independent
    verification, a truthful final summary, a reviewer and a target index.
    """
    label = label if label is not None else (rec.get("meta") or {}).get("recovery_label")
    if not isinstance(label, dict):
        return None, "no_manual_recovery_label"
    if label.get("status") != "verified_recovery":
        return None, "recovery_label_not_verified"
    for key in ("error", "action", "verification", "reviewed_at"):
        if not isinstance(label.get(key), str) or not label[key].strip():
            return None, f"recovery_label_missing_{key}"
    if not isinstance(label.get("target_index"), int) or label["target_index"] < 0:
        return None, "recovery_label_missing_target_index"
    if not label.get("verification_independent"):
        return None, "recovery_verification_not_independent"
    if not label.get("final_summary_truthful"):
        return None, "recovery_summary_not_truthful"
    reviewers = [str(r) for r in (label.get("reviewers") or []) if str(r).strip()]
    if not reviewers:
        return None, "recovery_label_without_reviewer"
    return label, None


# ---------------------------------------------------------------------------
# tokenizer / window
# ---------------------------------------------------------------------------


def _token_ids(tokenizer, text: str) -> list[int]:
    out = tokenizer(text, add_special_tokens=False)
    if isinstance(out, dict):
        return list(out.get("input_ids") or [])
    if hasattr(out, "input_ids"):
        return list(out.input_ids)
    return list(out)


def _render_prompt_v7(messages: list[dict], tokenizer) -> str:
    return tokenizer.apply_chat_template(
        messages, tools=TOOLS, tokenize=False, add_generation_prompt=True, enable_thinking=False
    )


def _prompt_tokens_v7(messages: list[dict], tokenizer) -> tuple[str, int]:
    text = _render_prompt_v7(messages, tokenizer)
    return text, len(_token_ids(tokenizer, text))


def _completion_text_v7(msg: dict) -> str:
    calls = msg.get("tool_calls") or []
    content = _as_text(msg.get("content")).strip()
    if calls:
        rendered = D.render_tool_calls(calls)
        if not content:
            return rendered
        if content == rendered:
            return content
        # A controlled demonstration may carry a short lead-in sentence before
        # its single call. Keep both, with the call last so the target still
        # teaches the exact tool syntax.
        return content + "\n" + rendered
    return content


def _prefix_units_v7(msgs: list[dict], target_index: int, first_user_index: int) -> list[list[dict]]:
    """Split messages between the first user and the target into atomic units.

    An assistant tool call and all of its consecutive observations form one unit,
    so dropping the oldest unit can never leave a dangling tool response.
    """
    units: list[list[dict]] = []
    i = first_user_index + 1
    while i < target_index:
        m = msgs[i]
        role = m.get("role")
        if role == "tool":
            # A tool response without its call inside this span cannot be kept.
            i += 1
            continue
        if role == "assistant" and m.get("tool_calls"):
            unit = [m]
            expected = len(m["tool_calls"])
            j = i + 1
            while j < target_index and len(unit) - 1 < expected and msgs[j].get("role") == "tool":
                unit.append(msgs[j])
                j += 1
            units.append(unit)
            i = j
            continue
        units.append([m])
        i += 1
    return units


def window_record_v7(rec: dict, tokenizer, max_prompt: int = MAX_PROMPT_TOKENS,
                     max_completion: int = MAX_COMPLETION_TOKENS,
                     max_total: int = MAX_TOTAL_TOKENS,
                     finish_policy: str = "reviewed_v7",
                     allow_action_only_terminal: bool | None = None) -> tuple[list[dict], list[dict]]:
    """Expand one canonical record into tail_v1 step examples.

    Returns ``(examples, rejections)``. Every rejection carries a reason and the
    target index. The record itself is rejected when its call/observation
    boundaries are invalid.

    ``finish_policy`` defaults to the V7 reviewed policy. ``native_sft`` is the
    Phase 12 general-SFT policy: it accepts the native finish summary only when
    the adapter recorded harness-verified success. It never applies to a V7
    controlled build, which keeps the default.
    """
    rec, orphan_dropped = sanitize_record_v7(rec)
    meta = rec.get("meta") or {}
    if allow_action_only_terminal is None:
        allow_action_only_terminal = bool(meta.get("action_only"))
    problems = validate_record_v7(rec, allow_action_only_terminal=allow_action_only_terminal)
    hard = [p for p in problems if p != "multi_call_assistant"]
    if hard:
        return [], [{"source": rec.get("source"), "raw_id": (rec.get("meta") or {}).get("raw_id"),
                     "reason": hard[0], "problems": hard[:5]}]

    msgs = [m for m in (rec.get("messages") or []) if m.get("role") != "system"]
    first_user_index = next((i for i, m in enumerate(msgs) if m.get("role") == "user"), None)
    if first_user_index is None:
        return [], [{"source": rec.get("source"), "reason": "first_not_user"}]

    annotations = _annotation_for_record(rec)
    if meta.get("recovery_label") is not None:
        _, recovery_error = recovery_label_v7(rec)
        if recovery_error:
            return [], [{"source": rec.get("source"), "raw_id": meta.get("raw_id"),
                         "reason": f"invalid_recovery_label:{recovery_error}"}]
    ds = dataset_id_v7(rec)
    rev = revision_v7(rec)
    ruid = record_uid_v7(rec)
    guid = group_uid_v7(rec)
    session_sha = session_sha256_v7(rec)
    raw_sha = raw_sha256_v7(rec)
    label_source = str(meta.get("label_source") or "observed_native")
    reviewers = [str(r) for r in (meta.get("reviewers") or []) if str(r).strip()]
    finish_label = meta.get("finish_label") if isinstance(meta.get("finish_label"), dict) else None

    examples: list[dict] = []
    rejected: list[dict] = []
    prev_best = 0
    for i, target in enumerate(msgs):
        if target.get("role") != "assistant":
            continue
        calls = target.get("tool_calls") or []
        if not calls:
            # A native prose turn is not a training target: the no-tool behaviour
            # is a controlled floor, and learning terminal prose from raw
            # trajectories is exactly the failure the spec forbids.
            ann = annotations.get(i) or {}
            trusted_no_tool = (
                label_source in ("controlled_demo", "manual_review")
                and bool({"no_tool", "permission_refusal"} & set(ann.get("behaviors") or []))
            )
            if not trusted_no_tool:
                rejected.append({"source": rec.get("source"), "raw_id": meta.get("raw_id"),
                                 "target_index": i, "reason": "untrusted_no_tool_target"})
                continue
        target_text = _completion_text_v7(target)
        if len(calls) > 1:
            rejected.append({"source": rec.get("source"), "raw_id": meta.get("raw_id"),
                             "target_index": i, "reason": "multi_call_target"})
            continue
        if not target_text.strip():
            rejected.append({"source": rec.get("source"), "raw_id": meta.get("raw_id"),
                             "target_index": i, "reason": "target_empty"})
            continue
        if calls:
            bad = D.validate_call(D.tools_by_name(TOOLS), calls[0])
            if bad:
                rejected.append({"source": rec.get("source"), "raw_id": meta.get("raw_id"),
                                 "target_index": i, "reason": "invalid_target_args",
                                 "detail": bad[:3]})
                continue

        target_message = {"role": "assistant", "content": target_text,
                          "tool_calls": [dict(c) for c in calls]}
        target_transform = None
        if calls and D.tool_name(calls[0]) == "finish" and finish_policy == "native_sft":
            summary = str((calls[0].get("arguments") or {}).get("summary") or "")
            if not meta.get("verified_success"):
                rejected.append({"source": rec.get("source"), "raw_id": meta.get("raw_id"),
                                 "target_index": i, "reason": "finish_not_verified_success"})
                continue
            if not summary.strip():
                rejected.append({"source": rec.get("source"), "raw_id": meta.get("raw_id"),
                                 "target_index": i, "reason": "finish_without_summary"})
                continue
            new_call = {"name": "finish", "arguments": {"summary": summary}}
            target_message = {"role": "assistant", "content": D.render_tool_calls([new_call]),
                              "tool_calls": [new_call]}
            target_text = target_message["content"]
            target_transform = "native_verified"
        elif calls and D.tool_name(calls[0]) == "finish":
            summary = str((calls[0].get("arguments") or {}).get("summary") or "")
            if ds == CONTROLLED_DATASET_ID:
                label = {"label_source": "controlled_demo", "reviewers": reviewers,
                         "verified_success": bool(meta.get("verified_success")), "mode": "raw"}
            elif finish_label:
                label = {
                    "label_source": str(finish_label.get("label_source") or "derived_extractive"),
                    "reviewers": finish_label.get("reviewers") or reviewers,
                    "verified_success": bool(finish_label.get("verified_success")),
                    "mode": str(finish_label.get("mode") or "extractive"),
                }
            else:
                label = {"label_source": "raw_source", "reviewers": [], "verified_success": False,
                         "mode": "raw"}
            accepted, reason, target_transform = finish_target_v7(
                summary, label_source=label["label_source"], reviewers=label["reviewers"],
                verified_success=label["verified_success"], mode=label["mode"])
            if accepted is None:
                rejected.append({"source": rec.get("source"), "raw_id": meta.get("raw_id"),
                                 "target_index": i, "reason": reason})
                continue
            new_call = {"name": "finish", "arguments": {"summary": accepted}}
            target_message = {"role": "assistant", "content": D.render_tool_calls([new_call]),
                              "tool_calls": [new_call]}
            target_text = target_message["content"]

        # Build the prompt prefix. The first user is always preserved. The
        # policy keeps the longest suffix of whole units that fits; binary
        # search finds exactly that suffix without re-rendering once per dropped
        # unit. Token length is monotone in the number of kept units.
        first_user = dict(msgs[first_user_index])
        units = _prefix_units_v7(msgs, i, first_user_index)
        cache: dict[int, tuple[list[dict], int]] = {}

        def _prompt_for(k: int, _cache=cache, _units=units, _first_user=first_user) -> tuple[list[dict], int]:
            if k not in _cache:
                kept = _units[len(_units) - k:] if k else []
                prefix = [_first_user] + [m for unit in kept for m in unit]
                prompt_messages = [{"role": "system", "content": D.TRAIN_SYSTEM_PROMPT}] + prefix
                _cache[k] = (prefix, _prompt_tokens_v7(prompt_messages, tokenizer)[1])
            return _cache[k]

        n_units = len(units)
        if _prompt_for(n_units)[1] <= max_prompt:
            best = n_units
        elif n_units == 0:
            best = 0
        elif _prompt_for(1)[1] > max_prompt:
            # Not even the newest unit fits. The caller rejects this as
            # newest_context_too_long, which is the correct tail_v1 outcome.
            best = 0
        elif prev_best <= 0:
            # First target in this record: binary search the whole range.
            lo, hi, best = 1, n_units - 1, 0
            while lo <= hi:
                mid = (lo + hi) // 2
                if _prompt_for(mid)[1] <= max_prompt:
                    best, lo = mid, mid + 1
                else:
                    hi = mid - 1
        else:
            # The optimal suffix is non-decreasing with the target, so the
            # previous target's best is a warm start. Walk a few units, then
            # fall back to binary search if the shift is large.
            start = min(n_units - 1, max(1, prev_best))
            if _prompt_for(start)[1] <= max_prompt:
                best = start
                step = 0
                while best + 1 < n_units and _prompt_for(best + 1)[1] <= max_prompt:
                    best += 1
                    step += 1
                    if step > 8:
                        lo, hi, b = best, n_units - 1, best
                        while lo <= hi:
                            mid = (lo + hi) // 2
                            if _prompt_for(mid)[1] <= max_prompt:
                                b, lo = mid, mid + 1
                            else:
                                hi = mid - 1
                        best = b
                        break
            else:
                lo, hi, b = 1, start - 1, 0
                while lo <= hi:
                    mid = (lo + hi) // 2
                    if _prompt_for(mid)[1] <= max_prompt:
                        b, lo = mid, mid + 1
                    else:
                        hi = mid - 1
                best = b
        prefix, prompt_tokens = _prompt_for(best)
        prev_best = best
        kept_units = units[len(units) - best:] if best else []
        # Truncation telemetry: tail_v1 dropping whole oldest units IS the
        # prompt truncation on this path, so it is always explicit. The
        # original count is the full-context prompt (cached during search).
        original_prompt_tokens = _prompt_for(n_units)[1]
        if prompt_tokens > max_prompt:
            reason = "first_user_too_long" if not units else "context_too_long"
            rejected.append({"source": rec.get("source"), "raw_id": meta.get("raw_id"),
                             "target_index": i, "reason": reason,
                             "prompt_tokens": prompt_tokens,
                             "messages_omitted": i - first_user_index - 1,
                             "truncated": True,
                             "original_tokens": original_prompt_tokens,
                             "kept_tokens": prompt_tokens,
                             "max_prompt_tokens": max_prompt})
            continue
        if units and not kept_units:
            # tail_v1 never trains a target whose newest context unit was
            # dropped: the decision would be made without the observation that
            # caused it. Spec §6.5 step 4.
            rejected.append({"source": rec.get("source"), "raw_id": meta.get("raw_id"),
                             "target_index": i, "reason": "newest_context_too_long",
                             "prompt_tokens": prompt_tokens,
                             "truncated": True,
                             "original_tokens": original_prompt_tokens,
                             "kept_tokens": prompt_tokens,
                             "max_prompt_tokens": max_prompt})
            continue

        completion_text = target_text
        completion_tokens = len(_token_ids(tokenizer, completion_text)) + 1  # EOS
        if completion_tokens > max_completion:
            rejected.append({"source": rec.get("source"), "raw_id": meta.get("raw_id"),
                             "target_index": i, "reason": "completion_too_long",
                             "completion_tokens": completion_tokens})
            continue
        total_tokens = prompt_tokens + completion_tokens
        if total_tokens > max_total:
            rejected.append({"source": rec.get("source"), "raw_id": meta.get("raw_id"),
                             "target_index": i, "reason": "total_too_long",
                             "total_tokens": total_tokens})
            continue

        prompt_messages = [{"role": "system", "content": D.TRAIN_SYSTEM_PROMPT}] + prefix
        messages_omitted = (i - first_user_index - 1) - sum(len(u) for u in kept_units)
        ann = annotations.get(i) or {"behaviors": set(), "label_sources": {}}
        behaviors = sorted(ann["behaviors"])
        behavior_sources = dict(ann["label_sources"])
        # Terminal lifecycle is a property of the original record, not the window.
        if calls and D.tool_name(calls[0]) == "ask_user" and i == len(msgs) - 1:
            if label_source in ("controlled_demo", "manual_review"):
                if "terminal_ask_user" not in behaviors:
                    behaviors.append("terminal_ask_user")
                behavior_sources.setdefault("terminal_ask_user", label_source)
                behaviors.sort()

        example = {
            "schema_version": SCHEMA_VERSION,
            "corpus_version": CORPUS_VERSION,
            "example_uid": example_uid_v7(ruid, i, target_sha256_v7(target_message)),
            "record_uid": ruid,
            "source_record_uid": (meta.get("record_uid") or ""),
            "group_uid": guid,
            "group_id": group_id_v7(rec),
            "dataset_id": ds,
            "source": rec.get("source"),
            "revision": rev,
            "license": license_v7(rec),
            "license_decision": dict(rec.get("license_decision") or {}),
            "conditions": conditions_v7(rec),
            "source_url": source_url_v7(ds),
            "raw_id": meta.get("raw_id"),
            "source_line": meta.get("source_line"),
            "raw_sha256": raw_sha,
            "session_sha256": session_sha,
            "source_type": meta.get("source_type"),
            "adapter_version": str(meta.get("adapter_version") or ADAPTER_VERSION),
            "mapping_verdict": mapping_verdict_v7(rec),
            "prompt_messages": prompt_messages,
            "tools": TOOLS,
            "target_index": i,
            "target_message": target_message,
            "target_sha256": target_sha256_v7(target_message),
            "completion_text": completion_text,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "completion_ends_with_eos": True,
            "behaviors": behaviors,
            "behavior_label_sources": behavior_sources,
            "label_source": label_source,
            "reviewers": reviewers,
            "recovery_label": recovery_label_v7(rec)[0],
            "context": {
                "policy": CONTEXT_POLICY,
                "truncated": bool(messages_omitted > 0),
                "original_tokens": original_prompt_tokens,
                "kept_tokens": prompt_tokens,
                "max_prompt_tokens": max_prompt,
                "messages_omitted": max(0, messages_omitted),
                "target_index": i,
                "first_user_preserved": bool(prefix and prefix[0].get("role") == "user"
                                             and _as_text(prefix[0].get("content"))
                                             == _as_text(first_user.get("content"))),
                "boundary_repairs": (dict(meta.get("boundary_repairs") or {})
                                     if orphan_dropped else {}),
            },
            "target_is_terminal": i == len(msgs) - 1,
            "target_transform": target_transform,
            "action_only": bool(meta.get("action_only")),
            "terminal_observation_omitted": bool(meta.get("terminal_observation_omitted")),
            "verified_success": bool(meta.get("verified_success")),
            "synthetic": bool(meta.get("synthetic")),
            "split": None,
        }
        examples.append(example)
    return examples, rejected


def to_training_pair_v7(example: dict, tokenizer) -> dict:
    """Render one example to (input_ids, labels), with completion-only loss."""
    prompt_messages = example.get("prompt_messages") or []
    completion_text = example.get("completion_text") or ""
    if not completion_text.strip():
        raise V7GateError([f"empty completion: {example.get('example_uid')}"])
    prompt_text = _render_prompt_v7(prompt_messages, tokenizer)
    prompt_ids = _token_ids(tokenizer, prompt_text)
    completion_ids = _token_ids(tokenizer, completion_text) + [int(tokenizer.eos_token_id)]
    if len(prompt_ids) > MAX_PROMPT_TOKENS:
        raise V7GateError([f"prompt too long: {example.get('example_uid')}:{len(prompt_ids)}"])
    if len(completion_ids) > MAX_COMPLETION_TOKENS:
        raise V7GateError([f"completion too long: {example.get('example_uid')}:{len(completion_ids)}"])
    if len(prompt_ids) + len(completion_ids) > MAX_TOTAL_TOKENS:
        raise V7GateError([f"total too long: {example.get('example_uid')}"])
    if completion_ids[-1] != int(tokenizer.eos_token_id):
        raise V7GateError([f"completion missing EOS: {example.get('example_uid')}"])
    if example.get("prompt_tokens") is not None and int(example["prompt_tokens"]) != len(prompt_ids):
        raise V7GateError([f"prompt token count drift: {example.get('example_uid')}:"
                           f"{example['prompt_tokens']}!={len(prompt_ids)}"])
    if example.get("completion_tokens") is not None and int(example["completion_tokens"]) != len(completion_ids):
        raise V7GateError([f"completion token count drift: {example.get('example_uid')}:"
                           f"{example['completion_tokens']}!={len(completion_ids)}"])
    labels = [-100] * len(prompt_ids) + list(completion_ids)
    if all(label == -100 for label in labels):
        raise V7GateError([f"no supervised tokens: {example.get('example_uid')}"])
    return {"input_ids": prompt_ids + completion_ids, "labels": labels,
            "prompt_tokens": len(prompt_ids), "completion_tokens": len(completion_ids),
            "total_tokens": len(prompt_ids) + len(completion_ids),
            "example_uid": example.get("example_uid")}


def tokenizer_preflight_v7(examples: list[dict], tokenizer) -> dict:
    """Re-tokenize every example and prove the 2048/512/2560 envelope.

    This is deliberately independent of the counts recorded during windowing:
    a drift between the two is a gate failure, not a warning.
    """
    measured = []
    for ex in examples:
        pair = to_training_pair_v7(ex, tokenizer)
        measured.append(pair)
    prompt = [m["prompt_tokens"] for m in measured]
    completion = [m["completion_tokens"] for m in measured]
    total = [m["total_tokens"] for m in measured]
    return {
        "n_examples": len(measured),
        "max_prompt": max(prompt) if prompt else None,
        "max_completion": max(completion) if completion else None,
        "max_total": max(total) if total else None,
        "prompt_p50": _percentile(prompt, 0.5),
        "prompt_p95": _percentile(prompt, 0.95),
        "completion_p95": _percentile(completion, 0.95),
        "total_p95": _percentile(total, 0.95),
        "total_supervised_tokens": sum(completion),
        "all_fit": all(m["total_tokens"] <= MAX_TOTAL_TOKENS for m in measured),
        "all_end_with_eos": all(m["input_ids"][-1] == int(tokenizer.eos_token_id) for m in measured),
        "limits": {"max_prompt": MAX_PROMPT_TOKENS, "max_completion": MAX_COMPLETION_TOKENS,
                   "max_total": MAX_TOTAL_TOKENS},
    }


# ---------------------------------------------------------------------------
# caps, dedupe, split
# ---------------------------------------------------------------------------


def _session_cap_for(rec: dict, caps: dict) -> int | None:
    key = source_kind_v7(rec)
    return caps.get(f"{key}_sessions")


def _example_cap_for(example: dict, caps: dict) -> int | None:
    key = CAP_KEY_BY_DATASET.get(example.get("dataset_id"), "other")
    return caps.get(f"{key}_examples")


def apply_session_caps_v7(records: list[dict], caps: dict) -> tuple[list[dict], list[dict]]:
    """Deterministic per-source session caps plus duplicate record UIDs.

    The specification defines only per-source session/example caps. Do not add
    an undocumented per-group or per-record cap: it would silently remove valid
    sessions and could make an acceptance floor unreachable.
    """
    caps = {**DEFAULT_CAPS, **(caps or {})}
    ordered = sorted(records, key=lambda r: (SOURCE_PRIORITY.get(dataset_id_v7(r), 99),
                                             group_uid_v7(r), record_uid_v7(r)))
    kept, rejected = [], []
    per_source = Counter()
    per_record = Counter()
    for rec in ordered:
        key = source_kind_v7(rec)
        cap = caps.get(f"{key}_sessions")
        if cap is not None and per_source[key] >= cap:
            rejected.append({"source": rec.get("source"), "dataset_id": dataset_id_v7(rec),
                             "raw_id": (rec.get("meta") or {}).get("raw_id"),
                             "reason": "session_cap_removed"})
            continue
        rid = record_uid_v7(rec)
        if per_record[rid] >= 1:
            rejected.append({"source": rec.get("source"), "raw_id": (rec.get("meta") or {}).get("raw_id"),
                             "reason": "duplicate_record_uid"})
            continue
        per_source[key] += 1
        per_record[rid] += 1
        kept.append(rec)
    return kept, rejected


def dedupe_sessions_v7(records: list[dict]) -> tuple[list[dict], list[dict]]:
    """Exact session dedupe plus cross-source prompt/first-call dedupe."""
    ordered = sorted(records, key=lambda r: (SOURCE_PRIORITY.get(dataset_id_v7(r), 99),
                                             group_uid_v7(r), record_uid_v7(r)))
    seen_session: dict[str, str] = {}
    seen_uid: set[str] = set()
    seen_cross: dict[str, dict] = {}
    kept, rejected = [], []
    for rec in ordered:
        uid = record_uid_v7(rec)
        if uid in seen_uid:
            rejected.append({"source": rec.get("source"), "raw_id": (rec.get("meta") or {}).get("raw_id"),
                             "reason": "duplicate_record_uid"})
            continue
        sh = session_sha256_v7(rec)
        if sh in seen_session:
            rejected.append({"source": rec.get("source"), "raw_id": (rec.get("meta") or {}).get("raw_id"),
                             "reason": "duplicate_session", "kept_uid": seen_session[sh]})
            continue
        cross = cross_source_key_v7(rec)
        prev = seen_cross.get(cross)
        if prev is not None and prev["dataset_id"] != dataset_id_v7(rec):
            # Keep the higher-priority source; equal priority keeps the first UID.
            if SOURCE_PRIORITY.get(dataset_id_v7(rec), 99) >= SOURCE_PRIORITY.get(prev["dataset_id"], 99):
                rejected.append({"source": rec.get("source"), "raw_id": (rec.get("meta") or {}).get("raw_id"),
                                 "reason": f"cross_source_duplicate:{prev['dataset_id']}"})
                continue
        seen_uid.add(uid)
        seen_session[sh] = uid
        seen_cross.setdefault(cross, {"dataset_id": dataset_id_v7(rec), "uid": uid})
        kept.append(rec)
    return kept, rejected


def apply_example_caps_v7(examples: list[dict], caps: dict) -> tuple[list[dict], list[dict]]:
    """Deterministic per-source example caps.

    No per-session window cap is applied: the specification caps sources, not
    individual sessions, and an extra cap would be a silent data loss.
    """
    caps = {**DEFAULT_CAPS, **(caps or {})}
    ordered = sorted(examples, key=lambda e: (CAP_KEY_BY_DATASET.get(e.get("dataset_id"), "other"),
                                              e.get("group_uid") or "", e.get("example_uid") or ""))
    kept, rejected = [], []
    per_source = Counter()
    for ex in ordered:
        key = CAP_KEY_BY_DATASET.get(ex.get("dataset_id"), "other")
        cap = caps.get(f"{key}_examples")
        if cap is not None and per_source[key] >= cap:
            rejected.append({"example_uid": ex.get("example_uid"), "source": ex.get("source"),
                             "reason": "example_cap_removed"})
            continue
        per_source[key] += 1
        kept.append(ex)
    return kept, rejected


def dedupe_v7(examples: list[dict]) -> tuple[list[dict], list[dict]]:
    """Exact step dedupe on (group, target text, preceding observation hash)."""
    seen: dict[tuple, str] = {}
    kept, rejected = [], []
    for ex in sorted(examples, key=lambda e: (e.get("group_uid") or "", e.get("example_uid") or "")):
        prompt = ex.get("prompt_messages") or []
        last_obs = next((_as_text(m.get("content")) for m in reversed(prompt) if m.get("role") == "tool"), "")
        key = (ex.get("group_uid"), _norm(ex.get("completion_text") or ""), _sha256_text(last_obs))
        if key in seen:
            rejected.append({"example_uid": ex.get("example_uid"), "source": ex.get("source"),
                             "reason": "duplicate_step", "kept_uid": seen[key]})
            continue
        seen[key] = ex.get("example_uid")
        kept.append(ex)
    return kept, rejected


def split_v7(examples: list[dict], seed: int = 7, val_ratio: float = 0.06,
             group_field: str = "group_uid") -> tuple[list[dict], list[dict]]:
    """Deterministic group-disjoint split; controlled families are groups.

    ``group_field`` defaults to the V7 per-dataset group. Phase 12 passes
    ``split_group_uid`` so the same task under two scaffolds stays in one split.
    """
    groups: dict[str, list[dict]] = defaultdict(list)
    for ex in examples:
        groups[str(ex.get(group_field))].append(ex)
    keys = sorted(groups)
    if not keys:
        return [], []

    def fraction(gid: str) -> float:
        h = hashlib.sha256(f"{seed}|{gid}".encode()).hexdigest()[:16]
        return int(h, 16) / float(0xFFFFFFFFFFFFFFFF)

    val_keys = {gid for gid in keys if fraction(gid) < val_ratio}
    if not val_keys and len(keys) > 1 and val_ratio > 0:
        val_keys = {min(keys, key=fraction)}
    train, val = [], []
    for gid in keys:
        bucket = val if gid in val_keys else train
        for ex in groups[gid]:
            ex = dict(ex)
            ex["split"] = "val" if gid in val_keys else "train"
            bucket.append(ex)
    train.sort(key=lambda e: (e.get("dataset_id") or "", e.get("group_uid") or "", e.get("example_uid") or ""))
    val.sort(key=lambda e: (e.get("dataset_id") or "", e.get("group_uid") or "", e.get("example_uid") or ""))
    return train, val


def _behavior_allowed(ex: dict, behavior: str) -> bool:
    allowed = FLOOR_LABEL_SOURCES.get(behavior)
    if not allowed:
        return True
    source = (ex.get("behavior_label_sources") or {}).get(behavior)
    return source in allowed


def floor_report_v7(examples: list[dict], floors: dict) -> dict:
    """Count floors over examples, honouring manual/controlled label sources.

    ``counts`` reports every structural candidate for visibility. ``floor_counts``
    is the gate count: a manual or controlled floor is satisfied only by an
    example whose label source is allowed for that behavior.
    """
    counts = Counter(b for e in examples for b in set(e.get("behaviors") or []))
    floor_counts = Counter(
        b for e in examples for b in set(e.get("behaviors") or []) if _behavior_allowed(e, b)
    )
    train = [e for e in examples if e.get("split") == "train"]
    val = [e for e in examples if e.get("split") == "val"]
    train_counts = Counter(b for e in train for b in set(e.get("behaviors") or []))
    val_counts = Counter(b for e in val for b in set(e.get("behaviors") or []))
    floor_val_counts = Counter(
        b for e in val for b in set(e.get("behaviors") or []) if _behavior_allowed(e, b)
    )
    per_source = Counter(e.get("dataset_id") for e in examples)
    missing = [b for b, floor in floors.items() if floor_counts[b] < floor]
    val_missing: list[str] = []
    waivers: list[dict] = []
    for behavior, floor in floors.items():
        if floor_counts[behavior] < floor or floor_val_counts[behavior] > 0:
            continue
        groups = defaultdict(set)
        for e in examples:
            if behavior in (e.get("behaviors") or []) and _behavior_allowed(e, behavior):
                groups[e.get("dataset_id")].add(e.get("group_uid"))
        if groups and all(len(v) < 2 for v in groups.values()):
            waivers.append({"behavior": behavior,
                            "reason": "all contributing sources have fewer than two groups"})
        else:
            val_missing.append(behavior)
    return {
        "floors": dict(floors),
        "counts": dict(counts),
        "floor_counts": dict(floor_counts),
        "train_counts": dict(train_counts),
        "val_counts": dict(val_counts),
        "floor_val_counts": dict(floor_val_counts),
        "per_source": dict(per_source),
        "missing": missing,
        "val_missing": val_missing,
        "waivers": waivers,
        "met": not missing and not val_missing,
    }


# ---------------------------------------------------------------------------
# benchmark contamination
# ---------------------------------------------------------------------------


def _bench_paths(bench_dir: str) -> list[str]:
    candidates = [
        os.path.join(bench_dir, "specialist", "cases.json"),
        os.path.join(bench_dir, "planner", "cases.json"),
        os.path.join(bench_dir, "bench", "specialist", "cases.json"),
        os.path.join(bench_dir, "bench", "planner", "cases.json"),
    ]
    return [p for p in candidates if os.path.exists(p)]


def load_bench_texts_v7(bench_dir: str | None) -> list[tuple[str, str]]:
    """Load every frozen specialist/planner prompt. Fail closed when missing."""
    if not bench_dir or not os.path.isdir(bench_dir):
        raise V7GateError([f"bench_dir_missing:{bench_dir}"])
    paths = _bench_paths(bench_dir)
    if not paths:
        raise V7GateError([f"bench_cases_missing:{bench_dir}"])
    texts: list[tuple[str, str]] = []
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        kind = "specialist" if "specialist" in path.replace("\\", "/") else "planner"
        for case in doc.get("cases") or []:
            cid = str(case.get("id") or "")
            if case.get("input"):
                texts.append((f"{kind}:{cid}:input", str(case["input"])))
            for i, turn in enumerate(case.get("turns") or []):
                if turn.get("user"):
                    texts.append((f"{kind}:{cid}:turn{i}", str(turn["user"])))
            for i, msg in enumerate(case.get("context") or []):
                if msg.get("role") == "user" and msg.get("content"):
                    texts.append((f"{kind}:{cid}:ctx{i}", str(msg["content"])))
    if not texts:
        raise V7GateError([f"bench_cases_empty:{bench_dir}"])
    return texts


def text_bench_hits_v7(texts: list[str], bench_texts: list[tuple[str, str]],
                       ngram: int = 8) -> list[dict]:
    hits: list[dict] = []
    for text in texts:
        norm = _norm(text)
        if not norm:
            continue
        grams = _shingles(text, ngram)
        for bid, bench in bench_texts:
            bnorm = _norm(bench)
            if not bnorm:
                continue
            exact = (norm == bnorm) or (len(bnorm.split()) >= 3 and bnorm in norm)
            overlap = bool(grams & _shingles(bench, ngram))
            if exact or overlap:
                hits.append({"bench_item": bid, "reason": "exact" if exact else "8gram",
                             "text": text[:160]})
    return hits


def bench_contamination_v7(examples: list[dict], bench_dir: str | None) -> dict:
    bench_texts = load_bench_texts_v7(bench_dir)
    hits: list[dict] = []
    for ex in examples:
        prompts = [_as_text(m.get("content")) for m in (ex.get("prompt_messages") or [])
                   if m.get("role") == "user"]
        local = text_bench_hits_v7(prompts, bench_texts)
        for hit in local:
            hits.append({"example_uid": ex.get("example_uid"), "group_uid": ex.get("group_uid"),
                         "dataset_id": ex.get("dataset_id"), **hit})
    return {"ok": not hits, "bench_prompts": len(bench_texts), "hits": hits,
            "checked_examples": len(examples), "error": None}


# ---------------------------------------------------------------------------
# controlled demonstrations
# ---------------------------------------------------------------------------


def controlled_decision_v7() -> dict:
    """Project-owned licence decision for human-authored controlled demos."""
    return {
        "dataset_id": CONTROLLED_DATASET_ID,
        "revision": CONTROLLED_REVISION,
        "declared_license": CONTROLLED_LICENSE,
        "decision": "APPROVED",
        "status": "APPROVED",
        "conditions": ["project-owned", "human-authored", "two-reviewer-signoff"],
        "reason": "Project-owned controlled demonstrations authored and reviewed by humans.",
        "evidence": [{"url": "project://smf-controlled-lifecycle-v7",
                      "recorded_at": "2026-11-25", "kind": "project_authorship"}],
        "catalog_checked": False,
        "human_review_required": True,
        "reviewed_at": "2026-11-25",
        "fixture": False,
    }


def _controlled_record(demo: dict, index: int) -> dict:
    decision = controlled_decision_v7()
    messages = [
        {"role": m.get("role"), "content": _as_text(m.get("content")),
         **({"tool_calls": [dict(c) for c in (m.get("tool_calls") or [])]} if m.get("tool_calls") else {})}
        for m in demo.get("messages") or []
    ]
    meta = {
        "raw_id": demo.get("demo_id"),
        "source_line": index + 1,
        "source_type": CONTROLLED_SOURCE_TYPE,
        "group_id": demo.get("scenario_family"),
        "scenario_family": demo.get("scenario_family"),
        "label_source": "controlled_demo",
        "reviewers": list(demo.get("reviewers") or []),
        "reviewed_at": demo.get("reviewed_at"),
        "authored_by": demo.get("authored_by"),
        "authorship": demo.get("authorship"),
        "behavior_labels": list(demo.get("behaviors") or []),
        "behavior_targets": demo.get("behavior_targets") or {},
        "verified_success": bool(demo.get("verified_success")),
        "mapping_verdict": "EXACT",
        "adapter_version": ADAPTER_VERSION,
        "raw_sha256": _sha256_text(_json(messages)),
    }
    if demo.get("recovery_label"):
        meta["recovery_label"] = demo["recovery_label"]
    return V5._new_record(CONTROLLED_DATASET_ID, CONTROLLED_REVISION, decision, messages,
                          demo.get("demo_id"), CONTROLLED_SOURCE_TYPE, meta)


def validate_controlled_demo_v7(demo: dict, index: int = 0,
                                bench_texts: list[tuple[str, str]] | None = None) -> tuple[dict | None, list[str]]:
    """Validate one human-authored controlled demonstration. Fail closed."""
    errors: list[str] = []
    if not isinstance(demo, dict):
        return None, ["not_an_object"]
    required = ["demo_id", "revision", "dataset_id", "license", "source_type", "label_source",
                "authorship", "authored_by", "reviewers", "reviewed_at", "scenario_family",
                "behaviors", "messages"]
    for key in required:
        if key not in demo:
            errors.append(f"missing_{key}")
    if errors:
        return None, errors
    if demo.get("revision") != CONTROLLED_REVISION:
        errors.append("bad_revision")
    if demo.get("dataset_id") != CONTROLLED_DATASET_ID:
        errors.append("bad_dataset_id")
    if demo.get("license") != CONTROLLED_LICENSE:
        errors.append("bad_license")
    if demo.get("source_type") != CONTROLLED_SOURCE_TYPE:
        errors.append("bad_source_type")
    if demo.get("label_source") != "controlled_demo":
        errors.append("bad_label_source")
    if demo.get("authorship") != "human":
        errors.append("not_human_authored")
    if not str(demo.get("authored_by") or "").strip():
        errors.append("missing_authored_by")
    reviewers = [str(r) for r in (demo.get("reviewers") or []) if str(r).strip()]
    if len(set(reviewers)) < 2:
        errors.append("needs_two_distinct_reviewers")
    if not str(demo.get("reviewed_at") or "").strip():
        errors.append("missing_reviewed_at")
    if not str(demo.get("scenario_family") or "").strip():
        errors.append("missing_scenario_family")
    behaviors = demo.get("behaviors") or []
    if not isinstance(behaviors, list) or not behaviors:
        errors.append("missing_behaviors")
    elif any(b not in CONTROLLED_BEHAVIORS for b in behaviors):
        errors.append("unknown_behavior")
    if demo.get("model_generated") or demo.get("generated_by") or demo.get("synthetic"):
        errors.append("model_generated_label_forbidden")
    messages = demo.get("messages")
    if not isinstance(messages, list) or len(messages) < 2:
        errors.append("bad_messages")
    else:
        for i, m in enumerate(messages):
            if not isinstance(m, dict) or m.get("role") not in ("user", "assistant", "tool"):
                errors.append(f"bad_message_role:{i}")
                continue
            if m.get("role") == "system":
                errors.append("system_message_not_allowed")
            if m.get("role") == "assistant" and len(m.get("tool_calls") or []) > 1:
                errors.append(f"multi_call_target:{i}")
    targets = demo.get("behavior_targets") or {}
    if targets and not isinstance(targets, dict):
        errors.append("bad_behavior_targets")
    elif isinstance(targets, dict):
        for behavior, indices in targets.items():
            if behavior not in behaviors:
                errors.append(f"behavior_target_without_behavior:{behavior}")
            if not isinstance(indices, list) or not all(isinstance(i, int) for i in indices):
                errors.append(f"bad_behavior_target_indices:{behavior}")
    if demo.get("recovery_label") is not None:
        label, label_error = recovery_label_v7({"meta": {"recovery_label": demo["recovery_label"]}})
        if label_error:
            errors.append(f"bad_recovery_label:{label_error}")
        elif "manual_recovery" not in behaviors:
            errors.append("recovery_label_without_manual_recovery_behavior")
    if errors:
        return None, sorted(set(errors))

    record = _controlled_record(demo, index)
    problems = validate_record_v7(record)
    if problems:
        return None, problems
    if "finish" in [n for m in record["messages"] if m.get("role") == "assistant"
                    for n in _call_names(m)]:
        if not demo.get("verified_success"):
            errors.append("finish_without_verified_success")
        summaries = [str((c.get("arguments") or {}).get("summary") or "")
                     for m in record["messages"] if m.get("role") == "assistant"
                     for c in (m.get("tool_calls") or []) if D.tool_name(c) == "finish"]
        if any(_word_count(s) > 40 for s in summaries):
            errors.append("finish_not_concise")
    if bench_texts:
        texts = [_as_text(m.get("content")) for m in record["messages"] if m.get("role") == "user"]
        if text_bench_hits_v7(texts, bench_texts):
            errors.append("benchmark_text_detected")
    if errors:
        return None, sorted(set(errors))
    return record, []


def load_controlled_v7(controlled_dir: str | None, bench_dir: str | None = None) -> dict:
    """Load and validate every controlled demonstration. Missing/unreviewed is fatal."""
    if not controlled_dir or not os.path.isdir(controlled_dir):
        raise V7GateError([f"controlled_dir_missing:{controlled_dir}"])
    files = sorted(glob.glob(os.path.join(controlled_dir, "*.jsonl")))
    if not files:
        raise V7GateError([f"controlled_demos_missing:{controlled_dir}"])
    bench_texts = load_bench_texts_v7(bench_dir)
    records: list[dict] = []
    rejected: list[dict] = []
    errors: list[str] = []
    seen_ids: set[str] = set()
    reviewers: set[str] = set()
    for path in files:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line_no, line in enumerate(fh, 1):
                if not line.strip():
                    continue
                try:
                    demo = json.loads(line)
                except Exception:
                    errors.append(f"malformed_json:{os.path.basename(path)}:{line_no}")
                    continue
                demo_id = str((demo or {}).get("demo_id") or "")
                if demo_id in seen_ids:
                    errors.append(f"duplicate_demo_id:{demo_id}")
                    continue
                record, problems = validate_controlled_demo_v7(demo, len(records), bench_texts)
                if problems:
                    errors.extend(f"{demo_id or os.path.basename(path)}:{p}" for p in problems)
                    rejected.append({"demo_id": demo_id, "problems": problems})
                    continue
                seen_ids.add(demo_id)
                reviewers.update(record.get("meta", {}).get("reviewers") or [])
                records.append(record)
    if errors:
        raise V7GateError(errors, {"files": len(files), "records": len(records)})
    if not records:
        raise V7GateError([f"controlled_demos_missing:{controlled_dir}"])
    return {"records": records, "rejected": rejected, "files": files,
            "reviewers": sorted(reviewers),
            "behaviors": sorted({b for r in records for b in (r.get("meta", {}).get("behavior_labels") or [])})}


# ---------------------------------------------------------------------------
# assembly and gates
# ---------------------------------------------------------------------------


def assemble_v7(sources: dict[str, dict], tokenizer, *, controlled: dict | None = None,
                caps: dict | None = None, floors: dict | None = None, seed: int = 7,
                val_ratio: float = 0.06, bench_dir: str | None = None,
                decisions: dict | None = None, catalog: dict | None = None,
                allow_fixtures: bool = False,
                record_transform=None) -> dict:
    """Adapt, cap, window, dedupe, split and gate a V7 corpus.

    ``sources`` maps a name to a spec with ``adapter``, ``args``, ``dataset_id``,
    ``revision``, ``decision`` and optional ``raw_rows``. Quarantined or fixture
    decisions raise before the adapter runs. ``record_transform`` is an optional
    callable applied to every adapted record before capping/windowing; the
    builder uses it to attach reviewed finish labels. Nothing is written here.
    """
    caps = {**DEFAULT_CAPS, **(caps or {})}
    floors = {**DEFAULT_FLOORS, **(floors or {})}
    decisions = decisions if decisions is not None else LIC.load_decisions()
    catalog = catalog if catalog is not None else LIC.load_catalog()
    license_decisions: dict[str, dict] = {}
    records: list[dict] = []
    rejected: list[dict] = []
    funnel: dict[str, dict] = {}

    for name, spec in sources.items():
        adapter = spec.get("adapter")
        dataset_id = spec.get("dataset_id")
        if adapter is None or not dataset_id:
            raise V7GateError([f"bad_source_spec:{name}"])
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
            if decision.get("fixture") and not allow_fixtures:
                raise LIC.LicenseError(f"{dataset_id}: fixture decision cannot enter a real corpus")
        license_decisions[dataset_id] = decision
        args = dict(spec.get("args") or {})
        args["license"] = decision
        recs, rej = adapter(**args)
        if record_transform is not None:
            recs = [record_transform(rec) for rec in recs]
        records.extend(recs)
        rejected.extend(rej)
        funnel[name] = {
            "raw_rows": spec.get("raw_rows"),
            "adapter_accepted": len(recs),
            "adapter_rejected_by_reason": dict(Counter(str(r.get("reason")) for r in rej)),
        }

    if controlled:
        records.extend(controlled.get("records") or [])
        rejected.extend(controlled.get("rejected") or [])
        license_decisions[CONTROLLED_DATASET_ID] = controlled_decision_v7()
        funnel["controlled_lifecycle"] = {
            "raw_rows": len(controlled.get("records") or []) + len(controlled.get("rejected") or []),
            "adapter_accepted": len(controlled.get("records") or []),
            "adapter_rejected_by_reason": dict(Counter(
                p for r in (controlled.get("rejected") or []) for p in (r.get("problems") or []))),
        }

    records, cap_rej = apply_session_caps_v7(records, caps)
    rejected.extend(cap_rej)
    records, dedupe_rej = dedupe_sessions_v7(records)
    rejected.extend(dedupe_rej)

    examples: list[dict] = []
    window_rejected: list[dict] = []
    for rec in records:
        ex, rej = window_record_v7(rec, tokenizer)
        examples.extend(ex)
        window_rejected.extend(rej)
    rejected.extend(window_rejected)
    examples, ex_cap_rej = apply_example_caps_v7(examples, caps)
    rejected.extend(ex_cap_rej)
    examples, step_rej = dedupe_v7(examples)
    rejected.extend(step_rej)

    contam = bench_contamination_v7(examples, bench_dir)
    train, val = split_v7(examples, seed=seed, val_ratio=val_ratio)
    all_examples = train + val
    floor_report = floor_report_v7(all_examples, floors)
    controlled_examples = [e for e in all_examples if e.get("dataset_id") == CONTROLLED_DATASET_ID]
    controlled_floors = {k: v for k, v in floors.items() if k in CONTROLLED_REQUIRED_FLOORS}
    controlled_report = floor_report_v7(controlled_examples, controlled_floors) if controlled_floors else {
        "met": True, "counts": {}, "missing": [], "val_missing": [], "waivers": []}

    errors: list[str] = []
    if not all_examples:
        errors.append("build produced zero examples")
    if not contam.get("ok"):
        errors.append(f"benchmark contamination: {len(contam.get('hits') or [])} hit(s)")
    for behavior in floor_report.get("missing") or []:
        errors.append(f"floor unmet: {behavior}")
    for behavior in floor_report.get("val_missing") or []:
        errors.append(f"floor missing from validation: {behavior}")
    if controlled_floors:
        for behavior in controlled_report.get("missing") or []:
            errors.append(f"controlled floor unmet: {behavior}")
        for behavior in controlled_report.get("val_missing") or []:
            errors.append(f"controlled floor missing from validation: {behavior}")
    if not controlled_examples:
        errors.append("controlled demonstrations produced zero examples")
    uids = [e.get("example_uid") for e in all_examples]
    if not all(uids):
        errors.append("missing example_uid")
    if len(set(uids)) != len(uids):
        errors.append("duplicate example_uid")
    train_groups = {e.get("group_uid") for e in train}
    val_groups = {e.get("group_uid") for e in val}
    if not train_groups.isdisjoint(val_groups):
        errors.append("group split overlap")
    for ex in all_examples:
        if ex.get("total_tokens", 0) > MAX_TOTAL_TOKENS:
            errors.append(f"total tokens exceeded: {ex.get('example_uid')}")
            break
        if not (ex.get("completion_text") or "").strip():
            errors.append(f"empty completion: {ex.get('example_uid')}")
            break
        if ex.get("dataset_id") in QUARANTINED_DATASETS:
            errors.append(f"quarantined source entered: {ex.get('dataset_id')}")
            break

    report = {
        "records": records,
        "examples": all_examples,
        "train": train,
        "val": val,
        "rejected": rejected,
        "funnel": funnel,
        "floor_report": floor_report,
        "controlled_floor_report": controlled_report,
        "contamination": contam,
        "license_decisions": license_decisions,
        "controlled": controlled or {},
    }
    if errors:
        raise V7GateError(errors, report)
    return report


# ---------------------------------------------------------------------------
# reports / manifest / verify
# ---------------------------------------------------------------------------


def behavior_report_v7(examples: list[dict]) -> dict:
    counts = Counter(b for e in examples for b in set(e.get("behaviors") or []))
    per_source = defaultdict(Counter)
    for e in examples:
        for b in set(e.get("behaviors") or []):
            per_source[e.get("dataset_id")][b] += 1
    prompt_tokens = [int(e.get("prompt_tokens") or 0) for e in examples]
    completion_tokens = [int(e.get("completion_tokens") or 0) for e in examples]
    total_tokens = [int(e.get("total_tokens") or 0) for e in examples]
    return {
        "n_examples": len(examples),
        "n_train": sum(1 for e in examples if e.get("split") == "train"),
        "n_val": sum(1 for e in examples if e.get("split") == "val"),
        "behaviors": dict(counts),
        "per_source": {k: dict(v) for k, v in per_source.items()},
        "examples_with_omissions": sum(1 for e in examples
                                       if int((e.get("context") or {}).get("messages_omitted") or 0) > 0),
        "prompt_tokens": {"p50": _percentile(prompt_tokens, 0.5),
                          "p90": _percentile(prompt_tokens, 0.9),
                          "p95": _percentile(prompt_tokens, 0.95),
                          "max": max(prompt_tokens) if prompt_tokens else None},
        "completion_tokens": {"p50": _percentile(completion_tokens, 0.5),
                              "p95": _percentile(completion_tokens, 0.95),
                              "max": max(completion_tokens) if completion_tokens else None},
        "total_supervised_tokens": sum(completion_tokens),
        "total_tokens": {"p50": _percentile(total_tokens, 0.5),
                         "p95": _percentile(total_tokens, 0.95),
                         "max": max(total_tokens) if total_tokens else None},
        "label_sources": dict(Counter(e.get("label_source") for e in examples)),
        "mapping_verdicts": dict(Counter(e.get("mapping_verdict") for e in examples)),
        "examples_by_source": dict(Counter(e.get("dataset_id") for e in examples)),
    }


def _matches_source(obj: dict, source: str) -> bool:
    """Match a record/example/rejection against a builder source name."""
    aliases = {source}
    if source == "controlled_lifecycle":
        aliases.add("controlled")
    keys = {
        obj.get("source"),
        obj.get("dataset_id"),
        CAP_KEY_BY_DATASET.get(obj.get("dataset_id")),
    }
    return bool(keys & aliases)


def retention_report_v7(examples: list[dict], train: list[dict], val: list[dict],
                        rejected: list[dict], funnel: dict | None = None) -> dict:
    funnel = funnel or {}
    by_reason = Counter(str(r.get("reason")) for r in rejected)
    per_source = {}
    for source, stats in funnel.items():
        per_source[source] = {
            "raw_rows": stats.get("raw_rows"),
            "adapter_accepted": stats.get("adapter_accepted"),
            "adapter_rejected_by_reason": stats.get("adapter_rejected_by_reason") or {},
            "duplicate_removed": sum(
                1 for r in rejected if _matches_source(r, source)
                and (str(r.get("reason", "")).startswith("duplicate")
                     or str(r.get("reason", "")).startswith("cross_source"))),
            "session_cap_removed": sum(
                1 for r in rejected if _matches_source(r, source)
                and r.get("reason") in ("session_cap_removed", "group_session_cap_removed")),
            "window_candidates": stats.get("adapter_accepted"),
            "target_empty": sum(1 for r in rejected if _matches_source(r, source)
                                and r.get("reason") == "target_empty"),
            "completion_too_long": sum(1 for r in rejected if _matches_source(r, source)
                                       and r.get("reason") == "completion_too_long"),
            "context_too_long": sum(
                1 for r in rejected if _matches_source(r, source)
                and r.get("reason") in ("context_too_long", "first_user_too_long")),
            "tokenizer_kept": sum(1 for e in examples if _matches_source(e, source)),
            "example_cap_removed": sum(
                1 for r in rejected if _matches_source(r, source)
                and r.get("reason") in ("example_cap_removed", "session_window_cap_removed")),
            "duplicate_example_removed": sum(
                1 for r in rejected if _matches_source(r, source)
                and r.get("reason") == "duplicate_step"),
            "behavior_floor_removed": 0,
            "final_train": sum(1 for e in train if _matches_source(e, source)),
            "final_val": sum(1 for e in val if _matches_source(e, source)),
        }
    return {
        "totals": {
            "raw_rows": sum((s.get("raw_rows") or 0) for s in per_source.values()),
            "adapter_accepted": sum((s.get("adapter_accepted") or 0) for s in per_source.values()),
            "tokenizer_kept": len(examples),
            "final_train": len(train),
            "final_val": len(val),
            "rejected": len(rejected),
            "rejected_by_reason": dict(by_reason),
        },
        "per_source": per_source,
    }


def manifest_v7(*, build_config: dict, sources: dict, behavior_report: dict,
                retention: dict, floor_report: dict, integrity: dict,
                artifacts: dict, contamination: dict, controlled: dict,
                tokenizer: dict, uid_proof: dict, split_proof: dict,
                adapter_versions: dict, mapping_verdicts: dict,
                generated_utc: str | None = None) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "corpus_version": CORPUS_VERSION,
        "generated_utc": generated_utc or datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "build_config": build_config,
        "sources": sources,
        "behavior_report": behavior_report,
        "retention": retention,
        "floors": floor_report,
        "contamination": contamination,
        "controlled_demos": controlled,
        "tokenizer": tokenizer,
        "integrity": integrity,
        "artifacts": artifacts,
        "uid_proof": uid_proof,
        "split_proof": split_proof,
        "adapter_versions": adapter_versions,
        "mapping_verdicts": mapping_verdicts,
    }


def verify_v7(out_dir: str) -> dict:
    """Re-hash every artifact and re-check corpus invariants without writing."""
    errors: list[str] = []
    checked: list[str] = []
    manifest_path = os.path.join(out_dir, "v7_manifest.json")
    if not os.path.exists(manifest_path):
        return {"ok": False, "errors": [f"missing:{manifest_path}"], "n_checked": 0, "checked": []}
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

    corpus_path = os.path.join(out_dir, "v7_corpus.jsonl")
    train_path = os.path.join(out_dir, "v7_train.jsonl")
    val_path = os.path.join(out_dir, "v7_val.jsonl")
    for path in (corpus_path, train_path, val_path):
        if not os.path.exists(path):
            errors.append(f"missing:{os.path.basename(path)}")
    if not errors:
        rows = _load_jsonl(corpus_path)
        train = _load_jsonl(train_path)
        val = _load_jsonl(val_path)
        if manifest.get("behavior_report", {}).get("n_examples") != len(rows):
            errors.append("manifest n_examples mismatch")
        if len(train) + len(val) != len(rows):
            errors.append("train+val != corpus")
        example_uids = [e.get("example_uid") for e in rows]
        if not all(example_uids):
            errors.append("missing example_uid")
        if len(set(example_uids)) != len(example_uids):
            errors.append("duplicate example_uid")
        record_uids = {e.get("record_uid") for e in rows}
        if not all(record_uids):
            errors.append("missing record_uid")
        groups_train = {e.get("group_uid") for e in train}
        groups_val = {e.get("group_uid") for e in val}
        if not groups_train.isdisjoint(groups_val):
            errors.append("train/val group overlap")
        if not all(e.get("split") in ("train", "val") for e in rows):
            errors.append("bad split value")
        train_uid_set = {e.get("example_uid") for e in train}
        val_uid_set = {e.get("example_uid") for e in val}
        if train_uid_set & val_uid_set:
            errors.append("example appears in both splits")
        if train_uid_set | val_uid_set != set(example_uids):
            errors.append("split files do not partition corpus")
        for e in rows:
            uid = e.get("example_uid")
            if not (e.get("completion_text") or "").strip():
                errors.append(f"empty_target:{uid}")
                break
            if int(e.get("prompt_tokens") or 0) > MAX_PROMPT_TOKENS:
                errors.append(f"prompt_too_long:{uid}")
                break
            if int(e.get("completion_tokens") or 0) > MAX_COMPLETION_TOKENS:
                errors.append(f"completion_too_long:{uid}")
                break
            if int(e.get("total_tokens") or 0) > MAX_TOTAL_TOKENS:
                errors.append(f"total_too_long:{uid}")
                break
            if str(e.get("dataset_id") or "").startswith("fixture/") \
                    or e.get("dataset_id") in QUARANTINED_DATASETS:
                errors.append(f"quarantined_source:{e.get('dataset_id')}")
                break
            if not e.get("license") or not e.get("license_decision"):
                errors.append(f"missing_license:{uid}")
                break
            if (e.get("license_decision") or {}).get("fixture"):
                errors.append(f"fixture_license:{uid}")
                break
            status = (e.get("license_decision") or {}).get("status")
            if status not in LIC.APPROVING:
                errors.append(f"license_not_approving:{uid}:{status}")
                break
            if not e.get("tools") or [D.tool_name(t) for t in e["tools"]] != TOOL_NAMES:
                errors.append(f"tool_order:{uid}")
                break
            if e.get("target_index") is None or not e.get("target_sha256"):
                errors.append(f"missing_target_provenance:{uid}")
                break
            expected_example = example_uid_v7(e.get("record_uid") or "", int(e.get("target_index")),
                                              e.get("target_sha256") or "")
            if expected_example != uid:
                errors.append(f"example_uid_mismatch:{uid}")
                break
            expected_record = _uid("v7r_", e.get("dataset_id"), e.get("revision"),
                                   e.get("raw_id"), "" if e.get("source_line") is None
                                   else e.get("source_line"))
            if expected_record != e.get("record_uid"):
                errors.append(f"record_uid_mismatch:{uid}")
                break
            expected_group = _uid("v7g_", e.get("dataset_id"), e.get("group_id"))
            if expected_group != e.get("group_uid"):
                errors.append(f"group_uid_mismatch:{uid}")
                break
            if (e.get("context") or {}).get("policy") != CONTEXT_POLICY:
                errors.append(f"context_policy:{uid}")
                break
            if not (e.get("context") or {}).get("first_user_preserved"):
                errors.append(f"first_user_not_preserved:{uid}")
                break
            if not e.get("completion_ends_with_eos"):
                errors.append(f"missing_eos_flag:{uid}")
                break
            # Call/observation boundaries in the emitted prompt.
            pending = 0
            for m in e.get("prompt_messages") or []:
                if m.get("role") == "assistant":
                    pending += len(m.get("tool_calls") or [])
                elif m.get("role") == "tool":
                    if pending <= 0:
                        errors.append(f"dangling_observation:{uid}")
                        break
                    pending -= 1
            if pending:
                errors.append(f"dangling_call:{uid}")
            if errors:
                break
            calls = (e.get("target_message") or {}).get("tool_calls") or []
            if len(calls) > 1:
                errors.append(f"multi_call_target:{uid}")
                break
            if calls and D.validate_call(D.tools_by_name(TOOLS), calls[0]):
                errors.append(f"invalid_target_call:{uid}")
                break
        floors = (manifest.get("build_config") or {}).get("floors") or {}
        floor_counts = Counter(
            b for e in rows for b in set(e.get("behaviors") or []) if _behavior_allowed(e, b)
        )
        for behavior, floor in floors.items():
            if floor_counts[behavior] < floor:
                errors.append(f"floor_unmet:{behavior}:{floor_counts[behavior]}<{floor}")
        if not (manifest.get("contamination") or {}).get("ok"):
            errors.append("benchmark contamination not clear")
        controlled = manifest.get("controlled_demos") or {}
        reviewers = [str(r) for r in (controlled.get("reviewers") or []) if str(r).strip()]
        if len(set(reviewers)) < 2:
            errors.append("controlled reviewer sign-offs missing")
        if not controlled.get("records"):
            errors.append("controlled demonstrations missing from manifest")
    return {"ok": not errors, "errors": errors, "n_checked": len(checked), "checked": checked}


def _load_jsonl(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def tokenizer_info_v7(tokenizer_path: str) -> dict:
    """Load the actual tokenizer and record a stable artifact hash."""
    from transformers import AutoTokenizer

    path = os.path.abspath(tokenizer_path)
    if not os.path.isdir(path):
        raise V7GateError([f"tokenizer_missing:{path}"])
    files = []
    for name in sorted(os.listdir(path)):
        full = os.path.join(path, name)
        if os.path.isfile(full) and (name.endswith(".json") or name.endswith(".jinja")):
            files.append((name, _sha256_file(full)))
    tokenizer = AutoTokenizer.from_pretrained(path)
    try:
        tokenizer.apply_chat_template(
            [{"role": "user", "content": "probe"}], tools=TOOLS, tokenize=False,
            add_generation_prompt=True, enable_thinking=False)
    except TypeError as exc:
        raise V7GateError([f"tokenizer_missing_enable_thinking:{path}:{exc}"]) from exc
    except ValueError as exc:
        # A tokenizer saved without any chat template (e.g. a bare
        # tokenizer.json adapter dir) cannot render prompts; that is a gate
        # failure with a reason, not a raw transformers traceback.
        raise V7GateError([f"tokenizer_no_chat_template:{path}:{exc}"]) from exc
    return {
        "path": path,
        "sha256": _sha256_text(_json(files)),
        "files": dict(files),
        "class": type(tokenizer).__name__,
        "len": len(tokenizer),
        "vocab_size": getattr(tokenizer, "vocab_size", None),
        "eos_token_id": getattr(tokenizer, "eos_token_id", None),
        "pad_token_id": getattr(tokenizer, "pad_token_id", None),
        "tokenizer": tokenizer,
    }
