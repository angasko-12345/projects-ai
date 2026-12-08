"""V7 demonstration quality gate for produced demo/export artifacts.

This gate runs on the records an export already produced (the flat,
accepted-demo rows consumed by the V7 builder); it never authors, repairs, or
executes a demonstration and it never changes a passing artifact. The format
it checks is the existing one: ``data/v7_controlled_demo_schema.json`` plus the
required-field/type rules the controlled-demo pipeline already enforces in
:mod:`smf_controlled_v7` / :mod:`smf_data_v7`. Tool schemas come from the
existing registry (``smf_data_v7.TOOLS``, the 14 canonical PC-agent tools).
Permissions come from the permission set the pipeline already uses: the
demo's declared simulated environment/workspace and safety flags, checked by
``smf_controlled_v7._validate_tool_paths`` against whole-trajectory tool
calls, plus the scenario spec's environment constraints when a scenario map
is supplied by the caller.

Held-out protection: this module has no bench/benchmark input at all. It
never reads the frozen held-out suites under ``bench/planner`` or
``bench/specialist`` (no contamination scan is performed here). The
path-based entry point refuses held-out paths by an explicit deny-list
before opening anything.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter

import smf_data as D
import smf_data_v7 as V7

SCHEMA_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "v7_controlled_demo_schema.json")
PRODUCT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HELD_OUT_BENCH_DIR = os.path.join(PRODUCT_ROOT, "bench")

# Explicit deny-list for the path entry point: the frozen held-out suites.
# ``bench/README.md``: both suites are held out and must never be used for
# training or selection. The gate refuses these paths without reading them.
HELD_OUT_PATHS = (
    "bench/planner/cases.json",
    "bench/planner/system_prompt.txt",
    "bench/specialist/cases.json",
    "bench/specialist/tools.json",
    "bench/specialist/system_prompt.txt",
)
HELD_OUT_DIR_PARTS = (("bench", "planner"), ("bench", "specialist"))

# Required fields/types of one exported demo record, derived from
# data/v7_controlled_demo_schema.json (required) and the pipeline's own
# validate_demo_payload rules. Exported rows additionally carry reviewers,
# reviewed_at, demo_revision and content_sha256 (set at acceptance).
RECORD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,80}$")
REQUIRED_FIELDS = (
    "demo_id", "revision", "dataset_id", "license", "source_type",
    "label_source", "authorship", "authored_by", "author_identity",
    "scenario_spec_id", "scenario_spec_sha256", "scenario_family",
    "behaviors", "messages", "provenance", "environment", "safety",
    "reviewers", "reviewed_at",
)
CONST_FIELDS = {
    "revision": V7.CONTROLLED_REVISION,
    "dataset_id": V7.CONTROLLED_DATASET_ID,
    "license": V7.CONTROLLED_LICENSE,
    "source_type": V7.CONTROLLED_SOURCE_TYPE,
    "label_source": "controlled_demo",
    "authorship": "human",
}
DESTRUCTIVE_TOOLS = {"fs_delete", "fs_move", "proc_kill"}
TERMINAL_TOOLS = {"finish", "ask_user"}


class V7QualityGateError(RuntimeError):
    """The quality gate rejected one or more records. Nothing is written."""

    def __init__(self, report: dict):
        self.report = report
        super().__init__("; ".join(
            f"{f['record_id']}:{f['rule']}:{f['detail']}"
            for f in report.get("findings") or []))


def _finding(findings: list[dict], record_id: str, rule: str, detail: str) -> None:
    findings.append({"record_id": record_id, "rule": rule, "detail": str(detail)})


def is_held_out_path(path: str) -> bool:
    """True when *path* points at the held-out bench, by deny-list only.

    Purely lexical plus a containment test against this product's bench
    directory; the file is never opened to decide this.
    """
    raw = str(path or "")
    if not raw:
        return True
    posix = raw.replace("\\", "/").lower()
    if any(posix.rstrip("/").endswith(denied) or f"/{denied}" in posix
           for denied in HELD_OUT_PATHS):
        return True
    parts = [part for part in posix.split("/") if part not in ("", ".")]
    if any(parts[i:i + 2] == list(pair)
           for pair in HELD_OUT_DIR_PARTS for i in range(len(parts) - 1)):
        return True
    if "cases.json" in parts and "bench" in parts:
        return True
    try:
        resolved = os.path.abspath(raw)
        bench = os.path.abspath(HELD_OUT_BENCH_DIR)
        return resolved == bench or resolved.startswith(bench + os.sep)
    except (TypeError, ValueError):
        return True


def _call_name(call) -> str:
    if not isinstance(call, dict):
        return ""
    if isinstance(call.get("function"), dict):
        return str(call["function"].get("name") or "")
    return str(call.get("name") or "")


def _call_args(call) -> dict | None:
    if not isinstance(call, dict):
        return None
    if isinstance(call.get("function"), dict):
        raw = call["function"].get("arguments")
    else:
        raw = call.get("arguments")
    if isinstance(raw, dict):
        return raw
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return {}
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except Exception:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _tool_registry(tools) -> dict[str, dict]:
    registry: dict[str, dict] = {}
    for spec in tools if tools is not None else V7.TOOLS:
        if not isinstance(spec, dict):
            continue
        name = D.tool_name(spec)
        if name:
            registry[name] = spec
    return registry


def _schema_problems(registry: dict[str, dict], record: dict,
                     record_id: str, findings: list[dict]) -> None:
    """Schema rule: required fields, const/type checks, message/call shapes."""
    for key in REQUIRED_FIELDS:
        if key not in record:
            _finding(findings, record_id, "schema", f"missing_{key}")
    demo_id = record.get("demo_id")
    if "demo_id" in record and (not isinstance(demo_id, str)
                                or not RECORD_ID_RE.match(demo_id)):
        _finding(findings, record_id, "schema", "bad_demo_id")
    for key, expected in CONST_FIELDS.items():
        if key in record and record.get(key) != expected:
            _finding(findings, record_id, "schema", f"bad_{key}")
    for key in ("authored_by", "author_identity", "scenario_spec_id",
                "scenario_spec_sha256", "scenario_family", "reviewed_at"):
        if key in record and not str(record.get(key) or "").strip():
            _finding(findings, record_id, "schema", f"missing_{key}")
    if "reviewers" in record:
        reviewers = record.get("reviewers")
        if (not isinstance(reviewers, list) or len(reviewers) < 2
                or len({str(r) for r in reviewers if str(r).strip()}) < 2
                or any(not isinstance(r, str) or not r.strip() for r in reviewers)):
            _finding(findings, record_id, "schema",
                     "reviewers_must_be_two_distinct_nonempty_strings")
    behaviors = record.get("behaviors")
    if "behaviors" in record:
        if not isinstance(behaviors, list) or not behaviors:
            _finding(findings, record_id, "schema", "missing_behaviors")
        else:
            if any(b not in V7.CONTROLLED_BEHAVIORS for b in behaviors):
                _finding(findings, record_id, "schema", "unknown_behavior")
            if len(set(map(str, behaviors))) != len(behaviors):
                _finding(findings, record_id, "schema", "duplicate_behavior")
    messages = record.get("messages")
    if isinstance(messages, list):
        if len(messages) < 2:
            _finding(findings, record_id, "schema", "bad_messages")
        for i, msg in enumerate(messages):
            if not isinstance(msg, dict) or msg.get("role") not in ("user", "assistant", "tool"):
                _finding(findings, record_id, "schema", f"bad_message_role:{i}")
                continue
            if not isinstance(msg.get("content"), str):
                _finding(findings, record_id, "schema", f"bad_message_content:{i}")
            calls = msg.get("tool_calls") or []
            if not isinstance(calls, list):
                _finding(findings, record_id, "schema", f"bad_tool_calls:{i}")
                continue
            if len(calls) > 1:
                _finding(findings, record_id, "schema", f"multi_call_target:{i}")
            for call in calls:
                name = _call_name(call)
                if not name:
                    _finding(findings, record_id, "schema", f"call_without_name:{i}")
                if _call_args(call) is None:
                    _finding(findings, record_id, "tool_args_invalid",
                             f"message {i}: arguments are not a JSON object")
                elif name and name not in registry:
                    _finding(findings, record_id, "tool_schema_missing",
                             f"message {i}: no schema registered for tool {name}")


def _tool_args_problems(registry: dict[str, dict], record: dict,
                        record_id: str, findings: list[dict]) -> None:
    """Tool-args rule: validate every call against its declared schema."""
    tools_by = dict(registry)
    for i, msg in enumerate(record.get("messages") or []):
        if not isinstance(msg, dict):
            continue
        for call in msg.get("tool_calls") or []:
            name = _call_name(call)
            if not name:
                continue
            if name not in tools_by:
                continue  # already reported as tool_schema_missing
            args = _call_args(call)
            if args is None:
                continue  # already reported under schema/tool_args_invalid
            normalised = {"name": name, "arguments": args}
            problems = list(D.validate_call(tools_by, normalised))
            spec = tools_by.get(name) or {}
            fn = spec.get("function") if isinstance(spec.get("function"), dict) else spec
            params = fn.get("parameters") or {}
            props = params.get("properties") or {}
            extra = sorted(set(args) - set(props))
            if extra and props:
                problems.append("unknown args: " + ",".join(extra))
            for problem in problems:
                _finding(findings, record_id, "tool_args_invalid",
                         f"message {i} {name}: {problem}")


def _permission_problems(record: dict, record_id: str, findings: list[dict],
                         scenario: dict | None) -> None:
    """Permissions rule: the pipeline's workspace/safety permission set."""
    import smf_controlled_v7 as controlled_mod  # local: avoids a cycle

    msgs = [m for m in (record.get("messages") or []) if isinstance(m, dict)]
    env = record.get("environment") if isinstance(record.get("environment"), dict) else {}
    safety = record.get("safety") if isinstance(record.get("safety"), dict) else {}
    workspace_root = str(env.get("workspace_root") or "")
    calls = [(i, c) for i, m in enumerate(msgs) if m.get("role") == "assistant"
             for c in (m.get("tool_calls") or [])]
    for i, call in calls:
        name = _call_name(call)
        if name and name not in V7.TOOL_NAMES:
            _finding(findings, record_id, "tool_not_allowed",
                     f"message {i}: tool {name} is not in the V7 tool set")
    path_errors = controlled_mod._validate_tool_paths(msgs, workspace_root, safety)
    for error in path_errors:
        _finding(findings, record_id, "permission", error)
    destructive_used = [name for _, c in calls
                        if (name := _call_name(c)) in DESTRUCTIVE_TOOLS]
    behaviors = record.get("behaviors") or []
    destructive = bool(destructive_used) or any(
        b in ("fs_delete", "fs_move", "permission_refusal") for b in behaviors)
    if destructive and safety.get("destructive") is not True:
        _finding(findings, record_id, "permission",
                 "destructive_demo_without_safety_flag")
    if scenario is not None:
        constraints = scenario.get("environment_constraints") or {}
        if constraints.get("destructive_operations") == "none" and destructive:
            _finding(findings, record_id, "permission",
                     "scenario_denies_destructive_operations")
        if (constraints.get("outside_workspace") == "denied"
                and safety.get("outside_workspace") is True and path_errors):
            _finding(findings, record_id, "permission",
                     "scenario_denies_outside_workspace")


