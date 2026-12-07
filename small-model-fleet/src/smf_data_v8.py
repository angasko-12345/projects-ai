"""Phase 12 adapters for approved agentic sources.

This module adds source adapters, not a second data framework. Open-SWE and
SWE-Hero are converted through the already-tested V6 OpenHands mapper by
projecting each parquet row into the canonical OpenHands JSONL shape. That keeps
one editor-reconstruction implementation and one set of fail-closed rules.

Terminal-Bench is different: its observations are display summaries, and a
quarter are ``$xx`` pointers into a transcript we do not have. The adapter never
emits a pointer as tool output. It keeps only actions whose own observation is
real text, drops a middle action whose observation is missing, and may leave the
final action without a result so the example teaches ``observation -> action``
without pretending the action succeeded. It never maps completion calls.

A11y-CUA is an audit-only converter in this phase. The staged Windows session
contains ``key_press`` events and accessibility trees, but no screenshot and no
tool-call protocol. Keyboard events have no canonical tool, and an accessibility
tree is not a screenshot. The adapter therefore refuses to emit training records
and records every unsupported event type instead.

Nothing here downloads, trains, or writes to a source cache.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from collections import Counter

import smf_data as D
import smf_data_v4 as V4
import smf_data_v5 as V5
import smf_data_v6 as V6
import smf_data_v7 as V7
import smf_license as LIC

OPEN_SWE_DS = V7.OPEN_SWE_DS
SWE_HERO_DS = V7.SWE_HERO_DS
TERMINALBENCH_DS = V7.TERMINALBENCH_DS
A11Y_CUA_DS = V7.A11Y_CUA_DS

ADAPTER_VERSION = "smf_data_v8/1.0.0"

SOURCE_SPECS = {
    "open_swe": {
        "dataset_id": OPEN_SWE_DS,
        "revision": "4fa4c2ae9afc6b397bc50391d43450c79993c138",
        "license": "cc-by-4.0",
        "source_type": "open_swe_openhands_v1",
        "role": "real multi-scaffold trajectories, resolved==1 only",
    },
    "swe_hero": {
        "dataset_id": SWE_HERO_DS,
        "revision": "150bc119e52c647216fce285fd801f16b6fd745b",
        "license": "cc-by-4.0",
        "source_type": "swe_hero_openhands_synthetic_v1",
        "role": "synthetic teacher trajectories, capped at 15% of examples",
    },
    "terminalbench": {
        "dataset_id": TERMINALBENCH_DS,
        "revision": "04e8940f5b6736a7ce8d22224fe2f2af74163ed2",
        "license": "apache-2.0",
        "source_type": "terminalbench_action_only_v1",
        "role": "action/recovery only; pointer observations are never emitted",
    },
    "a11y_cua": {
        "dataset_id": A11Y_CUA_DS,
        "revision": "26ee1103f74436cb7051543ba65d0c57902c0eb6",
        "license": "cc-by-4.0",
        "source_type": "a11y_cua_audit_v1",
        "role": "audit only; no faithful observation for the text worker",
    },
}

PHASE12_CAPS = {
    # The original 2,600/1,400 example targets need roughly 750/400 accepted
    # sessions at the measured windows-per-session rate. The session caps are
    # set from that measurement, not copied from the proposal.
    "openhands_sessions": 850,
    "openhands_examples": 2600,
    "whitecircle_sessions": 450,
    "whitecircle_examples": 1400,
    "open_swe_sessions": 1200,
    "open_swe_examples": 500,
    "swe_hero_sessions": 1200,
    "swe_hero_examples": 150,
    "terminalbench_sessions": 800,
    "terminalbench_examples": 800,
    "pi_thomas_sessions": 7,
    "pi_thomas_examples": 20,
    "codex_sessions": 2,
    "codex_examples": 2,
    "a11y_cua_sessions": 0,
    "a11y_cua_examples": 0,
}

SHELL_TOOLS = {
    "shell", "execute_bash", "bash_command", "bash", "Bash",
    "run_shell_command", "execute", "Shell",
}
READ_TOOLS = {"read", "read_file", "Read"}
WRITE_TOOLS = {"write", "write_file", "Write"}
LIST_TOOLS = {"ls", "list_files", "ListDirectory", "list_directory"}
PLANNING_TOOLS = {
    "think", "task_tracker", "TodoWrite", "update_plan", "plan",
}
COMPLETION_TOOLS = {"finish", "mark_task_complete", "answer", "submit"}

A11Y_CLICK_EVENTS = {"click", "mouse_click", "left_click", "double_click"}
A11Y_TYPE_EVENTS = {"type", "type_text", "set_text", "text_input", "write"}
A11Y_DROPPED = {
    "key_press": "no canonical key tool; a key event is not text input",
    "hotkey": "no canonical hotkey tool",
    "scroll": "no canonical scroll tool",
    "drag": "no canonical drag tool",
    "mouse_move": "no canonical cursor-move tool",
    "window_switch": "open_app is requested, not inferred from a window switch",
    "screenshot": "accessibility tree is not a screenshot; never synthesized",
}


class AdapterError(RuntimeError):
    """A source cannot be converted faithfully."""


# ---------------------------------------------------------------------------
# stats / parquet helpers
# ---------------------------------------------------------------------------

def init_stats(stats: dict | None) -> dict:
    stats = stats if stats is not None else {}
    V6._init_adapter_stats(stats)
    stats.setdefault("dropped_actions", {})
    stats.setdefault("filtered_events", 0)
    stats.setdefault("terminal_observation_omitted", 0)
    stats.setdefault("verified_success", 0)
    return stats


def _bump(stats: dict, key: str, n: int = 1) -> None:
    stats[key] = int(stats.get(key, 0)) + int(n)


def _bump_reason(stats: dict, bucket: str, reason: str, n: int = 1) -> None:
    counts = stats.setdefault(bucket, {})
    counts[reason] = int(counts.get(reason, 0)) + int(n)


def _bump_action(stats: dict, name: str, n: int = 1) -> None:
    counts = stats.setdefault("dropped_actions", {})
    counts[name] = int(counts.get(name, 0)) + int(n)


def _require_pyarrow():
    try:
        import pyarrow.parquet as pq  # noqa: F401
    except Exception as exc:  # pragma: no cover - exercised on a host without pyarrow
        raise AdapterError(
            "pyarrow is required for parquet sources; install it only in the "
            "disposable D: dataset venv, not in the project runtime"
        ) from exc


def _iter_parquet(path: str, columns: list[str], batch_size: int = 64):
    _require_pyarrow()
    import pyarrow.parquet as pq

    if not os.path.isfile(path):
        raise AdapterError(f"parquet source missing: {path}")
    pf = pq.ParquetFile(path)
    for batch in pf.iter_batches(batch_size=batch_size, columns=columns):
        for row in batch.to_pylist():
            yield row


def _parquet_rows(path: str) -> int:
    _require_pyarrow()
    import pyarrow.parquet as pq

    return int(pq.ParquetFile(path).metadata.num_rows)


def _input_inventory(path: str) -> dict:
    entry = {"path": os.path.basename(path), "bytes": None, "sha256": None}
    if os.path.isfile(path):
        entry["bytes"] = os.path.getsize(path)
        entry["sha256"] = V7._sha256_file(path)
    return entry


def _merge_reason_dicts(target: dict, extra: dict) -> dict:
    for key, value in (extra or {}).items():
        target[key] = int(target.get(key, 0)) + int(value)
    return target


def _merge_inner_stats(stats: dict, inner: dict) -> None:
    """Merge adapter outcomes without double-counting the derived file's rows."""
    for key in ("filtered", "rejected", "malformed", "accepted_by_adapter"):
        if key in inner:
            stats[key] = int(stats.get(key, 0)) + int(inner.get(key) or 0)
    if inner.get("filtered_calls"):
        stats["filtered_calls"] = int(stats.get("filtered_calls", 0)) + int(inner["filtered_calls"])
    for key in ("filter_reasons", "reject_reasons", "malformed_reasons"):
        _merge_reason_dicts(stats.setdefault(key, {}), inner.get(key) or {})
    stats["derived_rows"] = int(inner.get("raw_rows") or 0)


