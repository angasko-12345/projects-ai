"""Offline synthetic tests for the Phase 12 adapters and builder (smf_data_v8).

No network, no GPU, no training, no parquet dependency. The parquet readers are
covered by the bounded real-cache build; these tests pin the conversion rules,
the native-finish policy, the split-group identity, and the audit-only A11y
refusal.
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))

import smf_paths  # noqa: E402

paths = smf_paths
paths.configure_local_env()

import smf_data as D  # noqa: E402
import smf_data_v5 as V5  # noqa: E402
import smf_data_v6 as V6  # noqa: E402
import smf_data_v7 as V7  # noqa: E402
import smf_data_v8 as V8  # noqa: E402
import smf_license as LIC  # noqa: E402
import build_corpus_phase12 as B12  # noqa: E402

FAILS = []
TMP = paths.temp_path("test-data-v8")
os.makedirs(TMP, exist_ok=True)


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def w_json(path, obj):
    os.makedirs(os.path.dirname(path) or TMP, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1)
    return path


def w_jsonl(path, rows):
    os.makedirs(os.path.dirname(path) or TMP, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


class FakeTokenizer:
    eos_token_id = 2
    pad_token_id = 0
    vocab_size = 4096

    def __init__(self, chars_per_token=4):
        self.chars_per_token = chars_per_token

    def apply_chat_template(self, messages, tools=None, tokenize=False,
                            add_generation_prompt=False, enable_thinking=None, **kw):
        parts = ["<bos>"]
        if tools is not None:
            parts.append("<tools>" + "|".join(D.tool_name(t) for t in tools) + "</tools>")
        for m in messages:
            parts.append(f"<|{m.get('role')}|>{m.get('content') or ''}</|{m.get('role')}|>")
            for c in m.get("tool_calls") or []:
                parts.append(D.render_tool_calls([c]))
        if add_generation_prompt:
            parts.append("<|assistant|>")
        return "".join(parts)

    def __call__(self, text, add_special_tokens=False):
        n = max(1, (len(text or "") + self.chars_per_token - 1) // self.chars_per_token)
        return {"input_ids": list(range(n))}


TOK = FakeTokenizer(4)


def user(value):
    return {"role": "user", "content": value}


def obs(value):
    return {"role": "tool", "content": value}


def call(name, **args):
    return {"name": name, "arguments": args}


def tool_msg(name, **args):
    c = call(name, **args)
    return {"role": "assistant", "content": D.render_tool_calls([c]), "tool_calls": [c]}


def decision(dataset_id=V8.OPEN_SWE_DS, revision="rev"):
    d = LIC.fixture_decision(dataset_id, revision, declared_license="cc-by-4.0")
    d["dataset_id"] = dataset_id
    d["fixture"] = True
    return d


def record(messages, *, verified=True, dataset_id=V8.OPEN_SWE_DS, raw_id="r1",
           group_id="g1", synthetic=False):
    meta = {
        "raw_id": raw_id,
        "source_line": 1,
        "group_id": group_id,
        "verified_success": verified,
        "synthetic": synthetic,
        "label_source": "observed_native",
        "adapter_version": V8.ADAPTER_VERSION,
    }
    return V5._new_record(V8.OPEN_SWE_DS, "rev", decision(dataset_id), messages,
                          raw_id, V8.SOURCE_SPECS["open_swe"]["source_type"], meta)


# ------------------------------------------------------------------ terminal helpers

def test_terminal_helpers():
    print("\nterminal-bench call mapping")
    st = V6._FileState()
    c, r = V8._terminalbench_call("think", "ls", {}, None, st)
    check("planning is not a tool", c is None and r.startswith("planning_not_canonical"))
    c, r = V8._terminalbench_call("mark_task_complete", "", {}, None, st)
    check("completion is not a finish", c is None and r.startswith("completion_not_used"))
    c, r = V8._terminalbench_call("bash_command", "$12", {}, "out", st)
    check("pointer command rejected", c is None and r == "pointer_command")
    c, r = V8._terminalbench_call("bash_command", ["bash", "-lc", "ls -la"], {}, "out", st)
    check("list command becomes shell_run", c == {"name": "shell_run", "arguments": {"command": "ls -la"}})
    c, r = V8._terminalbench_call("str_replace_editor",
                                  "", {"command": "str_replace", "path": "a.py",
                                       "old_str": "old", "new_str": "new"}, "ok", st)
    check("edit without base content rejected", c is None and r == "edit_without_base_content")


# ------------------------------------------------------------------ pairing + projection

def test_pairing_and_projection():
    print("\npairing and OpenHands-shaped projection")
    msgs = [
        {"role": "user", "content": "fix it"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "execute_bash",
                                                          "arguments": {"command": "ls"}}}]},
        {"role": "tool", "content": "a.py"},
    ]
    paired, n = V8._pair_tool_observations(msgs)
    check("structural pairing repairs one id", n == 1 and paired[2]["tool_call_id"] == "c1")

    derived = os.path.join(TMP, "derived_rows.jsonl")
    w_jsonl(derived, [{
        "trajectory": [
            user("fix it"),
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "c1", "type": "function",
                 "function": {"name": "execute_bash", "arguments": {"command": "ls"}}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "a.py"},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "c2", "type": "function",
                 "function": {"name": "finish", "arguments": {"message": "done"}}}]},
        ],
        "instance_id": "i1", "repo": "r1", "trajectory_id": "t1",
        "exit_status": "submit", "resolved": 1,
    }])
    stats = {}
    records, rejected = V8._run_openhands_adapter(
        derived, revision="rev", license=decision(), source=V8.OPEN_SWE_DS,
        source_type=V8.SOURCE_SPECS["open_swe"]["source_type"],
        selected_lines=[1],
        selected_meta={1: {"instance_id": "i1", "repo": "r1", "trajectory_id": "t1"}},
        stats=stats, verified_success=True, synthetic=True)
    check("one record survives projection", len(records) == 1, f"rejected={rejected[:2]}")
    if records:
        meta = records[0]["meta"]
        check("raw id keeps source identity", meta.get("raw_id") == "i1:t1")
        check("split group uses instance id", meta.get("group_id") == "i1")
        check("synthetic flag is preserved", meta.get("synthetic") is True)
        check("verified success is preserved", meta.get("verified_success") is True)
        examples, _ = V7.window_record_v7(records[0], TOK, finish_policy="native_sft")
        finish = [e for e in examples if e.get("target_transform") == "native_verified"]
        check("native finish becomes a target", len(finish) == 1)
        check("finish is marked verified", bool(finish and finish[0].get("verified_success")))


def test_native_finish_policy():
    print("\nnative finish policy")
    messages = [
        user("fix it"),
        tool_msg("shell_run", command="ls"),
        obs("a.py"),
        tool_msg("finish", summary="done"),
    ]
    ok_rec = record(messages, verified=True)
    ex, rj = V7.window_record_v7(ok_rec, TOK, finish_policy="native_sft")
    finishes = [e for e in ex if e.get("target_transform") == "native_verified"]
    check("verified native finish emitted", len(finishes) == 1, f"rejected={rj[:3]}")
    bad_rec = record(messages, verified=False)
    ex2, rj2 = V7.window_record_v7(bad_rec, TOK, finish_policy="native_sft")
    check("unverified native finish rejected",
          not [e for e in ex2 if e.get("target_transform") == "native_verified"]
          and any(r.get("reason") == "finish_not_verified_success" for r in rj2))


# ------------------------------------------------------------------ split groups + synthetic cap

def test_split_and_cap():
    print("\nsplit-group separation and synthetic cap")
    key = B12._split_group_key({"instance_id": "i1", "task_name": "t1"})
    check("instance id outranks task name", key == "instance_id:i1")
    check("task name is a fallback", B12._split_group_key({"task_name": "t2"}) == "task_name:t2")
    check("repo is the last structural fallback",
          B12._split_group_key({"repo": "r"}) == "repo:r")

    examples = []
    for i in range(6):
        examples.append({"example_uid": f"e{i}", "split_group_uid": "same-group",
                         "dataset_id": V8.OPEN_SWE_DS, "synthetic": False,
                         "prompt_messages": [user(f"task {i}")]})
    train, val = V7.split_v7(examples, seed=7, val_ratio=0.5,
                             group_field="split_group_uid")
    check("one group never crosses splits",
          {e["split_group_uid"] for e in train}.isdisjoint({e["split_group_uid"] for e in val}))

    other = [{"example_uid": f"o{i}", "split_group_uid": f"g{i}",               "dataset_id": V7.OPENHANDS_DS,
              "synthetic": False, "prompt_messages": [user(f"o{i}")]} for i in range(10)]
    syn = [{"example_uid": f"s{i}", "split_group_uid": f"h{i}", "dataset_id": V8.SWE_HERO_DS,
            "synthetic": True, "prompt_messages": [user(f"s{i}")]} for i in range(10)]
    kept, rejected = B12._enforce_synthetic_cap(other + syn, cap=0.14)
    check("synthetic cap is enforced", len(kept) == 11 and len(rejected) == 9,
          f"kept={len(kept)} rejected={len(rejected)}")


# ------------------------------------------------------------------ audit-only A11y

def test_a11y_audit():
    print("\nA11y-CUA audit-only refusal")
    metadata = w_json(os.path.join(TMP, "a11y_meta.json"), {
        "task": {"task_id": "t1", "task_title": "Open a file", "success": True}})
    log = w_json(os.path.join(TMP, "a11y_1.exe.json"), [
        {"event": {"type": "key_press", "key": "ENTER"}},
        {"event": {"type": "key_press", "key": "F6"}},
        {"event": {"type": "click", "x": None, "y": None}},
        {"event": {"type": "type", "text": "hello"}},
    ])
    stats = {}
    records, rejected = V8.adapt_a11y_cua(metadata, [log], revision="rev", license={}, stats=stats)
    check("audit emits no records", records == [] and rejected == [])
    check("key events are counted", stats["event_types"].get("key_press") == 2)
    check("a click without coordinates is not converted", stats["convertible_actions"] == 1)
    try:
        V8.adapt_a11y_cua(metadata, [log], revision="rev", license={}, emit_records=True)
        raised = False
    except V8.AdapterError as exc:
        raised = "a11y_cua_no_faithful_observation" in str(exc)
    check("forced record emission refuses", raised)


# ------------------------------------------------------------------ verifier boundaries

def test_boundaries_and_verify():
    print("\nboundary checks and fail-closed verification")
    dangling = {
        "prompt_messages": [{"role": "system", "content": "s"},
                            {"role": "tool", "content": "orphan"}],
        "target_message": {"role": "assistant", "content": "x", "tool_calls": []},
        "completion_text": "x",
    }
    ok, why = B12._prompt_boundaries_ok(dangling)
    check("dangling observation rejected", not ok and why == "dangling_observation")
    result = B12.verify(os.path.join(TMP, "does-not-exist"))
    check("missing manifest fails closed", result["ok"] is False and result["errors"])


def main():
    test_terminal_helpers()
    test_pairing_and_projection()
    test_native_finish_policy()
    test_split_and_cap()
    test_a11y_audit()
    test_boundaries_and_verify()
    print(f"\n{len(FAILS)} failure(s)")
    if FAILS:
        print("failed: " + ", ".join(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