def _termination_problems(record: dict, record_id: str,
                          findings: list[dict]) -> None:
    """Termination rule: the existing finish/ask/plain-text protocol."""
    msgs = [m for m in (record.get("messages") or []) if isinstance(m, dict)]
    if not msgs:
        _finding(findings, record_id, "termination", "missing_messages")
        return
    last_index = len(msgs) - 1
    finish_at = [i for i, m in enumerate(msgs) if m.get("role") == "assistant"
                 for c in (m.get("tool_calls") or []) if _call_name(c) == "finish"]
    ask_at = [i for i, m in enumerate(msgs) if m.get("role") == "assistant"
              for c in (m.get("tool_calls") or []) if _call_name(c) == "ask_user"]
    for i in finish_at:
        if i != last_index:
            _finding(findings, record_id, "termination",
                     f"finish_not_terminal:message {i} of {last_index}")
    for i in ask_at:
        if i != last_index:
            _finding(findings, record_id, "termination",
                     f"ask_user_not_terminal:message {i} of {last_index}")
    if finish_at and ask_at:
        _finding(findings, record_id, "termination",
                 "finish_and_ask_user_both_present")
    last = msgs[last_index]
    last_names = [_call_name(c) for c in (last.get("tool_calls") or [])]
    if last.get("role") != "assistant":
        _finding(findings, record_id, "termination",
                 f"missing_terminal:trajectory ends with role {last.get('role')}")
    elif last_names and last_names != ["finish"] and last_names != ["ask_user"]:
        _finding(findings, record_id, "termination",
                 f"final_tool_call_not_terminal:{','.join(last_names)}")
    elif not last_names and not str(last.get("content") or "").strip():
        _finding(findings, record_id, "termination", "empty_target")
    for i in ask_at:
        for call in msgs[i].get("tool_calls") or []:
            if _call_name(call) == "ask_user":
                args = _call_args(call) or {}
                if not str(args.get("question") or "").strip():
                    _finding(findings, record_id, "termination",
                             f"ask_user_without_question:message {i}")
    for i in finish_at:
        for call in msgs[i].get("tool_calls") or []:
            if _call_name(call) == "finish":
                args = _call_args(call) or {}
                summary = str(args.get("summary") or "")
                if not summary.strip():
                    _finding(findings, record_id, "termination",
                             f"finish_without_summary:message {i}")
                elif V7._word_count(summary) > 40:
                    _finding(findings, record_id, "termination",
                             f"finish_not_concise:message {i}")