# ---------------------------------------------------------------------------
# canonical message assembly
# ---------------------------------------------------------------------------

def _call_obs_map(messages: list[dict]) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in messages:
        if m.get("role") == "tool" and m.get("tool_call_id") is not None:
            out[str(m["tool_call_id"])] = m.get("content") or ""
    return out


def _pair_tool_observations(messages: list[dict]) -> tuple[list[dict], int]:
    """Restore the implicit call/observation pairing in Open-SWE and SWE-Hero.

    Both sources store tool results in order but omit ``tool_call_id``. OpenAI's
    schema normally carries that id; the V6 mapper needs it. Pairing by order is
    the only relationship the source provides, so it is a structural repair, not
    an invented observation. A tool message with no pending call is left alone
    and cannot reach a record because the mapper only walks assistant calls.
    """
    out: list[dict] = []
    pending: list[str] = []
    repaired = 0
    for m in messages:
        msg = dict(m)
        if msg.get("role") == "assistant":
            for c in V6._openai_calls(msg):
                if c.get("id") is not None:
                    pending.append(str(c["id"]))
        elif msg.get("role") == "tool":
            if not msg.get("tool_call_id") and pending:
                msg["tool_call_id"] = pending.pop(0)
                repaired += 1
        out.append(msg)
    return out, repaired


