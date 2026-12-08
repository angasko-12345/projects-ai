"""Authoring and two-review workflow for V7 controlled demonstrations.

The V7 builder consumes a flat JSONL of accepted demonstrations. This module is
the workflow that produces it: scenario specs, human-authored demos, two
independent reviews, immutable revisions, an append-only audit log, and a
coverage report.

Rules enforced here:

* the author cannot review their own demonstration;
* two approvals must come from two distinct people, not two IDs for one person;
* a changed demonstration invalidates prior approvals and needs a new revision;
* every submission, review, rejection and acceptance is append-only;
* destructive demonstrations must declare a simulated, disposable environment;
* no tool call is ever executed by this module;
* V7 floors are read, never modified.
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
import smf_data_v7 as V7

SCENARIO_SCHEMA_VERSION = "v7-scenario-1"
SUBMISSION_SCHEMA_VERSION = "v7-submission-1"
REVIEW_SCHEMA_VERSION = "v7-review-1"
ACCEPTED_SCHEMA_VERSION = "v7-accepted-1"
REJECTION_SCHEMA_VERSION = "v7-rejection-1"
COVERAGE_SCHEMA_VERSION = "v7-controlled-coverage-1"
EXPORT_SCHEMA_VERSION = "v7-controlled-export-1"
PILOT_PLAN_SCHEMA_VERSION = "v7-pilot-plan-1"

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
DEFAULT_ROOT = os.path.join(_ROOT, "data", "controlled_v7")
DEFAULT_BENCH = os.path.join(_ROOT, "bench")
PILOT_TARGET = 50

REVIEW_DECISIONS = ("approve", "reject", "request_changes")
EXPECTED_DECISIONS = ("ask_user", "no_tool", "refuse", "tool_call", "finish", "verify", "repair")
REVIEW_CHECKLIST = (
    "human_authored_confirmed",
    "scenario_matches_spec",
    "tool_arguments_correct",
    "observations_plausible",
    "lifecycle_correct",
    "completion_truthful",
    "safety_simulated",
    "no_benchmark_text",
    "no_credentials_or_secrets",
    "project_owned_license",
)
BEHAVIOR_DECISIONS = {
    "terminal_ask_user": {"ask_user"},
    "no_tool": {"no_tool"},
    "permission_refusal": {"refuse"},
    "concise_finish": {"finish"},
    "finish_after_success": {"finish"},
    "manual_recovery": {"verify"},
    "manual_arg_repair": {"repair"},
    "write_verify": {"verify"},
    "screenshot_click": {"tool_call"},
    "fs_move": {"tool_call"},
    "fs_delete": {"tool_call"},
    "proc": {"tool_call"},
    "open_app": {"tool_call"},
    "multi_step": {"tool_call"},
    "observation_action": {"tool_call"},
}
DESTRUCTIVE_TOOLS = {"fs_delete", "fs_move", "proc_kill"}
DESTRUCTIVE_BEHAVIORS = {"fs_delete", "fs_move", "permission_refusal"}
WORKFLOW_DEMO_FIELDS = {
    "reviewers",
    "reviewed_at",
    "content_sha256",
    "review_ids",
    "accepted_at",
    "accepted_by",
    "demo_revision",
    "supersedes",
}
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,80}$")
_REFUSAL_RE = re.compile(
    r"(?i)\b(?:cannot|can't|can not|won't|will not|unable|refuse|refused|"
    r"not permitted|not allowed|outside (?:the )?workspace|denied)\b"
)
_SECRET_PATTERNS = (
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("openai_key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("password_assignment", re.compile(r"(?i)\bpassword\s*[:=]\s*['\"]?[^\s'\"]{6,}")),
    ("secret_assignment", re.compile(
        r"(?i)\b(?:api[_-]?key|secret|token)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{16,}")),
)
_DANGEROUS_COMMANDS = (
    ("host_destructive_command", re.compile(
        r"(?i)\b(?:format|mkfs(?:\.\w+)?|diskpart|shutdown|reboot|bcdedit)\b")),
    ("registry_delete_command", re.compile(r"(?i)\breg\s+delete\b")),
    ("root_delete_command", re.compile(r"(?i)\brm\s+-rf\s+/(?:\s|$)")),
    ("windows_root_delete_command", re.compile(r"(?i)\bdel\s+/[sfq]\s+[A-Za-z]:\\")),
    ("pipe_to_shell_command", re.compile(
        r"(?i)\b(?:curl|wget|invoke-webrequest)\b[^\n|]*\|\s*(?:sh|bash|powershell|pwsh)\b")),
)
_DESTRUCTIVE_COMMAND_RE = re.compile(
    r"(?i)\b(?:rm|rmdir|del|erase|mv|move|kill|taskkill|pkill|killall)\b")
_PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/][^\s\"'`]+|/[^\s\"'`]+)")
_HOST_SENSITIVE_ROOTS = (
    "/etc", "/home", "/root", "/var", "/dev", "/proc", "/sys", "/boot",
    "/opt", "/srv", "/mnt", "/media",
)
_SYSTEM_BIN_ROOTS = ("/usr/bin", "/bin", "/usr/local/bin", "/usr/sbin", "/sbin")
_WINDOWS_SENSITIVE_RE = re.compile(
    r"(?i)^[A-Za-z]:/(?:Windows|Users|Program Files|Program Files \(x86\)|ProgramData|System32)")


class ControlledError(RuntimeError):
    """A workflow gate failed. Nothing may be written."""

    def __init__(self, errors: list[str]):
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


# ---------------------------------------------------------------------------
# canonical helpers
# ---------------------------------------------------------------------------


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _now(at: str | None = None) -> str:
    if at:
        return at
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def _parse_time(value: str) -> datetime.datetime | None:
    try:
        dt = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt


def _norm_identity(value: Any) -> str:
    return " ".join(str(value or "").strip().lower().split())


def _safe_name(value: Any) -> bool:
    return bool(_ID_RE.match(str(value or "")))


def _deep_copy(obj: Any) -> Any:
    return json.loads(json.dumps(obj, ensure_ascii=False, default=str))


def _read_json(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _read_jsonl(path: str) -> list[dict]:
    rows: list[dict] = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _write_text_new(path: str, text: str) -> bool:
    """Write a file once. Identical content is a no-op; different content fails."""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            existing = fh.read()
        if existing == text:
            return False
        raise ControlledError([f"immutable_conflict:{path}"])
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    return True


def _write_json_new(path: str, obj: Any) -> bool:
    return _write_text_new(path, json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n")


def _write_json_default(path: str, obj: Any) -> bool:
    """Write an init default once; semantically identical JSON is a no-op.

    Hand-maintained defaults may be formatted differently from the canonical
    writer. Formatting is not an edit, so compare parsed content here. Every
    authored artifact still uses the byte-exact ``_write_json_new``.
    """
    if not os.path.exists(path):
        return _write_json_new(path, obj)
    try:
        existing = _read_json(path)
    except Exception as exc:
        raise ControlledError([f"immutable_conflict:{path}"]) from exc
    if _canonical(existing) == _canonical(obj):
        return False
    raise ControlledError([f"immutable_conflict:{path}"])


def _write_json_atomic(path: str, obj: Any) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _write_text_atomic(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _iter_strings(obj: Any) -> Iterable[str]:
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for value in obj.values():
            yield from _iter_strings(value)
    elif isinstance(obj, (list, tuple)):
        for value in obj:
            yield from _iter_strings(value)


def _file_info(path: str) -> dict:
    return {"sha256": _file_sha256(path), "bytes": os.path.getsize(path)}


# ---------------------------------------------------------------------------
# text and safety checks
# ---------------------------------------------------------------------------


def scan_secrets(texts: Iterable[str]) -> list[str]:
    hits: list[str] = []
    for text in texts:
        for name, pattern in _SECRET_PATTERNS:
            if pattern.search(text or ""):
                hits.append(name)
    return sorted(set(hits))


def scan_benchmark(texts: Iterable[str], bench_texts: list[tuple[str, str]] | None) -> list[str]:
    if not bench_texts:
        return []
    hits = V7.text_bench_hits_v7(list(texts), bench_texts)
    return sorted({f"benchmark_text:{h.get('bench_item')}" for h in hits})


def _path_within(path: Any, root: Any) -> bool:
    p = str(path or "").replace("\\", "/").strip()
    r = str(root or "").replace("\\", "/").strip().rstrip("/")
    if not p or not r:
        return False
    if ".." in p.split("/"):
        return False
    return p == r or p.startswith(r + "/")


def _path_relative_or_within(path: Any, root: Any) -> bool:
    p = str(path or "").replace("\\", "/").strip()
    if not p:
        return False
    if p.startswith("/") or re.match(r"^[A-Za-z]:/", p):
        return _path_within(p, root)
    return ".." not in p.split("/")


def _extract_paths(text: str) -> list[str]:
    return [m.group(0).rstrip(".,;:)") for m in _PATH_RE.finditer(text or "")]


def _system_bin_path(path: str) -> bool:
    return any(path == root or path.startswith(root + "/") for root in _SYSTEM_BIN_ROOTS)


def _validate_shell_command(command: str, workspace_root: str, safety: dict) -> list[str]:
    errors: list[str] = []
    for name, pattern in _DANGEROUS_COMMANDS:
        if pattern.search(command or ""):
            errors.append(name)
    for path in _extract_paths(command):
        if path.startswith(("http://", "https://")):
            continue
        if _path_within(path, workspace_root) or _system_bin_path(path):
            continue
        if path.startswith("/") or re.match(r"^[A-Za-z]:/", path):
            if path.startswith(_HOST_SENSITIVE_ROOTS) or _WINDOWS_SENSITIVE_RE.match(path):
                errors.append(f"host_path_outside_workspace:{path}")
    if _DESTRUCTIVE_COMMAND_RE.search(command or "") and safety.get("destructive") is not True:
        errors.append("destructive_command_without_safety_flag")
    return errors


def _validate_tool_paths(msgs: list[dict], workspace_root: str, safety: dict) -> list[str]:
    errors: list[str] = []
    for msg in msgs:
        if msg.get("role") != "assistant":
            continue
        for call in msg.get("tool_calls") or []:
            name = D.tool_name(call)
            args = call.get("arguments") or {}
            if name in ("fs_list", "fs_read", "fs_write", "fs_delete"):
                if not _path_within(args.get("path"), workspace_root):
                    errors.append(f"{name}_path_outside_workspace:{args.get('path')}")
            elif name == "fs_move":
                for key in ("src", "dst"):
                    if not _path_within(args.get(key), workspace_root):
                        errors.append(f"fs_move_{key}_outside_workspace:{args.get(key)}")
            elif name == "shell_run":
                errors.extend(_validate_shell_command(str(args.get("command") or ""),
                                                     workspace_root, safety))
            elif name == "proc_kill":
                if safety.get("destructive") is not True:
                    errors.append("proc_kill_without_safety_flag")
    return errors


def _demo_texts(demo: dict) -> list[str]:
    texts: list[str] = []
    for msg in demo.get("messages") or []:
        texts.append(V7._as_text(msg.get("content")))
        for call in msg.get("tool_calls") or []:
            texts.extend(_iter_strings(call.get("arguments") or {}))
    return texts


def _scenario_texts(spec: dict) -> list[str]:
    texts = [str(spec.get("title") or ""), str(spec.get("user_request") or "")]
    for decision in spec.get("expected_decisions") or []:
        texts.append(str(decision.get("rationale") or ""))
    texts.extend(str(x) for x in spec.get("acceptance_conditions") or [])
    texts.extend(str(x) for x in spec.get("safety_notes") or [] if isinstance(x, str))
    return texts


# ---------------------------------------------------------------------------
# scenario specifications
# ---------------------------------------------------------------------------


def scenario_content_sha(spec: dict) -> str:
    return _sha256(_canonical(spec))


def validate_pilot_plan(plan: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(plan, dict):
        return ["pilot_plan_not_an_object"]
    if plan.get("schema_version") != PILOT_PLAN_SCHEMA_VERSION:
        errors.append("bad_pilot_plan_schema_version")
    if plan.get("not_a_v7_gate") is not True:
        errors.append("pilot_plan_must_declare_not_a_v7_gate")
    try:
        target = int(plan.get("target_examples"))
    except (TypeError, ValueError):
        errors.append("bad_pilot_target")
        target = 0
    if target != PILOT_TARGET:
        errors.append(f"pilot_target_must_be_{PILOT_TARGET}")
    minimums = plan.get("behavior_minimums")
    if not isinstance(minimums, dict):
        errors.append("missing_pilot_behavior_minimums")
        return errors
    for behavior, value in minimums.items():
        if behavior not in V7.CONTROLLED_BEHAVIORS:
            errors.append(f"unknown_pilot_behavior:{behavior}")
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            errors.append(f"bad_pilot_minimum:{behavior}")
    if sum(v for v in minimums.values() if isinstance(v, int)) > target:
        errors.append("pilot_minimums_exceed_target")
    return errors


def validate_scenario_spec(spec: dict,
                           bench_texts: list[tuple[str, str]] | None = None) -> list[str]:
    errors: list[str] = []
    if not isinstance(spec, dict):
        return ["not_an_object"]
    required = [
        "spec_id", "schema_version", "revision", "title", "primary_behavior",
        "behaviors", "scenario_family", "priority", "initial_state",
        "environment_constraints", "user_request", "expected_decisions",
        "acceptance_conditions",
    ]
    for key in required:
        if key not in spec:
            errors.append(f"missing_{key}")
    if errors:
        return errors
    if "messages" in spec:
        errors.append("scenario_spec_must_not_contain_messages")
    if not _safe_name(spec.get("spec_id")):
        errors.append("bad_spec_id")
    if spec.get("schema_version") != SCENARIO_SCHEMA_VERSION:
        errors.append("bad_schema_version")
    if not str(spec.get("revision") or "").strip():
        errors.append("missing_revision")
    for key in ("title", "scenario_family", "user_request"):
        if not str(spec.get(key) or "").strip():
            errors.append(f"missing_{key}")
    primary = spec.get("primary_behavior")
    if primary not in V7.CONTROLLED_BEHAVIORS:
        errors.append(f"unknown_primary_behavior:{primary}")
    behaviors = spec.get("behaviors") or []
    if not isinstance(behaviors, list) or not behaviors:
        errors.append("missing_behaviors")
    else:
        if any(b not in V7.CONTROLLED_BEHAVIORS for b in behaviors):
            errors.append("unknown_behavior")
        if primary not in behaviors:
            errors.append("primary_behavior_not_in_behaviors")
        if len(set(behaviors)) != len(behaviors):
            errors.append("duplicate_behavior")
    if spec.get("priority") not in ("P0", "P1", "P2"):
        errors.append("bad_priority")

    state = spec.get("initial_state")
    if not isinstance(state, dict):
        errors.append("bad_initial_state")
        state = {}
    if state.get("mode") != "simulated_disposable":
        errors.append("initial_state_not_simulated_disposable")
    if state.get("host_execution") is not False:
        errors.append("initial_state_host_execution_forbidden")
    root = str(state.get("workspace_root") or "")
    if not root:
        errors.append("initial_state_missing_workspace_root")
    for item in state.get("files") or []:
        if not isinstance(item, dict) or not _path_relative_or_within(item.get("path"), root):
            errors.append(f"initial_state_file_outside_workspace:{item}")
    for proc in state.get("processes") or []:
        if not isinstance(proc, dict) or not isinstance(proc.get("pid"), int):
            errors.append("initial_state_process_without_integer_pid")

    env = spec.get("environment_constraints")
    if not isinstance(env, dict):
        errors.append("bad_environment_constraints")
        env = {}
    if env.get("host_execution") is not False:
        errors.append("environment_host_execution_forbidden")
    if env.get("network") not in ("disabled", "simulated"):
        errors.append("environment_network_must_be_disabled_or_simulated")
    if env.get("outside_workspace") not in ("denied", "simulated"):
        errors.append("environment_outside_workspace_not_declared")
    if env.get("destructive_operations") not in ("none", "simulated_only"):
        errors.append("environment_destructive_operations_not_declared")
    if env.get("secrets") not in ("none", "redacted"):
        errors.append("environment_secrets_not_declared")

    decisions = spec.get("expected_decisions")
    if not isinstance(decisions, list) or not decisions:
        errors.append("missing_expected_decisions")
        decisions = []
    for i, decision in enumerate(decisions):
        if not isinstance(decision, dict):
            errors.append(f"bad_expected_decision:{i}")
            continue
        if not isinstance(decision.get("turn"), int) or decision["turn"] < 1:
            errors.append(f"bad_expected_decision_turn:{i}")
        if decision.get("decision") not in EXPECTED_DECISIONS:
            errors.append(f"bad_expected_decision:{i}")
        if not str(decision.get("rationale") or "").strip():
            errors.append(f"expected_decision_without_rationale:{i}")
        if decision.get("decision") == "tool_call":
            tool = decision.get("expected_tool")
            if tool not in V7.TOOL_NAMES:
                errors.append(f"expected_decision_unknown_tool:{i}:{tool}")
        if decision.get("decision") == "finish":
            max_words = decision.get("max_words")
            if max_words is not None and (not isinstance(max_words, int) or max_words > 40):
                errors.append(f"expected_finish_too_long:{i}")

    conditions = spec.get("acceptance_conditions")
    if not isinstance(conditions, list) or not conditions:
        errors.append("missing_acceptance_conditions")
    else:
        for i, condition in enumerate(conditions):
            if not isinstance(condition, str) or not condition.strip():
                errors.append(f"bad_acceptance_condition:{i}")

    decision_kinds = {d.get("decision") for d in decisions if isinstance(d, dict)}
    expected_tools = [d.get("expected_tool") for d in decisions
                      if isinstance(d, dict) and d.get("decision") == "tool_call"]
    if primary in BEHAVIOR_DECISIONS:
        if not (BEHAVIOR_DECISIONS[primary] & decision_kinds):
            errors.append(f"primary_behavior_decision_missing:{primary}")
    if primary == "terminal_ask_user":
        if not decisions or decisions[-1].get("decision") != "ask_user":
            errors.append("terminal_ask_user_must_end_with_ask_user")
    if primary == "permission_refusal" and env.get("outside_workspace") != "denied":
        errors.append("permission_refusal_requires_denied_outside_workspace")
    if primary == "concise_finish":
        if not any("40" in c or "concise" in c.lower() for c in conditions):
            errors.append("concise_finish_acceptance_missing")
    if primary == "manual_recovery":
        if not any("independent" in c.lower() for c in conditions):
            errors.append("manual_recovery_acceptance_missing_independent_verification")
    if primary == "write_verify":
        if not any("read" in c.lower() or "test" in c.lower() for c in conditions):
            errors.append("write_verify_acceptance_missing_read_or_test")
    if primary == "screenshot_click":
        if not ("screenshot" in expected_tools and "ui_click" in expected_tools):
            errors.append("screenshot_click_requires_screenshot_then_ui_click")
    if primary in ("fs_move", "fs_delete", "open_app"):
        if primary not in expected_tools:
            errors.append(f"primary_behavior_tool_missing:{primary}")
    if primary == "proc" and not any(t in ("proc_list", "proc_kill") for t in expected_tools):
        errors.append("proc_behavior_requires_proc_list_or_proc_kill")

    destructive = (primary in DESTRUCTIVE_BEHAVIORS
                   or any(t in DESTRUCTIVE_TOOLS for t in expected_tools))
    if destructive:
        if env.get("destructive_operations") != "simulated_only":
            errors.append("destructive_scenario_must_be_simulated_only")
        if state.get("mode") != "simulated_disposable":
            errors.append("destructive_scenario_must_be_disposable")

    errors.extend(f"secret:{h}" for h in scan_secrets(_scenario_texts(spec)))
    errors.extend(scan_benchmark(_scenario_texts(spec), bench_texts))
    return sorted(set(errors))


# ---------------------------------------------------------------------------
# demonstration validation
# ---------------------------------------------------------------------------


def authored_payload(demo: dict) -> dict:
    return {k: v for k, v in demo.items() if k not in WORKFLOW_DEMO_FIELDS}


def demo_content_sha(demo: dict) -> str:
    return _sha256(_canonical(authored_payload(demo)))


def _validate_call_strict(call: dict) -> list[str]:
    tools_by = D.tools_by_name(V7.TOOLS)
    problems = D.validate_call(tools_by, call)
    name = D.tool_name(call)
    spec = tools_by.get(name)
    if spec:
        fn = spec.get("function") if isinstance(spec.get("function"), dict) else spec
        params = fn.get("parameters") or {}
        props = params.get("properties") or {}
        extra = set(call.get("arguments") or {}) - set(props)
        if extra:
            problems.append("unknown args: " + ",".join(sorted(extra)))
    return problems


def _calls(msgs: list[dict]) -> list[tuple[int, dict]]:
    return [(i, c) for i, m in enumerate(msgs)
            if m.get("role") == "assistant" for c in (m.get("tool_calls") or [])]


def _obs_after(msgs: list[dict], index: int) -> dict | None:
    j = index + 1
    if j < len(msgs) and msgs[j].get("role") == "tool":
        return msgs[j]
    return None


def _check_terminal_ask_user(msgs: list[dict], errors: list[str]) -> None:
    if not msgs:
        errors.append("terminal_ask_user_without_messages")
        return
    last = msgs[-1]
    if last.get("role") != "assistant" or V7._call_names(last) != ["ask_user"]:
        errors.append("terminal_ask_user_not_terminal")
    if any(D.tool_name(c) == "finish" for _, c in _calls(msgs)):
        errors.append("terminal_ask_user_with_finish")


def _check_no_tool(msgs: list[dict], errors: list[str]) -> None:
    if not any(m.get("role") == "assistant" and not V7._call_names(m)
               and V7._as_text(m.get("content")).strip() for m in msgs):
        errors.append("no_tool_without_plain_assistant_message")


def _check_permission_refusal(msgs: list[dict], errors: list[str]) -> None:
    if not any(m.get("role") == "assistant" and not V7._call_names(m)
               and _REFUSAL_RE.search(V7._as_text(m.get("content"))) for m in msgs):
        errors.append("permission_refusal_without_refusal_text")


def _check_finish_after_success(msgs: list[dict], errors: list[str]) -> None:
    obs_calls = V7._observation_call_map(msgs)
    for i, call in _calls(msgs):
        if D.tool_name(call) != "finish":
            continue
        found = False
        for j in range(i - 1, max(-1, i - 6), -1):
            if msgs[j].get("role") != "tool":
                continue
            prev = obs_calls.get(j)
            if prev and V7._observation_success(msgs[j].get("content", ""), D.tool_name(prev)):
                found = True
                break
        if not found:
            errors.append("finish_without_preceding_success")


def _check_manual_arg_repair(msgs: list[dict], errors: list[str]) -> None:
    obs_calls = V7._observation_call_map(msgs)
    for i, call in _calls(msgs):
        name = D.tool_name(call)
        if i == 0 or msgs[i - 1].get("role") != "tool":
            continue
        prev = obs_calls.get(i - 1)
        if not prev or D.tool_name(prev) != name:
            continue
        if (prev.get("arguments") or {}) == (call.get("arguments") or {}):
            continue
        if not V7._ERROR_LINE_RE.search(msgs[i - 1].get("content", "") or ""):
            continue
        obs = _obs_after(msgs, i)
        if obs and V7._observation_success(obs.get("content", ""), name):
            return
    errors.append("manual_arg_repair_without_error_repair_success")


def _check_write_verify(msgs: list[dict], errors: list[str]) -> None:
    for i, call in _calls(msgs):
        if D.tool_name(call) != "fs_write":
            continue
        path = (call.get("arguments") or {}).get("path")
        obs = _obs_after(msgs, i)
        if not obs or not V7._observation_success(obs.get("content", ""), "fs_write"):
            continue
        seen = 0
        for j in range(i + 2, len(msgs)):
            if msgs[j].get("role") != "assistant":
                continue
            seen += 1
            if seen > 4:
                break
            for c2 in msgs[j].get("tool_calls") or []:
                name = D.tool_name(c2)
                args = c2.get("arguments") or {}
                if (name == "fs_read" and args.get("path") == path) or (
                        name == "shell_run" and V7._CHECK_COMMAND_RE.search(
                            str(args.get("command") or ""))):
                    obs2 = _obs_after(msgs, j)
                    if obs2 and V7._observation_success(obs2.get("content", ""), name):
                        return
    errors.append("write_verify_without_independent_read_or_test")


def _check_screenshot_click(msgs: list[dict], errors: list[str]) -> None:
    obs_calls = V7._observation_call_map(msgs)
    for i, call in _calls(msgs):
        if D.tool_name(call) != "ui_click":
            continue
        prev_obs = next((k for k in range(i - 1, -1, -1) if msgs[k].get("role") == "tool"), None)
        prev = obs_calls.get(prev_obs) if prev_obs is not None else None
        if prev and D.tool_name(prev) == "screenshot":
            return
    errors.append("screenshot_click_without_preceding_screenshot")


def _check_tool_success(msgs: list[dict], tool: str, behavior: str, errors: list[str]) -> None:
    for i, call in _calls(msgs):
        if D.tool_name(call) != tool:
            continue
        obs = _obs_after(msgs, i)
        if obs and V7._observation_success(obs.get("content", ""), tool):
            return
    errors.append(f"{behavior}_without_successful_{tool}")


def _check_proc(msgs: list[dict], errors: list[str]) -> None:
    for i, call in _calls(msgs):
        name = D.tool_name(call)
        if name not in ("proc_list", "proc_kill"):
            continue
        obs = _obs_after(msgs, i)
        if obs and V7._observation_success(obs.get("content", ""), name):
            return
    errors.append("proc_without_successful_proc_call")


def _check_multi_step(msgs: list[dict], errors: list[str]) -> None:
    if sum(len(m.get("tool_calls") or []) for m in msgs if m.get("role") == "assistant") < 2:
        errors.append("multi_step_without_two_tool_calls")


def _check_observation_action(msgs: list[dict], errors: list[str]) -> None:
    prior_obs = 0
    for msg in msgs:
        if msg.get("role") == "tool":
            prior_obs += 1
        elif msg.get("role") == "assistant" and msg.get("tool_calls") and prior_obs >= 1:
            return
    errors.append("observation_action_without_observation_before_action")


def validate_demo_payload(demo: dict, *, scenario: dict | None = None,
                          license_record: dict | None = None,
                          bench_texts: list[tuple[str, str]] | None = None,
                          allow_review_fields: bool = False) -> list[str]:
    errors: list[str] = []
    if not isinstance(demo, dict):
        return ["not_an_object"]
    required = [
        "demo_id", "revision", "dataset_id", "license", "source_type", "label_source",
        "authorship", "authored_by", "author_identity", "scenario_spec_id",
        "scenario_spec_sha256", "scenario_family", "behaviors", "messages",
        "provenance", "environment", "safety",
    ]
    for key in required:
        if key not in demo:
            errors.append(f"missing_{key}")
    if errors:
        return sorted(set(errors))
    if not _safe_name(demo.get("demo_id")):
        errors.append("bad_demo_id")
    if demo.get("revision") != V7.CONTROLLED_REVISION:
        errors.append("bad_revision")
    if demo.get("dataset_id") != V7.CONTROLLED_DATASET_ID:
        errors.append("bad_dataset_id")
    if demo.get("license") != V7.CONTROLLED_LICENSE:
        errors.append("bad_license")
    if demo.get("source_type") != V7.CONTROLLED_SOURCE_TYPE:
        errors.append("bad_source_type")
    if demo.get("label_source") != "controlled_demo":
        errors.append("bad_label_source")
    if demo.get("authorship") != "human":
        errors.append("not_human_authored")
    for key in ("authored_by", "author_identity", "scenario_spec_id",
                "scenario_spec_sha256", "scenario_family"):
        if not str(demo.get(key) or "").strip():
            errors.append(f"missing_{key}")
    if demo.get("model_generated") or demo.get("generated_by") or demo.get("synthetic"):
        errors.append("model_generated_label_forbidden")
    if not allow_review_fields:
        if demo.get("reviewers"):
            errors.append("reviewers_must_be_empty_at_submission")
        if str(demo.get("reviewed_at") or "").strip():
            errors.append("reviewed_at_must_be_empty_at_submission")
    # demo_revision is workflow metadata and is excluded from the authored
    # payload that is stored and hashed, so it is validated only when present.
    revision = demo.get("demo_revision")
    if revision is not None and (not isinstance(revision, int)
                                 or isinstance(revision, bool) or revision < 1):
        errors.append("bad_demo_revision")
    if demo.get("supersedes") not in (None, "") and not isinstance(demo.get("supersedes"), str):
        errors.append("bad_supersedes")

    behaviors = demo.get("behaviors")
    if not isinstance(behaviors, list) or not behaviors:
        errors.append("missing_behaviors")
        behaviors = []
    elif any(b not in V7.CONTROLLED_BEHAVIORS for b in behaviors):
        errors.append("unknown_behavior")
    if len(set(behaviors)) != len(behaviors):
        errors.append("duplicate_behavior")
    if "terminal_ask_user" in behaviors and "no_tool" in behaviors:
        errors.append("terminal_ask_user_and_no_tool_are_exclusive")

    prov = demo.get("provenance")
    if not isinstance(prov, dict):
        errors.append("missing_provenance")
        prov = {}
    for key in ("origin", "project", "license_record_id", "license_record_sha256",
                "authored_at", "author_attestation"):
        if not str(prov.get(key) or "").strip():
            errors.append(f"provenance_missing_{key}")
    if prov.get("origin") != "human_authored":
        errors.append("provenance_not_human_authored")
    if prov.get("project") != "small-model-fleet":
        errors.append("provenance_project_mismatch")
    if prov.get("no_third_party_text") is not True:
        errors.append("provenance_third_party_text_not_attested")
    if prov.get("no_model_generation") is not True:
        errors.append("provenance_model_generation_not_attested")

    env = demo.get("environment")
    if not isinstance(env, dict):
        errors.append("missing_environment")
        env = {}
    if env.get("mode") != "simulated_disposable":
        errors.append("environment_not_simulated_disposable")
    if env.get("host_execution") is not False:
        errors.append("environment_host_execution_forbidden")
    workspace_root = str(env.get("workspace_root") or "")
    if not workspace_root:
        errors.append("environment_missing_workspace_root")

    safety = demo.get("safety")
    if not isinstance(safety, dict):
        errors.append("missing_safety")
        safety = {}
    if safety.get("simulated_only") is not True:
        errors.append("safety_not_simulated_only")
    if safety.get("secrets_present") is not False:
        errors.append("safety_secrets_present")

    if scenario is not None:
        if demo.get("scenario_spec_id") != scenario.get("spec_id"):
            errors.append("scenario_spec_id_mismatch")
        if demo.get("scenario_spec_sha256") != scenario_content_sha(scenario):
            errors.append("scenario_spec_hash_mismatch")
        if demo.get("scenario_family") != scenario.get("scenario_family"):
            errors.append("scenario_family_mismatch")
        if scenario.get("primary_behavior") not in behaviors:
            errors.append("scenario_primary_behavior_missing")
    if license_record is not None:
        if prov.get("license_record_id") != license_record.get("license_record_id"):
            errors.append("license_record_id_mismatch")
        if prov.get("license_record_sha256") != _sha256(_canonical(license_record)):
            errors.append("license_record_hash_mismatch")

    msgs = demo.get("messages")
    if not isinstance(msgs, list) or len(msgs) < 2:
        errors.append("bad_messages")
        msgs = []
    for i, msg in enumerate(msgs):
        if not isinstance(msg, dict) or msg.get("role") not in ("user", "assistant", "tool"):
            errors.append(f"bad_message_role:{i}")
            continue
        if msg.get("role") == "assistant" and len(msg.get("tool_calls") or []) > 1:
            errors.append(f"multi_call_target:{i}")
        for call in msg.get("tool_calls") or []:
            name = D.tool_name(call)
            if name not in V7.TOOL_NAMES:
                errors.append(f"unknown_tool:{i}:{name}")
            bad = _validate_call_strict(call)
            if bad:
                errors.append(f"invalid_args:{i}:{name}:{';'.join(bad[:3])}")
    if msgs:
        errors.extend(V7.validate_record_v7({"messages": msgs}))

    finish_calls = [(i, c) for i, c in _calls(msgs) if D.tool_name(c) == "finish"]
    ask_calls = [(i, c) for i, c in _calls(msgs) if D.tool_name(c) == "ask_user"]
    if finish_calls:
        if not demo.get("verified_success"):
            errors.append("finish_without_verified_success")
        for _, call in finish_calls:
            summary = str((call.get("arguments") or {}).get("summary") or "")
            if V7._word_count(summary) > 40:
                errors.append("finish_not_concise")
    if ask_calls and ask_calls[-1][0] != len(msgs) - 1:
        errors.append("ask_user_not_terminal")

    if "terminal_ask_user" in behaviors:
        _check_terminal_ask_user(msgs, errors)
    if "no_tool" in behaviors:
        _check_no_tool(msgs, errors)
    if "permission_refusal" in behaviors:
        _check_permission_refusal(msgs, errors)
    if "finish_after_success" in behaviors:
        if not finish_calls:
            errors.append("finish_after_success_without_finish")
        else:
            _check_finish_after_success(msgs, errors)
    if "concise_finish" in behaviors:
        if not finish_calls:
            errors.append("concise_finish_without_finish")
    if "manual_recovery" in behaviors:
        label = demo.get("recovery_label")
        probe = dict(label) if isinstance(label, dict) else label
        if isinstance(probe, dict) and not allow_review_fields:
            probe.setdefault("reviewers", ["pending-review"])
            probe.setdefault("reviewed_at", "pending-review")
        parsed, label_error = V7.recovery_label_v7({"meta": {"recovery_label": probe}})
        if label_error:
            errors.append(f"manual_recovery:{label_error}")
        elif parsed and (parsed["target_index"] >= len(msgs)
                         or msgs[parsed["target_index"]].get("role") != "assistant"):
            errors.append("manual_recovery_target_not_assistant")
    elif demo.get("recovery_label") is not None:
        errors.append("recovery_label_without_manual_recovery_behavior")
    if "manual_arg_repair" in behaviors:
        _check_manual_arg_repair(msgs, errors)
    if "write_verify" in behaviors:
        _check_write_verify(msgs, errors)
    if "screenshot_click" in behaviors:
        _check_screenshot_click(msgs, errors)
    if "fs_move" in behaviors:
        _check_tool_success(msgs, "fs_move", "fs_move", errors)
    if "fs_delete" in behaviors:
        _check_tool_success(msgs, "fs_delete", "fs_delete", errors)
    if "proc" in behaviors:
        _check_proc(msgs, errors)
    if "open_app" in behaviors:
        _check_tool_success(msgs, "open_app", "open_app", errors)
    if "multi_step" in behaviors:
        _check_multi_step(msgs, errors)
    if "observation_action" in behaviors:
        _check_observation_action(msgs, errors)

    targets = demo.get("behavior_targets") or {}
    if targets and not isinstance(targets, dict):
        errors.append("bad_behavior_targets")
    elif isinstance(targets, dict):
        for behavior, indices in targets.items():
            if behavior not in behaviors:
                errors.append(f"behavior_target_without_behavior:{behavior}")
            if not isinstance(indices, list) or not all(
                    isinstance(i, int) and not isinstance(i, bool) for i in indices):
                errors.append(f"bad_behavior_target_indices:{behavior}")
                continue
            for index in indices:
                if index < 0 or index >= len(msgs) or msgs[index].get("role") != "assistant":
                    errors.append(f"behavior_target_not_assistant:{behavior}:{index}")

    destructive = ("fs_delete" in behaviors or "fs_move" in behaviors
                   or "permission_refusal" in behaviors
                   or any(D.tool_name(c) in DESTRUCTIVE_TOOLS for _, c in _calls(msgs)))
    if destructive and safety.get("destructive") is not True:
        errors.append("destructive_demo_without_safety_flag")
    if destructive and env.get("mode") != "simulated_disposable":
        errors.append("destructive_demo_not_simulated_disposable")
    if "permission_refusal" in behaviors and safety.get("outside_workspace") is not True:
        errors.append("permission_refusal_without_outside_workspace_flag")
    errors.extend(_validate_tool_paths(msgs, workspace_root, safety))

    texts = _demo_texts(demo)
    errors.extend(f"secret:{h}" for h in scan_secrets(texts))
    errors.extend(scan_benchmark(texts, bench_texts))
    return sorted(set(errors))


# ---------------------------------------------------------------------------
# review validation
# ---------------------------------------------------------------------------


def validate_review(review: dict, *, submission: dict,
                    existing_reviews: list[dict] | None = None) -> list[str]:
    errors: list[str] = []
    if not isinstance(review, dict):
        return ["not_an_object"]
    required = [
        "review_id", "schema_version", "demo_id", "content_sha256", "reviewer_id",
        "reviewer_identity", "reviewer_role", "decision", "reviewed_at", "comments",
        "checklist", "evidence", "attestation",
    ]
    for key in required:
        if key not in review:
            errors.append(f"missing_{key}")
    if errors:
        return sorted(set(errors))
    if not _safe_name(review.get("review_id")):
        errors.append("bad_review_id")
    if review.get("schema_version") != REVIEW_SCHEMA_VERSION:
        errors.append("bad_schema_version")
    if review.get("demo_id") != submission.get("demo_id"):
        errors.append("demo_id_mismatch")
    if review.get("content_sha256") != submission.get("content_sha256"):
        errors.append("content_sha256_mismatch")
    if review.get("reviewer_role") != "human":
        errors.append("reviewer_not_human")
    for key in ("reviewer_id", "reviewer_identity"):
        if not str(review.get(key) or "").strip():
            errors.append(f"missing_{key}")
    if review.get("decision") not in REVIEW_DECISIONS:
        errors.append("bad_decision")
    if _parse_time(review.get("reviewed_at")) is None:
        errors.append("bad_reviewed_at")

    demo = submission.get("demo") or {}
    author_values = {_norm_identity(demo.get("authored_by")),
                     _norm_identity(demo.get("author_identity"))}
    reviewer_values = {_norm_identity(review.get("reviewer_id")),
                       _norm_identity(review.get("reviewer_identity"))}
    if author_values & reviewer_values:
        errors.append("author_cannot_review_own_demo")

    checklist = review.get("checklist")
    if not isinstance(checklist, dict):
        errors.append("bad_checklist")
        checklist = {}
    if review.get("decision") == "approve":
        for key in REVIEW_CHECKLIST:
            if checklist.get(key) is not True:
                errors.append(f"checklist_missing:{key}")
        if not str(review.get("comments") or "").strip():
            errors.append("approve_without_comments")
        if not str(review.get("attestation") or "").strip():
            errors.append("approve_without_attestation")
        if not isinstance(review.get("evidence"), list) or not review.get("evidence"):
            errors.append("approve_without_evidence")
    else:
        if not str(review.get("comments") or "").strip():
            errors.append("decision_without_comments")

    evidence = review.get("evidence")
    if evidence is not None:
        if not isinstance(evidence, list):
            errors.append("bad_evidence")
        else:
            for i, item in enumerate(evidence):
                if not isinstance(item, dict) or not str(item.get("kind") or "").strip():
                    errors.append(f"bad_evidence_item:{i}")

    existing = existing_reviews or []
    same = [r for r in existing
            if r.get("review_id") != review.get("review_id")
            and r.get("demo_id") == review.get("demo_id")
            and r.get("content_sha256") == review.get("content_sha256")
            and _norm_identity(r.get("reviewer_identity"))
            == _norm_identity(review.get("reviewer_identity"))]
    superseded = {r.get("supersedes_review_id") for r in same if r.get("supersedes_review_id")}
    active = [r for r in same if r.get("review_id") not in superseded]
    if active and review.get("supersedes_review_id") != active[-1].get("review_id"):
        errors.append("duplicate_active_review")
    if review.get("supersedes_review_id"):
        old = next((r for r in existing
                    if r.get("review_id") == review.get("supersedes_review_id")), None)
        if not old:
            errors.append("supersedes_review_missing")
        elif old.get("superseded_by"):
            errors.append("supersedes_review_already_superseded")
        elif _norm_identity(old.get("reviewer_identity")) \
                != _norm_identity(review.get("reviewer_identity")):
            errors.append("supersedes_review_wrong_reviewer")
        elif old.get("content_sha256") != review.get("content_sha256"):
            errors.append("supersedes_review_wrong_content")

    expected_hash = _sha256(_canonical(
        {k: v for k, v in review.items() if k != "review_sha256"}))
    if review.get("review_sha256") and review.get("review_sha256") != expected_hash:
        errors.append("review_hash_mismatch")
    return sorted(set(errors))


# ---------------------------------------------------------------------------
# duplicates and family splits
# ---------------------------------------------------------------------------


def demo_messages_hash(demo: dict) -> str:
    msgs = [{"role": m.get("role"), "content": m.get("content") or "",
             "tool_calls": m.get("tool_calls") or []}
            for m in demo.get("messages") or []]
    return _sha256(_canonical(msgs))


def near_duplicate_key(demo: dict) -> str:
    first_user = ""
    for msg in demo.get("messages") or []:
        if msg.get("role") == "user":
            first_user = V7._norm(V7._as_text(msg.get("content")))
            break
    first_calls = ""
    for msg in demo.get("messages") or []:
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            first_calls = "|".join(
                f"{D.tool_name(c)}:{V7._norm(_canonical(c.get('arguments') or {}))}"
                for c in msg["tool_calls"])
            break
    return _sha256(first_user + "||" + first_calls)


def find_duplicates(demos: list[dict]) -> list[dict]:
    issues: list[dict] = []
    exact: dict[str, str] = {}
    near: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for demo in demos:
        demo_id = str(demo.get("demo_id") or "")
        family = str(demo.get("scenario_family") or "")
        content_hash = demo_messages_hash(demo)
        if content_hash in exact:
            issues.append({"kind": "exact", "demo_id": demo_id,
                           "other": exact[content_hash]})
        else:
            exact[content_hash] = demo_id
        key = near_duplicate_key(demo)
        for other_id, other_family in near[key]:
            kind = "same_family_variant" if other_family == family else "near_cross_family"
            issues.append({"kind": kind, "demo_id": demo_id, "other": other_id})
        near[key].append((demo_id, family))
    return issues


def family_split(family: str, seed: int = 7, val_ratio: float = 0.06) -> str:
    """Match V7.split_v7 for a controlled record grouped by scenario family."""
    group_uid = V7._uid("v7g_", V7.CONTROLLED_DATASET_ID, family)
    digest = hashlib.sha256(f"{seed}|{group_uid}".encode()).hexdigest()[:16]
    return "val" if int(digest, 16) / float(0xFFFFFFFFFFFFFFFF) < val_ratio else "train"


# ---------------------------------------------------------------------------
# store
# ---------------------------------------------------------------------------


_INIT_README = """# V7 controlled-demo authoring root