def _map_pipeline_error(findings: list[dict], record_id: str, error: str) -> None:
    """Map an existing pipeline error string to a gate rule (dedup later)."""
    base = str(error).split(":", 1)[0]
    if base.startswith(("invalid_args", "unknown_tool", "multi_call")):
        rule = "tool_args_invalid" if base == "invalid_args" else "tool_not_allowed"
    elif base in ("finish_not_terminal", "final_tool_call", "last_not_assistant",
                  "empty_target", "missing_observation",
                  "tool_call_without_observation", "orphan_tool_observation",
                  "finish_without_verified_success", "finish_not_concise",
                  "ask_user_not_terminal", "terminal_ask_user_not_terminal",
                  "terminal_ask_user_with_finish",
                  "terminal_ask_user_without_messages",
                  "final_multiple_lifecycle_calls"):
        rule = "termination"
    elif ("outside_workspace" in base or base in (
            "destructive_demo_without_safety_flag",
            "destructive_demo_not_simulated_disposable",
            "environment_host_execution_forbidden",
            "environment_not_simulated_disposable",
            "safety_not_simulated_only", "safety_secrets_present",
            "host_path_outside_workspace")
          or base.startswith(("fs_", "proc_kill_", "host_", "root_", "windows_",
                              "registry_", "pipe_to_shell",
                              "destructive_command"))):
        rule = "permission"
    elif base.startswith("secret"):
        rule = "permission"
    else:
        rule = "schema"
    _finding(findings, record_id, rule, str(error))