def _messages_from_events(user_text: str, events: list[dict]) -> list[dict]:
    out = [{"role": "user", "content": user_text}] if user_text else []
    for ev in events:
        text = (ev.get("text") or "").strip()
        if text:
            out.append({"role": "assistant", "content": text})
        call = ev.get("call")
        if call:
            out.append({"role": "assistant", "content": D.render_tool_calls([call]),
                        "tool_calls": [call]})
            if ev.get("obs") is not None:
                out.append({"role": "tool", "content": ev["obs"]})
    return out


def _scan_dropped_actions(messages: list[dict], stats: dict) -> None:
    """Count every native action the canonical mapper will not represent."""
    for m in messages:
        if m.get("role") != "assistant":
            continue
        for c in V6._openai_calls(m):
            name = c.get("name")
            if name in ("think", "task_tracker"):
                _bump_action(stats, f"planning_not_canonical:{name}")
            elif name == "finish":
                continue
            elif name == "execute_bash":
                continue
            elif name == "str_replace_editor":
                cmd = (c.get("arguments") or {}).get("command")
                if cmd in ("grep", "undo_edit"):
                    _bump_action(stats, f"unmapped_editor_command:{cmd}")
            elif name not in ("ask_user",):
                _bump_action(stats, f"unmapped_tool:{name}")


# ---------------------------------------------------------------------------
# OpenHands-shaped parquet sources
# ---------------------------------------------------------------------------

def _write_shaped_row(fh, *, messages, instance_id, repo, trajectory_id,
                      exit_status="submit", resolved=1) -> None:
    row = {
        "trajectory": messages,
        "instance_id": instance_id,
        "repo": repo,
        "trajectory_id": trajectory_id,
        "exit_status": exit_status,
        "resolved": resolved,
    }
    fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")


def _run_openhands_adapter(derived_path: str, *, revision: str, license: dict,
                           source: str, source_type: str,
                           selected_lines: list[int], selected_meta: dict[int, dict],
                           stats: dict, verified_success: bool,
                           synthetic: bool = False) -> tuple[list[dict], list[dict]]:
    """Run the V6 adapter on a derived file and restore original provenance."""
    inner: dict = {}
    records, rejected = V6.adapt_openhands_completion(
        paths=[derived_path], revision=revision, license=license, source=source,
        source_type=source_type, stats=inner)
    _merge_inner_stats(stats, inner)
    used: set[str] = set()
    for rec in records:
        meta = rec.setdefault("meta", {})
        derived_line = int(meta.get("source_line") or 0)
        orig_line = (selected_lines[derived_line - 1]
                     if 0 < derived_line <= len(selected_lines) else derived_line)
        row_meta = selected_meta.get(orig_line, {})
        iid = str(meta.get("instance_id") or row_meta.get("instance_id") or "")
        tid = str(meta.get("trajectory_id") or row_meta.get("trajectory_id") or "")
        raw_id = f"{iid}:{tid}" if iid and tid else f"{iid or source}:{orig_line}"
        if raw_id in used:
            raw_id = f"{raw_id}:{orig_line}"
        used.add(raw_id)
        meta["adapter_record_uid"] = meta.get("record_uid")
        meta["raw_id"] = raw_id
        meta["source_record_id"] = tid or raw_id
        meta["source_line"] = orig_line
        meta["group_id"] = iid or tid or row_meta.get("repo") or raw_id
        meta["instance_id"] = iid or meta.get("instance_id")
        meta["repo"] = row_meta.get("repo") or meta.get("repo")
        meta["trajectory_id"] = tid or meta.get("trajectory_id")
        meta["verified_success"] = bool(verified_success)
        meta["label_source"] = "observed_native"
        meta["mapping_verdict"] = "TRANSFORMABLE"
        meta["synthetic"] = bool(synthetic)
        meta["adapter_version"] = ADAPTER_VERSION
        if row_meta.get("upstream_license"):
            meta["upstream_row_license"] = row_meta["upstream_license"]
        if row_meta.get("model_patch_chars") is not None:
            meta["model_patch_chars"] = row_meta["model_patch_chars"]
        if row_meta.get("dataset"):
            meta["upstream_task_set"] = row_meta["dataset"]
        if verified_success:
            _bump(stats, "verified_success")
    return records, rejected


