"""Offline tests for smf_data_v6 (Phase 9). No network, no GPU, no training.

Covers: whitecircle adapter, OpenHands adapter, Codex ask_user adapter,
lifecycle validation, partitions, split, dedupe, audit, integrity.
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import smf_paths  # noqa: E402

paths = smf_paths
paths.configure_local_env()

import smf_data as D  # noqa: E402
import smf_data_v5 as V5  # noqa: E402
import smf_data_v6 as V6  # noqa: E402
import smf_license as LIC  # noqa: E402

# ------------------------------------------------------------------ Phase 10A
# Fixture decisions for synthetic fixtures. ``fixture=True``; adapters accept
# them for tests but builders refuse them.
DEC_WC = LIC.fixture_decision("whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces", "rev", declared_license="cc-by-4.0")
DEC_OH = LIC.fixture_decision("nebius/SWE-rebench-openhands-trajectories", "rev", declared_license="cc-by-4.0")
DEC_CODEX = LIC.fixture_decision("israellaguan/codex-tool-use-trajectories", "rev", declared_license="mit")

FAILS = []
TMP = paths.temp_path("test-data-v6")
os.makedirs(TMP, exist_ok=True)


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def w_jsonl(lines, name):
    p = os.path.join(TMP, name)
    with open(p, "w", encoding="utf-8") as fh:
        for line in lines:
            fh.write(json.dumps(line) + "\n")
    return p


def w_file(path, text):
    os.makedirs(os.path.dirname(path) or TMP, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


# ------------------------------------------------------------------ fixtures
FILE_A = "def a():\n    return OLD\n"
FILE_A_EDITED = "def a():\n    return NEW\n"

WHITECIRCLE_ROWS = [
    # 1: read + edit + final text -> ordinary_final
    {
        "task_id": "acme__repo-465",
        "messages": json.dumps([
            {"role": "system", "content": "You are a coding agent."},
            {"role": "user", "content": "Fix the bug in a.py."},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "c1", "type": "function",
                 "function": {"name": "read", "arguments": {"path": "/workspace/repo/a.py"}}}]},
            {"role": "tool", "tool_call_id": "c1", "content": FILE_A},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "c2", "type": "function",
                 "function": {"name": "edit", "arguments": {
                     "path": "/workspace/repo/a.py",
                     "edits": [{"oldText": "    return OLD\n", "newText": "    return NEW\n"}]}}}]},
            {"role": "tool", "tool_call_id": "c2", "content": "Successfully replaced 1 block(s)."},
            {"role": "assistant", "content": "Fixed the bug: now returns NEW."},
        ]),
        "tools": json.dumps([
            {"type": "function", "function": {"name": "read", "arguments": {"type": "object"}}},
        ]),
        "num_turns": 2,
    },
    # 2: write + final text (no edit)
    {
        "task_id": "acme__repo-470",
        "messages": json.dumps([
            {"role": "user", "content": "Create b.py."},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "w1", "type": "function",
                 "function": {"name": "write", "arguments": {
                     "path": "/workspace/repo/b.py", "content": "print('hi')\n"}}}]},
            {"role": "tool", "tool_call_id": "w1", "content": "Successfully wrote b.py."},
            {"role": "assistant", "content": "Created b.py."},
        ]),
        "tools": "[]",
        "num_turns": 1,
    },
]
WHITECIRCLE_BAD_ROWS = [
    # 3: edit without prior full read -> edit_without_base_content
    {
        "task_id": "acme__repo-471",
        "messages": json.dumps([
            {"role": "user", "content": "Edit c.py."},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "e1", "type": "function",
                 "function": {"name": "edit", "arguments": {
                     "path": "/workspace/repo/c.py",
                     "edits": [{"oldText": "x", "newText": "y"}]}}}]},
            {"role": "tool", "tool_call_id": "e1", "content": "ok"},
            {"role": "assistant", "content": "Edited c.py."},
        ]),
        "tools": "[]",
        "num_turns": 1,
    },
    # 4: unknown tool `find` -> unmapped_tool
    {
        "task_id": "acme__repo-472",
        "messages": json.dumps([
            {"role": "user", "content": "Find the file."},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "f1", "type": "function",
                 "function": {"name": "find", "arguments": {"path": "/workspace", "pattern": "a.py"}}}]},
            {"role": "tool", "tool_call_id": "f1", "content": ""},
            {"role": "assistant", "content": "Found it."},
        ]),
        "tools": "[]",
        "num_turns": 1,
    },
    # 5: trailing tool call, no final assistant text -> invalid
    {
        "task_id": "acme__repo-473",
        "messages": json.dumps([
            {"role": "user", "content": "Run a command."},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "s1", "type": "function",
                 "function": {"name": "bash", "arguments": {"command": "ls"}}}]},
        ]),
        "tools": "[]",
        "num_turns": 1,
    },
]
WHITECIRCLE_FILE = w_jsonl(WHITECIRCLE_ROWS + WHITECIRCLE_BAD_ROWS, "whitecircle_fixture.jsonl")

OPENHANDS_FILE = w_jsonl([
    # resolved=1 with native finish: shell_run -> fs_read -> str_replace (reconstructed) -> finish
    {
        "trajectory_id": "t1", "instance_id": "acme__repo-1", "repo": "acme/repo",
        "resolved": 1, "exit_status": "submit", "gen_tests_correct": 1,
        "trajectory": [
            {"content": "You are OpenHands agent...", "role": "system"},
            {"content": "Fix the bug.", "role": "user"},
            {"content": None, "role": "assistant", "tool_calls": [
                {"id": "t1_c1", "type": "function", "function": {"name": "execute_bash",
                                                                 "arguments": {"command": "git diff"}}}]},
            {"content": "nothing to see", "role": "tool", "tool_call_id": "t1_c1", "name": "execute_bash"},
            {"content": None, "role": "assistant", "tool_calls": [
                {"id": "t1_c2", "type": "function", "function": {"name": "str_replace_editor",
                                                                 "arguments": {"command": "view",
                                                                               "path": "/workspace/a.py"}}}]},
            {"content": "Here's the result of running `cat -n` on /workspace/a.py:\n     1\tdef a():\n     2\t    return OLD\n",
             "role": "tool", "tool_call_id": "t1_c2", "name": "str_replace_editor"},
            {"content": None, "role": "assistant", "tool_calls": [
                {"id": "t1_c3", "type": "function", "function": {"name": "str_replace_editor",
                                                                 "arguments": {"command": "str_replace",
                                                                               "path": "/workspace/a.py",
                                                                               "old_str": "    return OLD",
                                                                               "new_str": "    return NEW"}}}]},
            {"content": "The file was edited.", "role": "tool", "tool_call_id": "t1_c3", "name": "str_replace_editor"},
            {"content": None, "role": "assistant", "tool_calls": [
                {"id": "t1_c4", "type": "function", "function": {"name": "think",
                                                                 "arguments": {"thought": "verify"}}},
                {"id": "t1_c5", "type": "function", "function": {"name": "execute_bash",
                                                                 "arguments": {"command": "pytest -q"}}},
                {"id": "t1_c6", "type": "function", "function": {"name": "finish",
                                                                 "arguments": {"message": "All path utility tests pass."}}},
            ]},
            {"content": "All path utility tests pass.", "role": "tool", "tool_call_id": "t1_c6", "name": "finish"},
            {"content": "1 passed", "role": "tool", "tool_call_id": "t1_c5", "name": "execute_bash"},
        ],
        "tools": [],
    },
    # resolved=0 -> rejected
    {
        "trajectory_id": "t2", "instance_id": "acme__repo-2", "repo": "acme/repo",
        "resolved": 0, "exit_status": "submit",
        "trajectory": [
            {"content": "system", "role": "system"},
            {"content": "Task", "role": "user"},
            {"content": None, "role": "assistant", "tool_calls": [
                {"id": "t2_c1", "type": "function", "function": {"name": "finish",
                                                                 "arguments": {"message": "fake"}}}]},
        ],
        "tools": [],
    },
    # resolved=1 but no finish -> missing_native_finish
    {
        "trajectory_id": "t3", "instance_id": "acme__repo-3", "repo": "acme/repo",
        "resolved": 1, "exit_status": "submit",
        "trajectory": [
            {"content": "system", "role": "system"},
            {"content": "Task", "role": "user"},
            {"content": None, "role": "assistant", "tool_calls": [
                {"id": "t3_c1", "type": "function", "function": {"name": "execute_bash",
                                                                 "arguments": {"command": "ls"}}}]},
            {"content": "a.py", "role": "tool", "tool_call_id": "t3_c1", "name": "execute_bash"},
        ],
        "tools": [],
    },
    # str_replace with no base -> edit_without_base_content
    {
        "trajectory_id": "t4", "instance_id": "acme__repo-4", "repo": "acme/repo",
        "resolved": 1, "exit_status": "submit",
        "trajectory": [
            {"content": "system", "role": "system"},
            {"content": "Task", "role": "user"},
            {"content": None, "role": "assistant", "tool_calls": [
                {"id": "t4_c1", "type": "function", "function": {"name": "str_replace_editor",
                                                                 "arguments": {"command": "str_replace",
                                                                               "path": "/workspace/a.py",
                                                                               "old_str": "x",
                                                                               "new_str": "y"}}}]},
            {"content": "ok", "role": "tool", "tool_call_id": "t4_c1"},
            {"content": None, "role": "assistant", "tool_calls": [
                {"id": "t4_c2", "type": "function", "function": {"name": "finish",
                                                                 "arguments": {"message": "done"}}}]},
        ],
        "tools": [],
    },
], "openhands_fixture.jsonl")

CODEX_FILE = w_jsonl([
    {
        "id": "019dfe81-1#1", "cwd": r"M:\Codex\JML", "messages": [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "Make the hero bold."},
            {"role": "assistant", "content": "Let me ask which direction.", "tool_calls": [
                {"id": "r1", "type": "function", "function": {"name": "request_user_input",
                                                              "arguments": json.dumps({"questions": [
                                                                  {"header": "H", "id": "q1",
                                                                   "question": "Make the hero bold?",
                                                                   "options": [{"label": "Yes, do it",
                                                                                "description": "Bold the hero."}]}]})}}]},
            {"role": "tool", "tool_call_id": "r1", "content": '{"answers":{"q1":{"answers":["Yes, do it"]}}}'},
            {"role": "assistant", "content": "Great, doing it now."},
        ],
    },
], "codex_fixture.jsonl")

BENCH_CASES_FILE = w_file(os.path.join(TMP, "bench_cases.json"),
                          json.dumps({"suite": "specialist-v1", "cases": [
                              {"id": "S01", "turns": [{"user": "Fix the bug in a.py.", "expect": {"tool": "fs_list"}}]},
                              {"id": "S02", "turns": [{"user": "Make the hero bold.", "expect": {"tool": "fs_write"}}]},
                          ]}))

# ------------------------------------------------------------------ 1. namespace
names = [D.tool_name(t) for t in V6.target_tools()]
check("namespace: 14 canonical PC tools", names == ["fs_list", "fs_read", "fs_write", "fs_move", "fs_delete",
                                                    "proc_list", "proc_kill", "shell_run", "open_app",
                                                    "screenshot", "ui_click", "ui_type", "finish", "ask_user"],
      str(names))

# ------------------------------------------------------------------ 2. whitecircle
recs_w, rej_w = V6.adapt_whitecircle_openai([WHITECIRCLE_FILE], revision="rev", license=DEC_WC, source=V6.WHITECIRCLE_DS)
check("wc: 2 records accepted", len(recs_w) == 2, f"{len(recs_w)} rej={rej_w[:2]}")
wc1 = next((r for r in recs_w if "fs_read" in [D.tool_name(c) for m in r["messages"]
                                               if m["role"] == "assistant" for c in m.get("tool_calls", [])]), None)
if wc1:
    calls = [D.tool_name(c) for m in wc1["messages"] if m["role"] == "assistant" for c in m.get("tool_calls", [])]
    check("wc: edit -> fs_write, read -> fs_read", calls == ["fs_read", "fs_write"], str(calls))
    check("wc: final text", wc1["messages"][-1]["role"] == "assistant" and
          "Fixed the bug" in wc1["messages"][-1]["content"])
    check("wc: obs preserved", sum(1 for m in wc1["messages"] if m["role"] == "tool") == 2)
    check("wc: lifecycle ok", V6.validate_lifecycle_v6(wc1) == [])
wc2 = next((r for r in recs_w if r["meta"]["raw_id"].startswith("acme__repo-470")), None)
if wc2:
    fs_writes = [c for m in wc2["messages"] if m["role"] == "assistant"
                 for c in m.get("tool_calls", []) if D.tool_name(c) == "fs_write"]
    check("wc: write -> fs_write with content preserved",
          len(fs_writes) == 1 and fs_writes[0]["arguments"]["content"] == "print('hi')\n",
          str(fs_writes[:1]))
check("wc: rejected rows", {r["reason"] for r in rej_w} >= {"edit_without_base_content", "unmapped_tool:find"},
      str(sorted({r["reason"] for r in rej_w})))
wc_rej_edits = any(r["reason"] == "edit_without_base_content" for r in rej_w)
wc_rej_unmapped = any(r["reason"].startswith("unmapped_tool") and "find" in r["reason"] for r in rej_w)
check("wc: edit_without_base_content recorded", wc_rej_edits)
check("wc: find unmapped", wc_rej_unmapped)
check("wc: trailing-tool row rejected",
      any(r["reason"] in ("ends_with_tool", "missing_observation") for r in rej_w) or
      any("lifecycle" in r["reason"] for r in rej_w) or
      any(r["reason"] == "empty_target" for r in rej_w),
      str(sorted({r["reason"] for r in rej_w})))

# ------------------------------------------------------------------ 3. openhands
recs_o, rej_o = V6.adapt_openhands_completion([OPENHANDS_FILE], revision="rev", license=DEC_OH, source=V6.OPENHANDS_DS)
check("oh: 1 record accepted", len(recs_o) == 1, f"{len(recs_o)} rej={rej_o[:3]}")
oh1 = recs_o[0]
calls = [D.tool_name(c) for m in oh1["messages"] if m["role"] == "assistant" for c in m.get("tool_calls", [])]
check("oh: calls = shell_run, fs_read, fs_write, shell_run, finish",
      calls == ["shell_run", "fs_read", "fs_write", "shell_run", "finish"], str(calls))
check("oh: think dropped", "think" not in calls)
check("oh: finish summary mapped", D.tool_name(oh1["messages"][-1]["tool_calls"][0]) == "finish" and
      oh1["messages"][-1]["tool_calls"][0]["arguments"]["summary"] == "All path utility tests pass.")
check("oh: lifecycle ok", V6.validate_lifecycle_v6(oh1) == [])
check("oh: obs attached for shell_run", any(m["role"] == "tool" and m["content"] == "nothing to see"
                                            for m in oh1["messages"]))
reasons_o = {r["reason"] for r in rej_o}
check("oh: resolved_not_1 rejected", "resolved_not_1" in reasons_o, str(reasons_o))
check("oh: missing_native_finish rejected", "missing_native_finish" in reasons_o)
check("oh: edit_without_base_content rejected", "edit_without_base_content" in reasons_o)

# ------------------------------------------------------------------ 4. codex ask_user
recs_c, rej_c = V6.adapt_codex_ask_user([CODEX_FILE], revision="rev", license=DEC_CODEX, source=V6.CODEX_DS)
check("codex: 1 ask_user record accepted", len(recs_c) == 1, f"{len(recs_c)} rej={rej_c[:2]}")
if recs_c:
    c1 = recs_c[0]
    calls = [D.tool_name(c) for m in c1["messages"] if m["role"] == "assistant" for c in m.get("tool_calls", [])]
    check("codex: final ask_user call", calls == ["ask_user"], str(calls))
    check("codex: question contains question + options", "Make the hero bold?" in c1["messages"][1]["tool_calls"][0]["arguments"]["question"])
    check("codex: answer observation preserved", any("Yes, do it" in m["content"] for m in c1["messages"]
                                                    if m["role"] == "tool"))
    check("codex: following assistant text", c1["messages"][-1]["role"] == "assistant" and
          "Great, doing it now." in c1["messages"][-1]["content"])
    check("codex: lifecycle ok", V6.validate_lifecycle_v6(c1) == [])
    check("codex: mid-trajectory ask_user is not a terminal target",
          V6.classify_final_v6(c1) == "ordinary_final"
          and V6.lifecycle_events_v6(c1)["ask_user_midtrajectory"] == 1,
          f"{V6.classify_final_v6(c1)} {V6.lifecycle_events_v6(c1)}")

# A terminal ask_user is a genuine lifecycle target and needs no observation:
# the episode ends on the question.
terminal_ask = V6._new_record(
    V6.CODEX_DS, "rev", DEC_CODEX,
    [{"role": "user", "content": "Which file should I change?"},
     {"role": "assistant", "content": D.render_tool_calls(
         [{"name": "ask_user", "arguments": {"question": "Which file should I change?"}}]),
      "tool_calls": [{"name": "ask_user", "arguments": {"question": "Which file should I change?"}}]}],
    "terminal-ask-1", "codex_request_user_input_v6")
check("codex: terminal ask_user classified",
      V6.classify_final_v6(terminal_ask) == "explicit_ask_user")
check("codex: terminal ask_user lifecycle valid",
      V6.validate_lifecycle_v6(terminal_ask) == [], str(V6.validate_lifecycle_v6(terminal_ask)))

# ------------------------------------------------------------------ 5. lifecycle / coverage
records = recs_w[:2] + recs_o[:1] + recs_c[:1] + [terminal_ask]
cov = V6.behavior_coverage_v6(records)
check("cov: explicit_finish >= 1", cov["explicit_finish"] >= 1, str(cov.get("explicit_finish")))
check("cov: explicit_ask_user >= 1", cov["explicit_ask_user"] >= 1, str(cov.get("explicit_ask_user")))
check("cov: mid-trajectory ask_user counted separately",
      cov["ask_user_midtrajectory"] >= 1, str(cov.get("ask_user_midtrajectory")))
audit = V6.lifecycle_audit_v6(records)
check("audit: explicit_finish valid", audit["explicit_finish_valid"] >= 1)
check("audit: explicit_ask_user valid", audit["explicit_ask_user_valid"] >= 1)
check("audit: no hard failures on valid records",
      all(V6.validate_lifecycle_v6(r) == [] for r in records),
      str([V6.validate_lifecycle_v6(r) for r in records if V6.validate_lifecycle_v6(r)][:2]))

# ------------------------------------------------------------------ 6. partitions
parts_w = set(V6.record_partitions_v6(wc1)) if wc1 else set()
check("parts: whitecircle -> real_trajectories", "real_trajectories" in parts_w, str(parts_w))
parts_o = set(V6.record_partitions_v6(oh1))
check("parts: oh -> execution_verified_real + completion_trajectories",
      {"execution_verified_real", "completion_trajectories"} <= parts_o, str(parts_o))
parts_c = set(V6.record_partitions_v6(recs_c[0]))
check("parts: codex -> clarification_trajectories", "clarification_trajectories" in parts_c, str(parts_c))

# ------------------------------------------------------------------ 7. schema + provenance
allrecs = recs_w + recs_o
check("schema: records have canonical tools", all(r["tools"] == V6.target_tools() for r in allrecs))
check("schema: lifecycle valid on all real records",
      all(V6.validate_lifecycle_v6(r) == [] for r in allrecs),
      str([V6.validate_lifecycle_v6(r) for r in allrecs if V6.validate_lifecycle_v6(r)][:2]))
for r in allrecs:
    meta = r.get("meta", {})
    assert meta.get("raw_id"), "missing meta.raw_id"
    assert meta.get("source_type"), "missing meta.source_type"
    assert "source" in r
check("provenance: meta.raw_id/source_type/source present on all records", True)

repeat_a = json.loads(json.dumps(WHITECIRCLE_ROWS[0]))
repeat_b = json.loads(json.dumps(WHITECIRCLE_ROWS[0]))
repeat_b["messages"] = repeat_b["messages"].replace("Fix the bug in a.py.",
                                                    "Fix the typo in a.py.")
REPEAT_TASK_FILE = w_jsonl([repeat_a, repeat_b], "whitecircle_repeat_task.jsonl")
recs_repeat, _ = V6.adapt_whitecircle_openai(
    [REPEAT_TASK_FILE], revision="rev", license=DEC_WC, source=V6.WHITECIRCLE_DS)
repeat_ids = [r["meta"]["raw_id"] for r in recs_repeat]
check("provenance: repeated task_id gets distinct per-row raw_id",
      len(recs_repeat) == 2 and len(set(repeat_ids)) == 2, str(repeat_ids))

# ------------------------------------------------------------------ 9. split (group-disjoint)
train, val = V6.split_v6(allrecs, seed=7, val_ratio=0.5)
check("split: train+val == records", train + val == allrecs, f"{len(train)}+{len(val)} vs {len(allrecs)}")
groups_train = {V6.group_key_v6(r) for r in train}
groups_val = {V6.group_key_v6(r) for r in val}
check("split: groups disjoint", groups_train.isdisjoint(groups_val))
user_train = {m["content"] for r in train for m in r["messages"] if m["role"] == "user"}
user_val = {m["content"] for r in val for m in r["messages"] if m["role"] == "user"}
check("leakage: no shared user text between train and val", user_train.isdisjoint(user_val))
deterministic = V6.split_v6(allrecs, seed=7, val_ratio=0.5)
check("split: deterministic", [r["meta"]["raw_id"] for r in train] == [r["meta"]["raw_id"] for r in deterministic[0]])

# ------------------------------------------------------------------ 10. dedupe
r2, j2 = V6.dedupe_v6(recs_w + recs_w[:1])
check("dedupe: exact dupes removed", len(r2) == len(recs_w) and any(r["reason"] == "duplicate_trajectory" for r in j2),
      f"{len(r2)} {len(j2)}")

# ------------------------------------------------------------------ 10b. fail-closed regressions
check("apply_edit: None old rejected", V6._apply_edit("abc", None, "x") is None)
check("apply_edit: empty old rejected", V6._apply_edit("abc", "", "x") is None)
check("apply_edit: non-string new rejected", V6._apply_edit("abc", "a", None) is None)
check("apply_edit: unique replacement works", V6._apply_edit("a\nb\n", "a", "z") == "z\nb\n")
check("apply_edit: ambiguous replacement rejected", V6._apply_edit("a\na\n", "a", "z") is None)

VIEW_RANGE_FILE = w_jsonl([{
    "trajectory_id": "vr", "instance_id": "acme__repo-vr", "repo": "acme/repo",
    "resolved": 1, "exit_status": "submit",
    "trajectory": [
        {"content": "sys", "role": "system"},
        {"content": "Task", "role": "user"},
        {"content": None, "role": "assistant", "tool_calls": [
            {"id": "vr1", "type": "function", "function": {
                "name": "str_replace_editor",
                "arguments": {"command": "view", "path": "/workspace/a.py",
                              "view_range": [1, 1]}}}]},
        {"content": "Here's the result of running `cat -n` on /workspace/a.py:\n     1\tdef a():\n",
         "role": "tool", "tool_call_id": "vr1"},
        {"content": None, "role": "assistant", "tool_calls": [
            {"id": "vr2", "type": "function", "function": {
                "name": "str_replace_editor",
                "arguments": {"command": "str_replace", "path": "/workspace/a.py",
                              "old_str": "def a():", "new_str": "def b():"}}}]},
        {"content": "ok", "role": "tool", "tool_call_id": "vr2"},
        {"content": None, "role": "assistant", "tool_calls": [
            {"id": "vr3", "type": "function", "function": {
                "name": "finish", "arguments": {"message": "done"}}}]},
    ],
}], "openhands_view_range.jsonl")
recs_vr, rej_vr = V6.adapt_openhands_completion([VIEW_RANGE_FILE], revision="rev", license=DEC_OH, source=V6.OPENHANDS_DS)
check("oh: ranged view cannot back an edit", not recs_vr and
      any(r["reason"] == "edit_without_base_content" for r in rej_vr),
      f"{len(recs_vr)} {[r['reason'] for r in rej_vr]}")

WC_LIMIT_FILE = w_jsonl([{
    "task_id": "acme__repo-limit",
    "messages": json.dumps([
        {"role": "user", "content": "Fix a.py."},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "l1", "type": "function", "function": {
                "name": "read", "arguments": {"path": "/w/a.py", "offset": 0, "limit": 1}}}]},
        {"role": "tool", "tool_call_id": "l1", "content": FILE_A},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "l2", "type": "function", "function": {
                "name": "edit", "arguments": {"path": "/w/a.py",
                                              "edits": [{"oldText": "OLD", "newText": "NEW"}]}}}]},
        {"role": "tool", "tool_call_id": "l2", "content": "ok"},
        {"role": "assistant", "content": "Done."},
    ]),
    "tools": "[]",
}], "whitecircle_limit.jsonl")
recs_l, rej_l = V6.adapt_whitecircle_openai([WC_LIMIT_FILE], revision="rev", license=DEC_WC, source=V6.WHITECIRCLE_DS)
check("wc: bounded read cannot back an edit", not recs_l and
      any(r["reason"] == "edit_without_base_content" for r in rej_l),
      f"{len(recs_l)} {[r['reason'] for r in rej_l]}")

MISSING_OBS_FILE = w_jsonl([{
    "trajectory_id": "mo", "instance_id": "acme__repo-mo", "repo": "acme/repo",
    "resolved": 1, "exit_status": "submit",
    "trajectory": [
        {"content": "sys", "role": "system"},
        {"content": "Task", "role": "user"},
        {"content": None, "role": "assistant", "tool_calls": [
            {"id": "mo1", "type": "function", "function": {
                "name": "execute_bash", "arguments": {"command": "ls"}}}]},
        {"content": None, "role": "assistant", "tool_calls": [
            {"id": "mo2", "type": "function", "function": {
                "name": "finish", "arguments": {"message": "done"}}}]},
    ],
}], "openhands_missing_obs.jsonl")
recs_mo, rej_mo = V6.adapt_openhands_completion([MISSING_OBS_FILE], revision="rev", license=DEC_OH, source=V6.OPENHANDS_DS)
check("oh: missing non-terminal observation rejected", not recs_mo and
      any(r["reason"] == "missing_observation" for r in rej_mo),
      f"{len(recs_mo)} {[r['reason'] for r in rej_mo]}")

EMPTY_OBS_FILE = w_jsonl([{
    "trajectory_id": "eo", "instance_id": "acme__repo-eo", "repo": "acme/repo",
    "resolved": 1, "exit_status": "submit",
    "trajectory": [
        {"content": "sys", "role": "system"},
        {"content": "Task", "role": "user"},
        {"content": None, "role": "assistant", "tool_calls": [
            {"id": "eo1", "type": "function", "function": {
                "name": "execute_bash", "arguments": {"command": "true"}}}]},
        {"content": "", "role": "tool", "tool_call_id": "eo1"},
        {"content": None, "role": "assistant", "tool_calls": [
            {"id": "eo2", "type": "function", "function": {
                "name": "finish", "arguments": {"message": "done"}}}]},
    ],
}], "openhands_empty_obs.jsonl")
recs_eo, rej_eo = V6.adapt_openhands_completion([EMPTY_OBS_FILE], revision="rev", license=DEC_OH, source=V6.OPENHANDS_DS)
check("oh: empty observation preserved", len(recs_eo) == 1 and
      any(m["role"] == "tool" and m["content"] == "" for m in recs_eo[0]["messages"]),
      f"{len(recs_eo)} {[r['reason'] for r in rej_eo]}")

u1 = V5._record_uid("s", "r", "raw-1", [{"role": "user", "content": "x"}])
u2 = V5._record_uid("s", "r", "raw-1", [{"role": "user", "content": "x"}])
u3 = V5._record_uid("s", "r", "raw-2", [{"role": "user", "content": "x"}])
check("provenance: record_uid deterministic", u1 == u2)
check("provenance: record_uid separates raw units", u1 != u3)
check("provenance: records carry record_uid", all((r.get("meta") or {}).get("record_uid") for r in allrecs))

uid_a = json.loads(json.dumps(wc1))
uid_b = json.loads(json.dumps(wc2))
uid_a["meta"]["record_uid"] = "collision"
uid_b["meta"]["record_uid"] = "collision"
_, rej_uid = V6.dedupe_v6([uid_a, uid_b])
check("dedupe: duplicate record_uid rejected", any(r["reason"] == "duplicate_record_uid" for r in rej_uid),
      str([r["reason"] for r in rej_uid]))

life_broken = json.loads(json.dumps(wc1))
del life_broken["messages"][2]  # drop the read observation
check("lifecycle: missing observation detected",
      any(p.startswith("missing_observation") for p in V6.validate_lifecycle_v6(life_broken)),
      str(V6.validate_lifecycle_v6(life_broken)))

call_err = {"name": "shell_run", "arguments": {"command": "pytest -q"}}
call_fix = {"name": "shell_run", "arguments": {"command": "python -m py_compile a.py"}}
recovery_rec = {"source": V6.OPENHANDS_DS, "messages": [
    {"role": "user", "content": "fix"},
    {"role": "assistant", "content": D.render_tool_calls([call_err]), "tool_calls": [call_err]},
    {"role": "tool", "content": "exit code: 1"},
    {"role": "assistant", "content": "The failure is due to a missing import.",
     "tool_calls": [call_fix]},
    {"role": "tool", "content": "exit code: 0"},
    {"role": "assistant", "content": "Fixed."},
], "meta": {}}
ev = V6.evaluate_recovery_v6(recovery_rec)
check("recovery: error -> diagnosis -> action -> verified",
      ev["error_detected"] and ev["diagnosis_present"] and ev["action_taken"] and ev["verified"],
      str(ev))
code_rec = {"source": V6.OPENHANDS_DS, "messages": [
    {"role": "user", "content": "read"},
    {"role": "assistant", "content": D.render_tool_calls(
        [{"name": "fs_read", "arguments": {"path": "a.py"}}]),
     "tool_calls": [{"name": "fs_read", "arguments": {"path": "a.py"}}]},
    {"role": "tool", "content": "def error(): pass"},
    {"role": "assistant", "content": "Done."},
], "meta": {}}
check("recovery: source code containing 'error' is not an error observation",
      not V6.evaluate_recovery_v6(code_rec)["error_detected"],
      str(V6.evaluate_recovery_v6(code_rec)))
unverified_rec = json.loads(json.dumps(recovery_rec))
unverified_rec["messages"][4]["content"] = "still running"
ev2 = V6.evaluate_recovery_v6(unverified_rec)
check("recovery: action without success signal stays unverified",
      ev2["error_detected"] and ev2["action_taken"] and not ev2["verified"], str(ev2))

# ------------------------------------------------------------------ 11. contamination
contam = V6.bench_contamination_v6(allrecs, BENCH_CASES_FILE)
check("bench: hit on shared prompt", any(c["record"] and c["record"] for c in contam["hits"]) or contam["hits"],
      str(contam["bench_cases"]))
# The whitecircle row 1 user text is "Fix the bug in a.py." which equals S01 user text
check("bench: exact hit found", contam["hits"] != [], str(contam["hits"][:1]))

# ------------------------------------------------------------------ 12. token stats + matrix + manifest
ts = V6.token_stats_v6(records)
check("tokens: records counted", ts["records"] == len(records), str(ts["records"]))
check("tokens: calls counted", ts["calls"] >= 1 and ts["observations"] >= 1)
tm = V6.tool_matrix_v6(cov)
check("matrix: 14 rows", len(tm) == 14 and {r["tool"] for r in tm} == set(names))
man = V6.manifest_v6(train, val, records, cov, [], {"src": 1},
                     {"counts": V6.record_partitions_v6(allrecs[0]) if allrecs else {}},
                     audit, contam, ts, "0" * 64, "0" * 64, "0" * 64, "0" * 64, V6.sampling_plans_v6(), tm)
check("manifest keys", {"schema_version", "corpus_version", "n_train", "n_val", "n_records",
                        "lifecycle_audit", "integrity"} <= set(man.keys()), str(sorted(man.keys())[:6]))
check("manifest: lifecycle explicit_finish>=1", man["lifecycle_audit"]["explicit_finish"] >= 1)
check("manifest: integrity keys", {"corpus_sha256", "train_sha256", "val_sha256", "partitions_sha256"} <= set(man["integrity"].keys()))
check("manifest: plans non-empty", len(man["plans"]) >= 6)

# ------------------------------------------------------------------ 12b. manifest verification
VERIFY_DIR = os.path.join(TMP, "verify_manifest")
os.makedirs(VERIFY_DIR, exist_ok=True)
VERIFY_CORPUS = os.path.join(VERIFY_DIR, "v6_corpus.jsonl")
with open(VERIFY_CORPUS, "w", encoding="utf-8") as fh:
    fh.write(json.dumps(allrecs[0]) + "\n")
verify_manifest = {
    "n_train": 1, "n_val": 0, "n_records": 1,
    "by_source": {allrecs[0]["source"]: 1},
    "artifacts": {
        "v6_corpus.jsonl": {
            "path": "v6_corpus.jsonl",
            "bytes": os.path.getsize(VERIFY_CORPUS),
            "sha256": V6._sha256_file(VERIFY_CORPUS),
            "rows": 1,
        },
    },
}
with open(os.path.join(VERIFY_DIR, "v6_manifest.json"), "w", encoding="utf-8") as fh:
    json.dump(verify_manifest, fh)
check("manifest verify: intact artifact set passes",
      V6.verify_manifest_v6(VERIFY_DIR)["ok"],
      str(V6.verify_manifest_v6(VERIFY_DIR)["errors"]))
with open(VERIFY_CORPUS, "a", encoding="utf-8") as fh:
    fh.write("\n")
verify_errors = V6.verify_manifest_v6(VERIFY_DIR)["errors"]
check("manifest verify: tampered artifact fails",
      any(e.startswith("size_mismatch") or e.startswith("sha256_mismatch")
          for e in verify_errors), str(verify_errors))

# ------------------------------------------------------------------ 13. production builder gates
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import build_corpus_v6 as BUILDER  # noqa: E402

builder_sources = {r["source"]: {"expected_source": r["source"]} for r in allrecs}


def _built(records, finish=0, ask=0):
    return {"train": records, "val": [], "records": records,
            "lifecycle": {"explicit_finish": finish, "explicit_ask_user": ask},
            "rejected": []}


gated = BUILDER.check_build(_built(allrecs), builder_sources)
check("builder gate: missing terminal lifecycle rejected",
      any("lifecycle gate" in e for e in gated), str(gated))
passed = BUILDER.check_build(_built(allrecs, finish=1), builder_sources)
check("builder gate: terminal lifecycle passes",
      not any("lifecycle gate" in e for e in passed), str(passed))
check("builder gate: zero records rejected",
      any("zero records" in e for e in BUILDER.check_build(
          {"train": [], "val": [], "records": [],
           "lifecycle": {"explicit_finish": 1, "explicit_ask_user": 0},
           "rejected": []}, builder_sources)))

dup_raw = json.loads(json.dumps(allrecs))
dup_raw[1]["source"] = dup_raw[0]["source"]
dup_raw[1]["meta"]["raw_id"] = dup_raw[0]["meta"]["raw_id"]
check("builder gate: duplicate source/raw_id rejected",
      any("duplicate source/raw_id" in e for e in BUILDER.check_build(
          _built(dup_raw, finish=1), builder_sources)))

print(f"\nFAILURES: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