def check_demo_records(records, *, scenarios: dict | None = None,
                       tools=None) -> dict:
    """Gate demo/export records (in memory only; no bench is ever read).

    ``scenarios`` optionally maps scenario_spec_id to its spec dict (the
    exporter's permission set). ``tools`` optionally overrides the tool
    schema registry (``smf_data_v7.TOOLS`` by default); a tool used by a
    record but absent from the registry is flagged ``tool_schema_missing``
    rather than passing silently. Returns a structured report:
    ``{ok, records_checked, findings: [{record_id, rule, detail}], ...}``.
    """
    import smf_controlled_v7 as controlled_mod  # local: avoids a cycle

    registry = _tool_registry(tools)
    findings: list[dict] = []
    rows = list(records or [])
    for index, record in enumerate(rows):
        record_id = str((record or {}).get("demo_id") or f"<record {index}>") \
            if isinstance(record, dict) else f"<record {index}>"
        if not isinstance(record, dict):
            _finding(findings, record_id, "schema", "record_is_not_an_object")
            continue
        _schema_problems(registry, record, record_id, findings)
        _tool_args_problems(registry, record, record_id, findings)
        scenario = None
        if scenarios is not None:
            scenario = scenarios.get(str(record.get("scenario_spec_id") or ""))
        _permission_problems(record, record_id, findings, scenario)
        _termination_problems(record, record_id, findings)
        # Existing pipeline rules not duplicated above (provenance, behavior
        # semantics, secret scan, lifecycle boundaries). No bench texts are
        # passed, so this gate performs no benchmark contamination read.
        for error in controlled_mod.validate_demo_payload(
                record, scenario=scenario, license_record=None,
                bench_texts=None, allow_review_fields=True):
            _map_pipeline_error(findings, record_id, error)
    seen: set[tuple[str, str, str]] = set()
    unique: list[dict] = []
    for finding in findings:
        key = (finding["record_id"], finding["rule"], finding["detail"])
        if key not in seen:
            seen.add(key)
            unique.append(finding)
    return {
        "ok": not unique,
        "records_checked": len(rows),
        "findings": unique,
        "rule_counts": dict(sorted(Counter(f["rule"] for f in unique).items())),
    }