def adapt_open_swe(paths: list[str], revision: str, license: dict,
                   source: str = OPEN_SWE_DS,
                   source_type: str = "open_swe_openhands_v1",
                   stats: dict | None = None, limit: int | None = None,
                   derived_dir: str | None = None) -> tuple[list[dict], list[dict]]:
    """Convert ``nvidia/Open-SWE-Traces`` rows with ``resolved == 1`` only.

    The native ``finish`` call is counted on every run, including unresolved
    ones, but only resolved runs may become records. ``think`` is not a tool in
    the canonical namespace and is dropped with a counter.
    """
    if len(paths) != 1:
        raise AdapterError("open_swe: pass exactly one parquet shard per adapter call")
    stats = init_stats(stats)
    selected_lines: list[int] = []
    selected_meta: dict[int, dict] = {}
    base = derived_dir or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                       "_derived")
    os.makedirs(base, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="smf-open-swe-", dir=base)
    derived = os.path.join(tmp, "rows.jsonl")
    try:
        with open(derived, "w", encoding="utf-8") as fh:
            for path in paths:
                _bump(stats, "raw_files")
                stats["raw_bytes"] = int(stats.get("raw_bytes", 0)) + (
                    os.path.getsize(path) if os.path.isfile(path) else 0)
                for line_no, row in enumerate(
                        _iter_parquet(path, ["instance_id", "repo", "trajectory_id",
                                             "messages", "resolved", "license",
                                             "hf_dataset_name"]), 1):
                    if limit is not None and stats["raw_rows"] >= limit:
                        break
                    _bump(stats, "raw_rows")
                    _bump(stats, "raw_units")
                    messages = row.get("messages")
                    if not isinstance(messages, list) or not messages:
                        _bump(stats, "malformed")
                        _bump_reason(stats, "malformed_reasons", "bad_messages")
                        continue
                    messages, paired = _pair_tool_observations(messages)
                    if paired:
                        stats["observations_paired"] = int(stats.get("observations_paired", 0)) + paired
                    finish_calls = sum(
                        1 for m in messages if m.get("role") == "assistant"
                        for c in V6._openai_calls(m) if c.get("name") == "finish")
                    stats["finish_calls"] = int(stats.get("finish_calls", 0)) + finish_calls
                    _scan_dropped_actions(messages, stats)
                    if row.get("resolved") != 1:
                        _bump(stats, "filtered")
                        _bump_reason(stats, "filter_reasons", "resolved_not_1")
                        stats["finish_calls_in_unresolved"] = int(
                            stats.get("finish_calls_in_unresolved", 0)) + finish_calls
                        continue
                    iid = str(row.get("instance_id") or "")
                    tid = str(row.get("trajectory_id") or "")
                    selected_lines.append(line_no)
                    selected_meta[line_no] = {
                        "instance_id": iid,
                        "repo": row.get("repo"),
                        "trajectory_id": tid,
                        "upstream_license": row.get("license"),
                        "dataset": row.get("hf_dataset_name"),
                    }
                    _write_shaped_row(fh, messages=messages, instance_id=iid,
                                      repo=row.get("repo"), trajectory_id=tid)
        records, rejected = _run_openhands_adapter(
            derived, revision=revision, license=license, source=source,
            source_type=source_type, selected_lines=selected_lines,
            selected_meta=selected_meta, stats=stats, verified_success=True)
        stats["input_inventory"] = [_input_inventory(p) for p in paths]
        return records, rejected
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def adapt_swe_hero(paths: list[str], revision: str, license: dict,
                   source: str = SWE_HERO_DS,
                   source_type: str = "swe_hero_openhands_synthetic_v1",
                   stats: dict | None = None, limit: int | None = None,
                   derived_dir: str | None = None) -> tuple[list[dict], list[dict]]:
    """Convert ``nvidia/SWE-Hero-openhands-trajectories`` as capped synthetic data.

    A row needs a non-empty ``model_patch``. A final error observation rejects
    the row. ``verified_success`` is recorded only when the observation before
    ``finish`` carries an explicit success signal; the dataset's 100% finish
    rate is not treated as a success distribution.
    """
    if len(paths) != 1:
        raise AdapterError("swe_hero: pass exactly one parquet shard per adapter call")
    stats = init_stats(stats)
    selected_lines: list[int] = []
    selected_meta: dict[int, dict] = {}
    base = derived_dir or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                       "_derived")
    os.makedirs(base, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="smf-swe-hero-", dir=base)
    derived = os.path.join(tmp, "rows.jsonl")
    try:
        with open(derived, "w", encoding="utf-8") as fh:
            for path in paths:
                _bump(stats, "raw_files")
                stats["raw_bytes"] = int(stats.get("raw_bytes", 0)) + (
                    os.path.getsize(path) if os.path.isfile(path) else 0)
                for line_no, row in enumerate(
                        _iter_parquet(path, ["instance_id", "repo", "trajectory_id",
                                             "trajectory", "model_patch", "license",
                                             "dataset"]), 1):
                    if limit is not None and stats["raw_rows"] >= limit:
                        break
                    _bump(stats, "raw_rows")
                    _bump(stats, "raw_units")
                    messages = row.get("trajectory")
                    if not isinstance(messages, list) or not messages:
                        _bump(stats, "malformed")
                        _bump_reason(stats, "malformed_reasons", "bad_trajectory")
                        continue
                    messages, paired = _pair_tool_observations(messages)
                    if paired:
                        stats["observations_paired"] = int(stats.get("observations_paired", 0)) + paired
                    _scan_dropped_actions(messages, stats)
                    finish_calls = sum(
                        1 for m in messages if m.get("role") == "assistant"
                        for c in V6._openai_calls(m) if c.get("name") == "finish")
                    stats["finish_calls"] = int(stats.get("finish_calls", 0)) + finish_calls
                    patch = row.get("model_patch")
                    if not isinstance(patch, str) or not patch.strip():
                        _bump(stats, "filtered")
                        _bump_reason(stats, "filter_reasons", "empty_model_patch")
                        continue
                    last_obs = None
                    last_call = None
                    obs_by_id = _call_obs_map(messages)
                    for m in messages:
                        if m.get("role") != "assistant":
                            continue
                        for c in V6._openai_calls(m):
                            if c.get("name") == "finish":
                                break
                            obs = obs_by_id.get(str(c.get("id"))) if c.get("id") is not None else None
                            if obs is not None:
                                last_obs, last_call = obs, c.get("name")
                    error_obs = bool(last_obs) and (
                        V6._observation_is_error(last_obs)
                        or bool(V7._ERROR_LINE_RE.search(last_obs)))
                    if error_obs:
                        _bump(stats, "filtered")
                        _bump_reason(stats, "filter_reasons", "final_observation_error")
                        continue
                    verified = bool(last_obs) and V7._observation_success(last_obs, last_call)
                    if patch.strip():
                        selected_lines.append(line_no)
                        selected_meta[line_no] = {
                            "instance_id": str(row.get("instance_id") or ""),
                            "repo": row.get("repo"),
                            "trajectory_id": str(row.get("trajectory_id") or ""),
                            "upstream_license": row.get("license"),
                            "model_patch_chars": len(patch),
                            "dataset": row.get("dataset"),
                            "verified_success": verified,
                        }
                        _write_shaped_row(fh, messages=messages,
                                          instance_id=str(row.get("instance_id") or ""),
                                          repo=row.get("repo"),
                                          trajectory_id=str(row.get("trajectory_id") or ""))
        records, rejected = _run_openhands_adapter(
            derived, revision=revision, license=license, source=source,
            source_type=source_type, selected_lines=selected_lines,
            selected_meta=selected_meta, stats=stats, verified_success=False,
            synthetic=True)
        for rec in records:
            meta = rec.setdefault("meta", {})
            orig = int(meta.get("source_line") or 0)
            role = selected_meta.get(orig, {})
            meta["verified_success"] = bool(role.get("verified_success"))
            meta["synthetic"] = True
            meta["synthetic_source"] = SWE_HERO_DS
        stats["verified_success"] = sum(
            1 for r in records if (r.get("meta") or {}).get("verified_success"))
        stats["input_inventory"] = [_input_inventory(p) for p in paths]
        return records, rejected
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# Terminal-Bench action-only adapter
# ---------------------------------------------------------------------------