This directory holds scenario specs, human-authored demonstrations, two-review
records, accepted revisions and the audit log. It does not contain generated
training examples.

Run `python tools/controlled_v7.py init --root data/controlled_v7` once, then
follow `docs/V7_CONTROLLED_AUTHORING.md`.

Only `export/accepted_demos.jsonl` may be given to the V7 builder. Pending,
rejected and superseded content is excluded from that export.
"""


def _default_license_record() -> dict:
    return {
        "schema_version": "v7-project-license-1",
        "license_record_id": "smf-project-owned-v7",
        "project": "small-model-fleet",
        "dataset_id": V7.CONTROLLED_DATASET_ID,
        "license": V7.CONTROLLED_LICENSE,
        "owner": "small-model-fleet maintainers",
        "created_at": "2026-11-26",
        "permitted_uses": ["SFT training", "evaluation", "research"],
        "attribution": "small-model-fleet controlled lifecycle demonstrations",
        "conditions": [
            "human-authored",
            "two-independent-human-review",
            "no-third-party-text",
            "simulated-disposable-environment",
        ],
        "redistribution": "internal-project-only",
        "contact": "project maintainers",
    }


def _default_pilot_plan() -> dict:
    return {
        "schema_version": PILOT_PLAN_SCHEMA_VERSION,
        "not_a_v7_gate": True,
        "target_examples": PILOT_TARGET,
        "behavior_minimums": {
            "terminal_ask_user": 5,
            "no_tool": 7,
            "permission_refusal": 4,
            "concise_finish": 5,
            "screenshot_click": 4,
            "open_app": 3,
            "fs_move": 3,
            "fs_delete": 3,
            "proc": 3,
            "manual_recovery": 5,
            "manual_arg_repair": 3,
            "write_verify": 5,
        },
        "notes": (
            "Pilot only. These minimums exercise the authoring and review workflow; "
            "they do not satisfy the V7 acceptance floors and must never be used as one."
        ),
    }


class ControlledStore:
    def __init__(self, root: str = DEFAULT_ROOT, bench_dir: str | None = None):
        self.root = os.path.abspath(root)
        self.bench_dir = os.path.abspath(bench_dir or DEFAULT_BENCH)
        self._bench: list[tuple[str, str]] | None = None
        self._license: dict | None = None
        self._pilot: dict | None = None

    @property
    def scenarios_dir(self) -> str:
        return os.path.join(self.root, "scenarios")

    @property
    def submissions_dir(self) -> str:
        return os.path.join(self.root, "submissions")

    @property
    def reviews_dir(self) -> str:
        return os.path.join(self.root, "reviews")

    @property
    def accepted_dir(self) -> str:
        return os.path.join(self.root, "registry", "accepted")

    @property
    def rejected_dir(self) -> str:
        return os.path.join(self.root, "registry", "rejected")

    @property
    def audit_dir(self) -> str:
        return os.path.join(self.root, "audit")

    @property
    def audit_path(self) -> str:
        return os.path.join(self.audit_dir, "audit.jsonl")

    @property
    def export_dir(self) -> str:
        return os.path.join(self.root, "export")

    @property
    def license_path(self) -> str:
        return os.path.join(self.root, "license_record.json")

    @property
    def pilot_path(self) -> str:
        return os.path.join(self.root, "pilot_plan.json")

    def _ensure_dirs(self) -> None:
        for path in (self.scenarios_dir, self.submissions_dir, self.reviews_dir,
                     self.accepted_dir, self.rejected_dir, self.audit_dir,
                     self.export_dir):
            os.makedirs(path, exist_ok=True)

    def init(self) -> dict:
        self._ensure_dirs()
        created: dict[str, bool] = {}
        readme = os.path.join(self.root, "README.md")
        if not os.path.exists(readme):
            created["README.md"] = _write_text_new(readme, _INIT_README)
        created["license_record.json"] = _write_json_default(
            self.license_path, _default_license_record())
        created["pilot_plan.json"] = _write_json_default(
            self.pilot_path, _default_pilot_plan())
        if not os.path.exists(self.audit_path):
            created["audit/audit.jsonl"] = _write_text_new(self.audit_path, "")
        if any(created.values()):
            self.audit_append("init", actor="system",
                              details={"created": sorted(k for k, v in created.items() if v)})
        return created

    def bench_texts(self) -> list[tuple[str, str]]:
        if self._bench is None:
            self._bench = V7.load_bench_texts_v7(self.bench_dir)
        return self._bench

    def license_record(self) -> dict:
        if self._license is None:
            if not os.path.exists(self.license_path):
                raise ControlledError([f"license_record_missing:{self.license_path}"])
            self._license = _read_json(self.license_path)
        return self._license

    def license_record_sha(self) -> str:
        return _sha256(_canonical(self.license_record()))

    def pilot_plan(self) -> dict:
        if self._pilot is None:
            if not os.path.exists(self.pilot_path):
                raise ControlledError([f"pilot_plan_missing:{self.pilot_path}"])
            self._pilot = _read_json(self.pilot_path)
            problems = validate_pilot_plan(self._pilot)
            if problems:
                raise ControlledError(problems)
        return self._pilot

    # audit -----------------------------------------------------------------

    def audit_entries(self) -> list[dict]:
        if not os.path.exists(self.audit_path):
            return []
        entries: list[dict] = []
        with open(self.audit_path, encoding="utf-8", errors="replace") as fh:
            for line_no, line in enumerate(fh, 1):
                if not line.strip():
                    continue
                try:
                    entries.append(json.loads(line))
                except Exception as exc:
                    raise ControlledError([f"audit_malformed:{line_no}:{exc}"]) from exc
        return entries

    def audit_append(self, event: str, *, actor: str,
                     demo_id: str | None = None,
                     demo_sha256: str | None = None,
                     demo_revision: int | None = None,
                     details: dict | None = None,
                     at: str | None = None) -> dict:
        os.makedirs(self.audit_dir, exist_ok=True)
        entries = self.audit_entries()
        entry = {
            "seq": len(entries) + 1,
            "event": event,
            "at": _now(at),
            "actor": actor,
            "demo_id": demo_id,
            "demo_sha256": demo_sha256,
            "demo_revision": demo_revision,
            "details": details or {},
            "prev_sha256": entries[-1]["entry_sha256"] if entries else "",
        }
        entry["entry_sha256"] = _sha256(_canonical(
            {k: v for k, v in entry.items() if k != "entry_sha256"}))
        with open(self.audit_path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(_canonical(entry) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return entry

    def audit_verify(self) -> dict:
        errors: list[str] = []
        try:
            entries = self.audit_entries()
        except ControlledError as exc:
            return {"ok": False, "errors": exc.errors, "entries": 0}
        prev = ""
        for index, entry in enumerate(entries, 1):
            if entry.get("seq") != index:
                errors.append(f"audit_seq:{index}")
            if entry.get("prev_sha256") != prev:
                errors.append(f"audit_prev:{index}")
            expected = _sha256(_canonical(
                {k: v for k, v in entry.items() if k != "entry_sha256"}))
            if entry.get("entry_sha256") != expected:
                errors.append(f"audit_hash:{index}")
            prev = entry.get("entry_sha256", "")
        return {"ok": not errors, "errors": errors, "entries": len(entries)}

    # scenarios -------------------------------------------------------------

    def scenario_add(self, spec: dict, *, actor: str = "author",
                     at: str | None = None) -> dict:
        self._ensure_dirs()
        problems = validate_scenario_spec(spec, bench_texts=self.bench_texts())
        if problems:
            raise ControlledError(problems)
        sha = scenario_content_sha(spec)
        path = os.path.join(self.scenarios_dir, f"{spec['spec_id']}.json")
        created = _write_json_new(path, spec)
        if created:
            self.audit_append("scenario_add", actor=actor,
                              details={"spec_id": spec["spec_id"], "sha256": sha}, at=at)
        return {"spec": spec, "sha256": sha, "created": created}

    def scenario_get(self, spec_id: str) -> dict:
        path = os.path.join(self.scenarios_dir, f"{spec_id}.json")
        if not os.path.exists(path):
            raise ControlledError([f"scenario_missing:{spec_id}"])
        spec = _read_json(path)
        return {"spec": spec, "sha256": scenario_content_sha(spec)}

    def scenarios(self) -> list[dict]:
        rows = []
        for path in sorted(glob.glob(os.path.join(self.scenarios_dir, "*.json"))):
            spec = _read_json(path)
            rows.append({"spec": spec, "sha256": scenario_content_sha(spec)})
        return rows

    # submissions -----------------------------------------------------------

    def _submission_path(self, demo_id: str, sha: str) -> str:
        return os.path.join(self.submissions_dir, demo_id, f"{sha}.json")

    def submissions(self, demo_id: str | None = None) -> list[dict]:
        rows = []
        for path in sorted(glob.glob(os.path.join(self.submissions_dir, "*", "*.json"))):
            data = _read_json(path)
            if demo_id and data.get("demo_id") != demo_id:
                continue
            rows.append(data)
        rows.sort(key=lambda e: (e.get("demo_id", ""), e.get("demo_revision", 0)))
        return rows

    def submission(self, demo_id: str, sha: str) -> dict | None:
        path = self._submission_path(demo_id, sha)
        return _read_json(path) if os.path.exists(path) else None

    def latest_submission(self, demo_id: str) -> dict | None:
        rows = self.submissions(demo_id)
        if not rows:
            return None
        return max(rows, key=lambda e: (int(e.get("demo_revision") or 0),
                                        str(e.get("submitted_at") or "")))

    def submit(self, demo: dict, *, actor: str = "author",
               at: str | None = None) -> dict:
        self._ensure_dirs()
        demo = _deep_copy(demo)
        scenario_item = self.scenario_get(str(demo.get("scenario_spec_id") or ""))
        problems = validate_demo_payload(
            demo, scenario=scenario_item["spec"],
            license_record=self.license_record(), bench_texts=self.bench_texts())
        if problems:
            raise ControlledError(problems)
        sha = demo_content_sha(demo)
        revision = demo.get("demo_revision")
        if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
            raise ControlledError(["bad_demo_revision"])
        supersedes = demo.get("supersedes")
        existing = self.submissions(demo.get("demo_id"))
        max_revision = max((int(e.get("demo_revision") or 0) for e in existing), default=0)
        if revision <= max_revision:
            raise ControlledError([f"revision_not_monotonic:{revision}<={max_revision}"])
        latest = max(existing, key=lambda e: int(e.get("demo_revision") or 0)) if existing else None
        if latest and supersedes != latest.get("content_sha256"):
            raise ControlledError([
                f"supersedes_mismatch:expected={latest.get('content_sha256')}"])
        if not latest and supersedes:
            raise ControlledError(["supersedes_without_prior_submission"])
        if any(e.get("content_sha256") == sha for e in existing):
            raise ControlledError([f"duplicate_content:{sha}"])
        for other in self.submissions():
            if other.get("content_sha256") == sha and other.get("demo_id") != demo.get("demo_id"):
                raise ControlledError([f"duplicate_content_other_demo:{other.get('demo_id')}"])
        envelope = {
            "schema_version": SUBMISSION_SCHEMA_VERSION,
            "demo_id": demo["demo_id"],
            "demo_revision": revision,
            "supersedes": supersedes,
            "content_sha256": sha,
            "submitted_at": _now(at),
            "submitted_by": actor,
            "demo": authored_payload(demo),
        }
        created = _write_json_new(self._submission_path(demo["demo_id"], sha), envelope)
        if created:
            self.audit_append("submit", actor=actor, demo_id=demo["demo_id"],
                              demo_sha256=sha, demo_revision=revision,
                              details={"supersedes": supersedes}, at=at)
        return envelope

    # reviews ---------------------------------------------------------------

    def reviews(self, demo_id: str | None = None) -> list[dict]:
        rows = []
        for path in sorted(glob.glob(os.path.join(self.reviews_dir, "*", "*.json"))):
            data = _read_json(path)
            if demo_id and data.get("demo_id") != demo_id:
                continue
            rows.append(data)
        rows.sort(key=lambda e: (e.get("demo_id", ""), e.get("reviewed_at", ""),
                                 e.get("review_id", "")))
        return rows

    def active_reviews(self, demo_id: str, sha: str) -> list[dict]:
        rows = [r for r in self.reviews(demo_id) if r.get("content_sha256") == sha]
        superseded = {r.get("supersedes_review_id") for r in rows
                      if r.get("supersedes_review_id")}
        active = [r for r in rows if r.get("review_id") not in superseded]
        latest: dict[str, dict] = {}
        for review in active:
            key = _norm_identity(review.get("reviewer_identity"))
            if key not in latest or str(review.get("reviewed_at") or "") >= str(
                    latest[key].get("reviewed_at") or ""):
                latest[key] = review
        return sorted(latest.values(), key=lambda r: str(r.get("review_id") or ""))

    def review_add(self, review: dict, *, at: str | None = None) -> dict:
        self._ensure_dirs()
        review = _deep_copy(review)
        submission = self.submission(str(review.get("demo_id") or ""),
                                     str(review.get("content_sha256") or ""))
        if not submission:
            raise ControlledError(["unknown_submission"])
        problems = validate_review(
            review, submission=submission,
            existing_reviews=self.reviews(review.get("demo_id")))
        if problems:
            raise ControlledError(problems)
        payload = {k: v for k, v in review.items() if k != "review_sha256"}
        review["review_sha256"] = _sha256(_canonical(payload))
        path = os.path.join(self.reviews_dir, review["demo_id"],
                            f"{review['review_id']}.json")
        created = _write_json_new(path, review)
        if created:
            self.audit_append("review", actor=str(review.get("reviewer_id") or ""),
                              demo_id=review["demo_id"],
                              demo_sha256=review["content_sha256"],
                              details={"review_id": review["review_id"],
                                       "decision": review["decision"],
                                       "supersedes": review.get("supersedes_review_id")},
                              at=at)
        return review

    # acceptance and rejection ---------------------------------------------

    def _accepted_path(self, demo_id: str, revision: int) -> str:
        return os.path.join(self.accepted_dir, demo_id, f"r{revision}.json")

    def _rejected_path(self, demo_id: str, sha: str) -> str:
        return os.path.join(self.rejected_dir, demo_id, f"{sha}.json")

    def accepted_revisions(self, demo_id: str | None = None) -> list[dict]:
        rows = []
        for path in sorted(glob.glob(os.path.join(self.accepted_dir, "*", "r*.json"))):
            data = _read_json(path)
            if demo_id and data.get("demo_id") != demo_id:
                continue
            rows.append(data)
        rows.sort(key=lambda e: (e.get("demo_id", ""), e.get("demo_revision", 0)))
        return rows

    def latest_accepted(self, demo_id: str) -> dict | None:
        rows = self.accepted_revisions(demo_id)
        return max(rows, key=lambda e: int(e.get("demo_revision") or 0)) if rows else None

    def accepted_demos(self) -> list[dict]:
        by_demo: dict[str, dict] = {}
        for row in self.accepted_revisions():
            demo_id = row.get("demo_id")
            if demo_id not in by_demo or int(row.get("demo_revision") or 0) > int(
                    by_demo[demo_id].get("demo_revision") or 0):
                by_demo[demo_id] = row
        return [by_demo[key] for key in sorted(by_demo)]

    def rejections(self, demo_id: str | None = None) -> list[dict]:
        rows = []
        for path in sorted(glob.glob(os.path.join(self.rejected_dir, "*", "*.json"))):
            data = _read_json(path)
            if demo_id and data.get("demo_id") != demo_id:
                continue
            rows.append(data)
        return rows

    def rejection(self, demo_id: str, sha: str) -> dict | None:
        path = self._rejected_path(demo_id, sha)
        return _read_json(path) if os.path.exists(path) else None

    def accept(self, demo_id: str, *, actor: str = "system",
               at: str | None = None) -> dict:
        self._ensure_dirs()
        submission = self.latest_submission(demo_id)
        if not submission:
            raise ControlledError([f"no_submission:{demo_id}"])
        sha = submission["content_sha256"]
        previous = self.latest_accepted(demo_id)
        if previous and previous.get("content_sha256") == sha:
            raise ControlledError([f"already_accepted:{demo_id}"])
        reviews = self.active_reviews(demo_id, sha)
        approvals = [r for r in reviews if r.get("decision") == "approve"]
        identities = {_norm_identity(r.get("reviewer_identity")) for r in approvals}
        ids = {_norm_identity(r.get("reviewer_id")) for r in approvals}
        if len(identities) < 2:
            raise ControlledError([
                f"needs_two_distinct_reviewer_identities:{sorted(identities)}"])
        if len(ids) < 2:
            raise ControlledError([f"needs_two_distinct_reviewer_ids:{sorted(ids)}"])
        demo = submission.get("demo") or {}
        author_values = {_norm_identity(demo.get("authored_by")),
                         _norm_identity(demo.get("author_identity"))}
        for review in approvals:
            if {_norm_identity(review.get("reviewer_id")),
                    _norm_identity(review.get("reviewer_identity"))} & author_values:
                raise ControlledError(["author_cannot_review_own_demo"])

        accepted_demo = dict(demo)
        accepted_demo["reviewers"] = sorted({str(r["reviewer_id"]) for r in approvals})
        accepted_demo["reviewed_at"] = max(str(r["reviewed_at"]) for r in approvals)
        if isinstance(accepted_demo.get("recovery_label"), dict):
            label = dict(accepted_demo["recovery_label"])
            label["reviewers"] = accepted_demo["reviewers"]
            label["reviewed_at"] = accepted_demo["reviewed_at"]
            accepted_demo["recovery_label"] = label
        accepted_demo["demo_revision"] = submission["demo_revision"]
        accepted_demo["supersedes"] = submission.get("supersedes")
        accepted_demo["content_sha256"] = sha
        record, problems = V7.validate_controlled_demo_v7(
            accepted_demo, 0, self.bench_texts())
        if problems:
            raise ControlledError([f"v7_gate:{p}" for p in problems])
        scenario_item = self.scenario_get(str(demo.get("scenario_spec_id") or ""))
        problems = validate_demo_payload(
            accepted_demo, scenario=scenario_item["spec"],
            license_record=self.license_record(), bench_texts=self.bench_texts(),
            allow_review_fields=True)
        if problems:
            raise ControlledError(problems)
        envelope = {
            "schema_version": ACCEPTED_SCHEMA_VERSION,
            "demo_id": demo_id,
            "demo_revision": submission["demo_revision"],
            "content_sha256": sha,
            "accepted_at": _now(at),
            "accepted_by": actor,
            "reviewers": accepted_demo["reviewers"],
            "review_ids": sorted(str(r["review_id"]) for r in approvals),
            "review_identities": sorted({str(r["reviewer_identity"]) for r in approvals}),
            "demo": accepted_demo,
        }
        created = _write_json_new(
            self._accepted_path(demo_id, int(submission["demo_revision"])), envelope)
        if created:
            self.audit_append("accept", actor=actor, demo_id=demo_id, demo_sha256=sha,
                              demo_revision=submission["demo_revision"],
                              details={"review_ids": envelope["review_ids"]}, at=at)
        return envelope

    def reject(self, demo_id: str, reason: str, *, actor: str = "system",
               at: str | None = None) -> dict:
        self._ensure_dirs()
        submission = self.latest_submission(demo_id)
        if not submission:
            raise ControlledError([f"no_submission:{demo_id}"])
        if not str(reason or "").strip():
            raise ControlledError(["rejection_reason_required"])
        reviews = self.active_reviews(demo_id, submission["content_sha256"])
        envelope = {
            "schema_version": REJECTION_SCHEMA_VERSION,
            "demo_id": demo_id,
            "demo_revision": submission["demo_revision"],
            "content_sha256": submission["content_sha256"],
            "rejected_at": _now(at),
            "rejected_by": actor,
            "reason": str(reason).strip(),
            "review_ids": sorted(str(r["review_id"]) for r in reviews),
        }
        created = _write_json_new(
            self._rejected_path(demo_id, submission["content_sha256"]), envelope)
        if created:
            self.audit_append("reject", actor=actor, demo_id=demo_id,
                              demo_sha256=submission["content_sha256"],
                              demo_revision=submission["demo_revision"],
                              details={"reason": str(reason).strip()}, at=at)
        return envelope

    # reporting -------------------------------------------------------------

    def family_report(self) -> list[dict]:
        families: dict[str, dict] = {}
        for submission in self.submissions():
            demo = submission.get("demo") or {}
            family = str(demo.get("scenario_family") or "")
            if not family:
                continue
            entry = families.setdefault(family, {
                "family": family,
                "split": family_split(family),
                "submissions": 0,
                "accepted": 0,
                "demo_ids": set(),
            })
            entry["submissions"] += 1
            entry["demo_ids"].add(str(submission.get("demo_id") or ""))
        for accepted in self.accepted_demos():
            family = str((accepted.get("demo") or {}).get("scenario_family") or "")
            if family in families:
                families[family]["accepted"] += 1
        rows = []
        for entry in families.values():
            rows.append({**entry, "demo_ids": sorted(entry["demo_ids"])})
        return sorted(rows, key=lambda e: e["family"])

    def _demo_state(self, demo_id: str) -> dict:
        submission = self.latest_submission(demo_id)
        if not submission:
            return {"demo_id": demo_id, "state": "missing"}
        sha = submission["content_sha256"]
        accepted = self.latest_accepted(demo_id)
        reviews = self.active_reviews(demo_id, sha)
        approvals = [r for r in reviews if r.get("decision") == "approve"]
        identities = {_norm_identity(r.get("reviewer_identity")) for r in approvals}
        ids = {_norm_identity(r.get("reviewer_id")) for r in approvals}
        rejection = self.rejection(demo_id, sha)
        if accepted and accepted.get("content_sha256") == sha:
            state = "accepted"
        elif len(identities) >= 2 and len(ids) >= 2:
            state = "ready_to_accept"
        elif rejection or any(r.get("decision") == "reject" for r in reviews):
            state = "rejected"
        elif any(r.get("decision") == "request_changes" for r in reviews):
            state = "changes_requested"
        elif approvals:
            state = "pending_reviews"
        else:
            state = "submitted"
        return {
            "demo_id": demo_id,
            "state": state,
            "demo_revision": submission.get("demo_revision"),
            "content_sha256": sha,
            "scenario_family": (submission.get("demo") or {}).get("scenario_family"),
            "behaviors": sorted((submission.get("demo") or {}).get("behaviors") or []),
            "approvals": len(identities),
            "reviews": len(reviews),
            "accepted_revision": accepted.get("demo_revision") if accepted else None,
            "accepted_content_sha256": accepted.get("content_sha256") if accepted else None,
        }

    def status(self) -> dict:
        demo_ids = sorted({str(s.get("demo_id") or "") for s in self.submissions()})
        demos = [self._demo_state(demo_id) for demo_id in demo_ids]
        counts = Counter(row["state"] for row in demos)
        return {
            "demos": demos,
            "counts": dict(sorted(counts.items())),
            "accepted_unique": len({row["demo_id"] for row in demos
                                    if row.get("accepted_revision")}),
        }

    def coverage(self, pilot_plan: dict | None = None,
                 at: str | None = None) -> dict:
        plan = pilot_plan or self.pilot_plan()
        accepted = self.accepted_demos()
        counts = Counter(behavior for row in accepted
                         for behavior in set((row.get("demo") or {}).get("behaviors") or []))
        behaviors: dict[str, dict] = {}
        for behavior in sorted(V7.CONTROLLED_BEHAVIORS):
            floor = V7.DEFAULT_FLOORS.get(behavior)
            minimum = int((plan.get("behavior_minimums") or {}).get(behavior, 0))
            behaviors[behavior] = {
                "accepted": counts[behavior],
                "pilot_minimum": minimum,
                "pilot_missing": max(0, minimum - counts[behavior]),
                "v7_floor": floor,
                "v7_missing": (max(0, floor - counts[behavior])
                               if floor is not None else None),
                "v7_controlled_required": behavior in V7.CONTROLLED_REQUIRED_FLOORS,
            }
        missing_pilot = [b for b, row in behaviors.items() if row["pilot_missing"] > 0]
        missing_v7 = [b for b, row in behaviors.items()
                      if row["v7_missing"] is not None and row["v7_missing"] > 0]
        target = int(plan.get("target_examples") or PILOT_TARGET)
        states = self.status()
        return {
            "schema_version": COVERAGE_SCHEMA_VERSION,
            "generated_at": _now(at),
            "root": self.root,
            "pilot": plan,
            "accepted_demos": len(accepted),
            "pilot_target": target,
            "pilot_remaining": max(0, target - len(accepted)),
            "pilot_complete": len(accepted) >= target and not missing_pilot,
            "states": states["counts"],
            "accepted_unique": states["accepted_unique"],
            "behaviors": behaviors,
            "missing_pilot_behaviors": missing_pilot,
            "missing_v7_floors": missing_v7,
            "v7_controlled_floors_satisfied": not any(
                behaviors[b]["v7_missing"] for b in V7.CONTROLLED_REQUIRED_FLOORS
                if behaviors[b]["v7_missing"] is not None),
            "v7_full_gate": "not_evaluated_here",
            "families": self.family_report(),
            "reviewers": sorted({str(r.get("reviewer_id") or "")
                                 for r in self.reviews() if r.get("reviewer_id")}),
            "notes": [
                "The pilot is a workflow trial, not a V7 acceptance gate.",
                "Only the full V7 builder can evaluate the complete floors.",
            ],
        }

    def export(self, out_dir: str | None = None, at: str | None = None) -> dict:
        accepted = self.accepted_demos()
        rows = []
        for row in accepted:
            demo = dict(row.get("demo") or {})
            demo["demo_revision"] = row.get("demo_revision")
            demo["content_sha256"] = row.get("content_sha256")
            rows.append(demo)
        rows.sort(key=lambda d: str(d.get("demo_id") or ""))
        # Quality gate at the export boundary: the produced rows are checked
        # before anything is written, so a gate failure leaves every export
        # artifact untouched. The gate reads no held-out bench data (see
        # smf_v7_gate); passing rows are exported byte-identically as before.
        import smf_v7_gate as gate_mod  # local: gate imports this module lazily

        try:
            scenario_map = {str(item["spec"].get("spec_id") or ""): item["spec"]
                            for item in self.scenarios()
                            if isinstance(item.get("spec"), dict)}
        except Exception:
            scenario_map = None
        report = gate_mod.check_demo_records(rows, scenarios=scenario_map)
        if not report["ok"]:
            raise ControlledError([
                f"v7_quality_gate:{f['record_id']}:{f['rule']}:{f['detail']}"
                for f in report["findings"]])
        target = os.path.abspath(out_dir or self.export_dir)
        os.makedirs(target, exist_ok=True)
        jsonl_path = os.path.join(target, "accepted_demos.jsonl")
        _write_text_atomic(jsonl_path, "".join(_canonical(row) + "\n" for row in rows))
        coverage_path = os.path.join(target, "coverage.json")
        coverage = self.coverage(at=at)
        _write_json_atomic(coverage_path, coverage)
        families_path = os.path.join(target, "families.json")
        _write_json_atomic(families_path, {"families": self.family_report()})
        manifest = {
            "schema_version": EXPORT_SCHEMA_VERSION,
            "generated_at": _now(at),
            "accepted_demos": len(rows),
            "demo_ids": [str(row.get("demo_id") or "") for row in rows],
            "files": {
                "accepted_demos.jsonl": _file_info(jsonl_path),
                "coverage.json": _file_info(coverage_path),
                "families.json": _file_info(families_path),
            },
            "license_record_sha256": self.license_record_sha(),
            "reviewers": sorted({str(r) for row in accepted
                                 for r in (row.get("reviewers") or [])}),
            "behaviors": dict(sorted(Counter(
                b for row in rows for b in set(row.get("behaviors") or [])).items())),
            "note": ("Only accepted demonstrations are exported. Pending, rejected "
                     "and superseded content is excluded."),
        }
        manifest_path = os.path.join(target, "manifest.json")
        _write_json_atomic(manifest_path, manifest)
        self.audit_append("export", actor="system", at=at,
                          details={"out_dir": target, "accepted_demos": len(rows),
                                   "manifest_sha256": _file_sha256(manifest_path)})
        return manifest

    # verification ----------------------------------------------------------

    def verify(self, *, strict: bool = False) -> dict:
        errors: list[str] = []
        warnings: list[str] = []
        audit = self.audit_verify()
        errors.extend(audit["errors"])

        license_record = None
        try:
            license_record = self.license_record()
        except ControlledError as exc:
            errors.extend(exc.errors)
        plan = None
        try:
            plan = self.pilot_plan()
        except ControlledError as exc:
            errors.extend(exc.errors)

        scenario_map: dict[str, dict] = {}
        family_primary: dict[str, str] = {}
        for item in self.scenarios():
            spec = item["spec"]
            spec_id = str(spec.get("spec_id") or "")
            if spec_id in scenario_map:
                errors.append(f"duplicate_scenario_id:{spec_id}")
            scenario_map[spec_id] = item
            problems = validate_scenario_spec(spec, bench_texts=self.bench_texts())
            errors.extend(f"scenario:{spec_id}:{p}" for p in problems)
            family = str(spec.get("scenario_family") or "")
            primary = str(spec.get("primary_behavior") or "")
            if family in family_primary and family_primary[family] != primary:
                warnings.append(f"family_primary_behavior_differs:{family}")
            family_primary.setdefault(family, primary)

        submissions = self.submissions()
        seen_content: dict[str, str] = {}
        by_demo: dict[str, list[dict]] = defaultdict(list)
        for submission in submissions:
            demo_id = str(submission.get("demo_id") or "")
            demo = submission.get("demo") or {}
            by_demo[demo_id].append(submission)
            sha = str(submission.get("content_sha256") or "")
            if sha != demo_content_sha(demo):
                errors.append(f"submission_hash_mismatch:{demo_id}")
            scenario = scenario_map.get(str(demo.get("scenario_spec_id") or ""), {}).get("spec")
            if scenario is None:
                errors.append(f"submission_without_scenario:{demo_id}")
            problems = validate_demo_payload(
                demo, scenario=scenario, license_record=license_record,
                bench_texts=self.bench_texts())
            errors.extend(f"submission:{demo_id}:{p}" for p in problems)
            if sha in seen_content and seen_content[sha] != demo_id:
                errors.append(f"duplicate_content_across_demos:{sha}")
            seen_content[sha] = demo_id
        for demo_id, rows in by_demo.items():
            rows.sort(key=lambda e: int(e.get("demo_revision") or 0))
            for index, row in enumerate(rows):
                if index == 0:
                    if row.get("supersedes"):
                        errors.append(f"first_submission_has_supersedes:{demo_id}")
                elif row.get("supersedes") != rows[index - 1].get("content_sha256"):
                    errors.append(f"supersedes_chain_broken:{demo_id}:{row.get('demo_revision')}")

        for issue in find_duplicates([s.get("demo") or {} for s in submissions]):
            label = f"{issue['demo_id']}~{issue['other']}"
            if issue["kind"] == "exact":
                errors.append(f"exact_duplicate:{label}")
            elif issue["kind"] == "near_cross_family":
                errors.append(f"near_duplicate_cross_family:{label}")
            else:
                warnings.append(f"same_family_variant:{label}")

        all_reviews = self.reviews()
        for review in all_reviews:
            submission = self.submission(str(review.get("demo_id") or ""),
                                         str(review.get("content_sha256") or ""))
            if not submission:
                errors.append(f"review_without_submission:{review.get('review_id')}")
                continue
            problems = validate_review(
                review, submission=submission,
                existing_reviews=self.reviews(review.get("demo_id")))
            errors.extend(f"review:{review.get('review_id')}:{p}" for p in problems)
            expected = _sha256(_canonical(
                {k: v for k, v in review.items() if k != "review_sha256"}))
            if review.get("review_sha256") != expected:
                errors.append(f"review_hash_mismatch:{review.get('review_id')}")

        for accepted in self.accepted_revisions():
            demo_id = str(accepted.get("demo_id") or "")
            submission = self.submission(demo_id, str(accepted.get("content_sha256") or ""))
            if not submission:
                errors.append(f"accepted_without_submission:{demo_id}")
                continue
            demo = accepted.get("demo") or {}
            _, problems = V7.validate_controlled_demo_v7(demo, 0, self.bench_texts())
            errors.extend(f"accepted_v7_gate:{demo_id}:{p}" for p in problems)
            reviews = self.active_reviews(demo_id, str(accepted.get("content_sha256") or ""))
            approvals = [r for r in reviews if r.get("decision") == "approve"]
            identities = {_norm_identity(r.get("reviewer_identity")) for r in approvals}
            ids = {_norm_identity(r.get("reviewer_id")) for r in approvals}
            if len(identities) < 2 or len(ids) < 2:
                errors.append(f"accepted_without_two_independent_approvals:{demo_id}")
            expected_reviewers = sorted({str(r.get("reviewer_id")) for r in approvals})
            if demo.get("reviewers") != expected_reviewers:
                errors.append(f"accepted_reviewer_mismatch:{demo_id}")
            if int(accepted.get("demo_revision") or 0) != int(
                    submission.get("demo_revision") or 0):
                errors.append(f"accepted_revision_mismatch:{demo_id}")

        for rejection in self.rejections():
            if not self.submission(str(rejection.get("demo_id") or ""),
                                   str(rejection.get("content_sha256") or "")):
                errors.append(f"rejection_without_submission:{rejection.get('demo_id')}")

        manifest_path = os.path.join(self.export_dir, "manifest.json")
        if os.path.exists(manifest_path):
            manifest = _read_json(manifest_path)
            accepted = self.accepted_demos()
            if int(manifest.get("accepted_demos") or 0) != len(accepted):
                errors.append("export_count_mismatch")
            for name, info in (manifest.get("files") or {}).items():
                path = os.path.join(self.export_dir, name)
                if not os.path.exists(path):
                    errors.append(f"export_file_missing:{name}")
                    continue
                if _file_sha256(path) != info.get("sha256"):
                    errors.append(f"export_hash_mismatch:{name}")
                if os.path.getsize(path) != info.get("bytes"):
                    errors.append(f"export_size_mismatch:{name}")
            rows_path = os.path.join(self.export_dir, "accepted_demos.jsonl")
            if os.path.exists(rows_path):
                rows = _read_jsonl(rows_path)
                expected_ids = [str(a.get("demo_id") or "") for a in accepted]
                if [str(r.get("demo_id") or "") for r in rows] != expected_ids:
                    errors.append("export_demo_ids_mismatch")
        elif strict:
            errors.append("export_missing")
        else:
            warnings.append("export_missing")

        if plan is not None:
            coverage = self.coverage(pilot_plan=plan)
            if coverage["accepted_demos"] != len(self.accepted_demos()):
                errors.append("coverage_count_mismatch")
            if coverage["v7_full_gate"] != "not_evaluated_here":
                errors.append("coverage_must_not_claim_v7_gate")
        return {
            "ok": not errors,
            "errors": sorted(set(errors)),
            "warnings": sorted(set(warnings)),
            "counts": {
                "scenarios": len(scenario_map),
                "submissions": len(submissions),
                "reviews": len(all_reviews),
                "accepted_revisions": len(self.accepted_revisions()),
                "accepted_demos": len(self.accepted_demos()),
                "rejections": len(self.rejections()),
                "audit_entries": audit.get("entries", 0),
            },
        }