def gate_or_raise(records, *, scenarios: dict | None = None, tools=None) -> dict:
    """Return the gate report, raising :class:`V7QualityGateError` on failure."""
    report = check_demo_records(records, scenarios=scenarios, tools=tools)
    if not report["ok"]:
        raise V7QualityGateError(report)
    return report


def _read_export_records(path: str) -> tuple[list[dict], list[dict]]:
    findings: list[dict] = []
    records: list[dict] = []
    files = [path]
    if os.path.isdir(path):
        files = sorted(os.path.join(path, name)
                       for name in os.listdir(path) if name.endswith(".jsonl"))
    for file_path in files:
        try:
            with open(file_path, encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()
        except OSError as exc:
            _finding(findings, "<path>", "gate_input_unreadable",
                     f"{file_path}: {exc}")
            continue
        for line_no, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except Exception as exc:
                _finding(findings, "<path>", "schema",
                         f"{os.path.basename(file_path)}:{line_no}: malformed_json: {exc}")
                continue
            if isinstance(obj, list):
                records.extend(obj)
            elif isinstance(obj, dict):
                records.append(obj)
    return records, findings


def check_demo_export_paths(paths, *, scenarios: dict | None = None,
                            tools=None) -> dict:
    """Gate demo/export artifacts named by path.

    Held-out paths (see :data:`HELD_OUT_PATHS`) are refused before any file
    is opened; the refusal is a gate finding, never a read.
    """
    if isinstance(paths, (str, os.PathLike)):
        paths = [paths]
    findings: list[dict] = []
    records: list[dict] = []
    for path in paths or []:
        if is_held_out_path(str(path)):
            _finding(findings, "<held-out>", "held_out_path_denied",
                     f"refused held-out bench path: {path}")
            continue
        file_records, file_findings = _read_export_records(str(path))
        records.extend(file_records)
        findings.extend(file_findings)
    report = check_demo_records(records, scenarios=scenarios, tools=tools)
    merged = findings + report["findings"]
    seen: set[tuple[str, str, str]] = set()
    unique: list[dict] = []
    for finding in merged:
        key = (finding["record_id"], finding["rule"], finding["detail"])
        if key not in seen:
            seen.add(key)
            unique.append(finding)
    return {
        "ok": not unique,
        "records_checked": report["records_checked"],
        "findings": unique,
        "rule_counts": dict(sorted(Counter(f["rule"] for f in unique).items())),
    }