def _cmd_text(cmd) -> str | None:
    if isinstance(cmd, str):
        return cmd if cmd.strip() else None
    if isinstance(cmd, list):
        parts = [str(x) for x in cmd]
        if len(parts) >= 3 and parts[0] in ("bash", "sh") and parts[1] in ("-lc", "-c"):
            return parts[2] if parts[2].strip() else None
        return " ".join(parts) if parts else None
    return None


def _path_arg(args: dict) -> str | None:
    for key in ("path", "file_path", "file", "filename"):
        value = args.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _terminalbench_call(fn: str, cmd, args: dict, obs: str | None,
                        state: V6._FileState) -> tuple[dict | None, str | None]:
    if fn in PLANNING_TOOLS:
        return None, f"planning_not_canonical:{fn}"
    if fn in COMPLETION_TOOLS:
        return None, f"completion_not_used:{fn}"
    if fn in SHELL_TOOLS:
        command = _cmd_text(cmd)
        if command is None and isinstance(args, dict):
            command = _cmd_text(args.get("command") or args.get("cmd"))
        if not command:
            return None, "pointer_or_missing_command"
        if re.search(r"\$\d+", command):
            return None, "pointer_command"
        if ("COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT" in command
                or "mark_task_complete" in command):
            return None, "completion_command_not_used"
        if V6._is_mutation_cmd(command):
            state.state.clear()
        return {"name": "shell_run", "arguments": {"command": command}}, None
    if fn == "str_replace_editor":
        return V6._openhands_editor_canon(args or {}, obs, state)
    if fn in READ_TOOLS:
        path = _path_arg(args or {})
        return ({"name": "fs_read", "arguments": {"path": path}}, None) if path else (None, "invalid_read_path")
    if fn in WRITE_TOOLS:
        path = _path_arg(args or {})
        content = (args or {}).get("content")
        if path and isinstance(content, str):
            return {"name": "fs_write", "arguments": {"path": path, "content": content}}, None
        return None, "invalid_write_args"
    if fn in LIST_TOOLS:
        path = _path_arg(args or {}) or "."
        return {"name": "fs_list", "arguments": {"path": path}}, None
    if fn in ("Edit", "replace"):
        return None, "unreconstructible_edit"
    if fn in ("Grep", "grep", "Search"):
        return None, "no_canonical_grep"
    return None, f"unmapped_tool:{fn}"


def adapt_terminalbench(paths: list[str], revision: str, license: dict,
                        source: str = TERMINALBENCH_DS,
                        source_type: str = "terminalbench_action_only_v1",
                        stats: dict | None = None, limit: int | None = None,
                        max_trials_per_task: int = 2) -> tuple[list[dict], list[dict]]:
    """Convert Terminal-Bench trials into action-only canonical records.

    Rules:
    * a real user instruction is required; ``$xx`` and warmup messages are not
      instructions;
    * ``$xx`` observations are never emitted as tool output;
    * calls whose own observation is a pointer or empty are dropped, except the
      final kept call, whose result is simply not part of this example;
    * completion calls are never mapped;
    * at most ``max_trials_per_task`` trials per ``task_name`` are accepted, and
      ``task_name`` is the split group.
    """
    stats = init_stats(stats)
    records: list[dict] = []
    rejected: list[dict] = []
    task_counts: Counter = Counter()
    for path in paths:
        _bump(stats, "raw_files")
        stats["raw_bytes"] = int(stats.get("raw_bytes", 0)) + (
            os.path.getsize(path) if os.path.isfile(path) else 0)
        for line_no, row in enumerate(
                _iter_parquet(path, ["task_name", "agent", "model", "reward",
                                     "trial_name", "trial_id", "steps"]), 1):
            if limit is not None and stats["raw_rows"] >= limit:
                break
            _bump(stats, "raw_rows")
            _bump(stats, "raw_units")
            raw_id = str(row.get("trial_id") or row.get("trial_name") or line_no)
            task = str(row.get("task_name") or "")
            steps_raw = row.get("steps")
            try:
                steps = json.loads(steps_raw) if isinstance(steps_raw, str) else steps_raw
            except Exception:
                steps = None
            if not isinstance(steps, list) or not steps:
                _bump(stats, "filtered")
                _bump_reason(stats, "filter_reasons", "no_parsable_steps")
                continue
            if not task:
                _bump(stats, "filtered")
                _bump_reason(stats, "filter_reasons", "missing_task_name")
                continue
            if task_counts[task] >= max_trials_per_task:
                _bump(stats, "filtered")
                _bump_reason(stats, "filter_reasons", "task_trial_cap")
                continue
            user_text = ""
            for st in steps:
                if st.get("src") != "user":
                    continue
                msg = str(st.get("msg") or "").strip()
                if (msg and not re.fullmatch(r"\$\d+", msg)
                        and msg.lower() != "warmup"
                        and "<environment_context>" not in msg
                        and "approval_policy" not in msg):
                    user_text = msg
                    break
            if not user_text:
                _bump(stats, "filtered")
                _bump_reason(stats, "filter_reasons", "no_task_instruction")
                continue
            state = V6._FileState()
            raw_events: list[dict] = []
            for st in steps:
                src = st.get("src")
                msg = str(st.get("msg") or "").strip()
                tools = st.get("tools") or []
                obs = st.get("obs")
                obs_text = obs if isinstance(obs, str) else None
                if obs_text is not None:
                    if re.fullmatch(r"\$\d+", obs_text.strip()):
                        obs_text = None
                    elif not obs_text.strip():
                        obs_text = None
                if src == "agent" and not tools and msg and not msg.startswith("Executed "):
                    if not re.fullmatch(r"\$\d+", msg):
                        raw_events.append({"text": msg})
                if not isinstance(tools, list):
                    continue
                for tool in tools:
                    if not isinstance(tool, dict):
                        continue
                    fn = str(tool.get("fn") or "")
                    call, reason = _terminalbench_call(
                        fn, tool.get("cmd"), tool.get("args") or {}, obs_text, state)
                    if call is None:
                        _bump_action(stats, reason or "unmapped")
                        continue
                    raw_events.append({"call": call, "obs": obs_text})
            # Remove events with no observation unless they are the last call.
            call_indices = [i for i, e in enumerate(raw_events) if e.get("call")]
            if len(call_indices) < 2:
                _bump(stats, "filtered")
                _bump_reason(stats, "filter_reasons", "fewer_than_two_actions")
                continue
            last_call = call_indices[-1]
            raw_events = raw_events[:last_call + 1]
            kept: list[dict] = []
            for i, ev in enumerate(raw_events):
                if ev.get("call") and ev.get("obs") is None and i != last_call:
                    _bump_action(stats, "missing_observation_dropped")
                    continue
                kept.append(ev)
            kept_call_indices = [i for i, e in enumerate(kept) if e.get("call")]
            if len(kept_call_indices) < 2:
                _bump(stats, "filtered")
                _bump_reason(stats, "filter_reasons", "fewer_than_two_usable_actions")
                continue
            terminal_idx = kept_call_indices[-1]
            terminal_omitted = kept[terminal_idx].get("obs") is not None
            kept[terminal_idx]["obs"] = None
            messages = _messages_from_events(user_text, kept)
            calls = [e["call"] for e in kept if e.get("call")]
            bad = V6._validate_calls(calls, source)
            if bad:
                _bump(stats, "rejected")
                _bump_reason(stats, "reject_reasons", "invalid_args")
                rejected.append({"source": source, "stage": "adapter", "reason": "invalid_args",
                                 "detail": bad[:3], "raw_id": raw_id})
                continue
            problems = V4.validate_final_target_v4(messages)
            if problems:
                _bump(stats, "rejected")
                _bump_reason(stats, "reject_reasons", problems[0])
                rejected.append({"source": source, "stage": "adapter", "reason": problems[0],
                                 "raw_id": raw_id})
                continue
            meta = {
                "instance_id": task,
                "task_name": task,
                "group_id": task,
                "agent": row.get("agent"),
                "model": row.get("model"),
                "reward": row.get("reward"),
                "trial_name": row.get("trial_name"),
                "trial_id": row.get("trial_id"),
                "source_line": line_no,
                "verified_success": row.get("reward") == 1,
                "label_source": "observed_native",
                "action_only": True,
                "terminal_observation_omitted": terminal_omitted,
                "observation_kind": "display_summary",
                "mapping_verdict": "TRANSFORMABLE",
                "adapter_version": ADAPTER_VERSION,
            }
            rec = V5._new_record(source, revision, license, messages, raw_id,
                                 source_type, meta)
            records.append(rec)
            task_counts[task] += 1
            _bump(stats, "accepted_by_adapter")
            if terminal_omitted:
                _bump(stats, "terminal_observation_omitted")
            if row.get("reward") == 1:
                _bump(stats, "verified_success")
    stats["input_inventory"] = [_input_inventory(p) for p in paths]
    return records, rejected


# ---------------------------------------------------------------------------
# A11y-CUA audit-only adapter
# ---------------------------------------------------------------------------

def a11y_mapping_table() -> list[dict]:
    return [
        {"source_event": "click", "canonical": "ui_click", "verdict": "EXACT",
         "requirement": "real x/y coordinates"},
        {"source_event": "mouse_click", "canonical": "ui_click", "verdict": "EXACT",
         "requirement": "real x/y coordinates"},
        {"source_event": "type", "canonical": "ui_type", "verdict": "EXACT",
         "requirement": "real text, not per-key events"},
        {"source_event": "type_text", "canonical": "ui_type", "verdict": "EXACT",
         "requirement": "real text"},
        {"source_event": "key_press", "canonical": None, "verdict": "DROPPED",
         "requirement": "no canonical key tool; never silently become ui_type"},
        {"source_event": "hotkey", "canonical": None, "verdict": "DROPPED",
         "requirement": "no canonical hotkey tool"},
        {"source_event": "scroll", "canonical": None, "verdict": "DROPPED",
         "requirement": "no canonical scroll tool"},
        {"source_event": "drag", "canonical": None, "verdict": "DROPPED",
         "requirement": "no canonical drag tool"},
        {"source_event": "window_switch", "canonical": None, "verdict": "DROPPED",
         "requirement": "open_app is a request, not an observed window switch"},
        {"source_event": "a11y_tree", "canonical": None, "verdict": "DROPPED",
         "requirement": "an accessibility tree is not a screenshot; never synthesized"},
    ]


def audit_a11y_session(metadata_path: str, log_paths: list[str],
                       stats: dict | None = None) -> dict:
    stats = stats if stats is not None else {}
    stats.setdefault("event_types", {})
    stats.setdefault("convertible_actions", 0)
    stats.setdefault("dropped_events", {})
    stats.setdefault("sessions", 0)
    if os.path.isfile(metadata_path):
        with open(metadata_path, encoding="utf-8", errors="replace") as fh:
            metadata = json.load(fh)
        stats["sessions"] = int(stats.get("sessions", 0)) + 1
        task = metadata.get("task") or {}
        stats["task_title"] = task.get("task_title")
        stats["task_id"] = task.get("task_id")
        stats["task_success"] = task.get("success")
    for path in log_paths:
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                rows = json.load(fh)
        except Exception:
            stats["dropped_events"]["malformed_log"] = int(
                stats["dropped_events"].get("malformed_log", 0)) + 1
            continue
        if not isinstance(rows, list):
            continue
        for row in rows:
            event = (row or {}).get("event") or {}
            etype = str(event.get("type") or "unknown")
            stats["event_types"][etype] = int(stats["event_types"].get(etype, 0)) + 1
            if etype in A11Y_CLICK_EVENTS:
                x, y = event.get("x"), event.get("y")
                if isinstance(x, int) and isinstance(y, int):
                    stats["convertible_actions"] += 1
                else:
                    stats["dropped_events"]["click_without_coordinates"] = int(
                        stats["dropped_events"].get("click_without_coordinates", 0)) + 1
            elif etype in A11Y_TYPE_EVENTS:
                text = event.get("text")
                if isinstance(text, str) and text:
                    stats["convertible_actions"] += 1
                else:
                    stats["dropped_events"]["type_without_text"] = int(
                        stats["dropped_events"].get("type_without_text", 0)) + 1
            else:
                reason = A11Y_DROPPED.get(etype, "unmapped_event_type")
                stats["dropped_events"][reason] = int(
                    stats["dropped_events"].get(reason, 0)) + 1
    return stats


def adapt_a11y_cua(metadata_path: str, log_paths: list[str], revision: str,
                   license: dict, source: str = A11Y_CUA_DS,
                   source_type: str = "a11y_cua_audit_v1",
                   stats: dict | None = None, emit_records: bool = False
                   ) -> tuple[list[dict], list[dict]]:
    """Audit a Reduced-A11y-CUA session; never emit an unobserved action.

    The canonical tools return observations. A11y-CUA supplies an accessibility
    tree, not a screenshot, and no tool result. Emitting a record would require
    inventing the observation, so the adapter refuses. Set ``emit_records`` only
    after a future interface supplies a faithful text observation.
    """
    stats = audit_a11y_session(metadata_path, log_paths, stats)
    if emit_records:
        raise AdapterError(
            "a11y_cua_no_faithful_observation: accessibility trees are not "
            "screenshots and the session has no canonical tool result")
    stats.setdefault("rejected_events", sum((stats.get("dropped_events") or {}).values()))
    stats["mapping_table"] = a11y_mapping_table()
    stats["adapter_version"] = ADAPTER_VERSION
    return [], []
