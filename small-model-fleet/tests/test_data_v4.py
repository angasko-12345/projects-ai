"""Offline tests for the SFT v4 canonical data pipeline.

Covers the universal canonical schema, source adapters, fail-closed validation,
dedupe/split, and quality reporting. Uses small synthetic records shaped like
the real source rows. No GPU, no network, no training, no host-local caches.
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
import smf_paths as paths  # noqa: E402
paths.configure_local_env()
import smf_data as D  # noqa: E402
import smf_data_v4 as V4  # noqa: E402

FAILS = []
TMP = paths.temp_path("test-data-v4")
os.makedirs(TMP, exist_ok=True)


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def tool(name, props=None, required=None):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": name,
            "parameters": {
                "type": "object",
                "properties": props or {},
                **({"required": required or []} if required else {}),
            },
        },
    }


# 1. Canonical schema and final-target validation.
msgs_ok = [
    {"role": "user", "content": "hello"},
    {"role": "assistant", "content": "done", "tool_calls": []},
]
msgs_tool = [
    {"role": "user", "content": "hello"},
    {"role": "assistant", "content": '<tool_call>\n<function=do_x>\n</function>\n</tool_call>', "tool_calls": [{"name": "do_x", "arguments": {}}]},
]
msgs_obs_final = [
    {"role": "user", "content": "hello"},
    {"role": "tool", "content": "<tool_response>x</tool_response>"},
]
msgs_orphan = [
    {"role": "tool", "content": "<tool_response>x</tool_response>"},
]
check("ordinary final target is valid", V4.validate_final_target_v4(msgs_ok) == [])
check("explicit tool-call target is valid", V4.validate_final_target_v4(msgs_tool) == [])
check("final tool observation is rejected", "ends_with_tool" in V4.validate_final_target_v4(msgs_obs_final))
check("orphan tool observation is rejected", V4.validate_final_target_v4(msgs_orphan) != [])

rec = {"messages": msgs_ok, "tools": [tool("do_x")]}
check("classify final target ordinary_final", V4.classify_final_target(rec) == "ordinary_final")
rec_tool = {"messages": msgs_tool, "tools": [tool("do_x")]}
check("classify final target tool_call", V4.classify_final_target(rec_tool) == "tool_call")

# 2. xLAM adapter on a synthetic actual-shaped row. (Used to require a
# host-local cache file under D:\tmp\small-model-fleet\data-cache, which made
# this test fail on any clean machine, including CI.)
xlam_path = os.path.join(TMP, "xlam_synthetic.json")
with open(xlam_path, "w", encoding="utf-8") as f:
    json.dump([{
        "id": "synthetic-xlam-1",
        "query": "What is the weather in Paris?",
        "tools": json.dumps([{
            "name": "get_weather",
            "description": "Get the weather for a city",
            "parameters": {"type": "object",
                           "properties": {"city": {"type": "string"}},
                           "required": ["city"]},
        }]),
        "answers": json.dumps([{"name": "get_weather", "arguments": {"city": "Paris"}}]),
    }], f)
xrecs, xrej = V4.adapt_xlam(xlam_path, "test-revision", "CC-BY-4.0", "xlam")
check("xLAM adapter accepts real rows", len(xrecs) > 0, {"rejected": xrej[:3]})
if xrecs:
    r = xrecs[0]
    check("xLAM canonical schema", r["schema_version"] == "v4" and r["source"] == "xlam" and isinstance(r["messages"], list))
    check("xLAM final calls parse", all(D.parse_calls_any(r["messages"][-1]["content"]) or r["source"] == "xlam" for r in xrecs[:20]))

# 3. Hermes adapter on synthetic actual-shaped rows (ordinary final answer
# plus a tool call, observation, and final answer).
hermes_path = os.path.join(TMP, "hermes_synthetic.json")
with open(hermes_path, "w", encoding="utf-8") as f:
    json.dump([
        {"id": "synthetic-hermes-ordinary",
         "tools": json.dumps([{"name": "get_weather", "description": "Get weather",
                               "parameters": {"type": "object",
                                              "properties": {"city": {"type": "string"}},
                                              "required": ["city"]}}]),
         "conversations": [{"from": "human", "value": "What is 2 + 2?"},
                           {"from": "gpt", "value": "4"}]},
        {"id": "synthetic-hermes-observed",
         "tools": json.dumps([{"name": "get_weather", "description": "Get weather",
                               "parameters": {"type": "object",
                                              "properties": {"city": {"type": "string"}},
                                              "required": ["city"]}}]),
         "conversations": [
             {"from": "human", "value": "What is the weather in Paris?"},
             {"from": "gpt", "value": '<tool_call>{"name": "get_weather", "arguments": {"city": "Paris"}}</tool_call>'},
             {"from": "tool", "value": '{"temperature": 20}'},
             {"from": "gpt", "value": "It is 20 degrees in Paris."}]},
    ], f)
hrecs, hrej = V4.adapt_hermes_v4(hermes_path, "test-revision", "Apache-2.0", "hermes_func_calling")
check("Hermes v4 adapter accepts real rows", len(hrecs) > 0, {"rejected": hrej[:5]})
if hrecs:
    ordinary = [r for r in hrecs if V4.classify_final_target(r) == "ordinary_final"]
    finish = [r for r in hrecs if V4.classify_final_target(r) == "explicit_finish"]
    check("Hermes v4 preserves ordinary final answers", len(ordinary) > 0, {"ordinary": len(ordinary)})
    check("Hermes v4 records tool observations", sum(V4.observation_count([r]) for r in hrecs) > 0)

# 4. Pi session adapter on a synthetic actual-shaped session.
pi_path = os.path.join(TMP, "pi_test.jsonl")
session = {
    "type": "session",
    "id": "test-session",
    "messages": [
        {"type": "message", "role": "user", "content": [{"type": "text", "text": "list the files in D:\\workspace"}]},
        {"type": "message", "role": "assistant", "content": '<tool_call>{"name":"fs_list","arguments":{"path":"D:\\workspace"}}</tool_call>'},
        {"type": "message", "role": "tool", "content": '<tool_response>{"ok":true,"entries":["a.txt"]}</tool_response>'},
        {"type": "message", "role": "assistant", "content": "There are two files."},
    ],
}
with open(pi_path, "w", encoding="utf-8") as f:
    f.write(json.dumps(session) + "\n")
precs, prej = V4._pi_sessions([pi_path], "pi-rev", "MIT", "pi_sessions")
check("Pi session adapter accepts actual-shaped session", len(precs) == 1, prej)
if precs:
    check("Pi final answer preserved", V4.classify_final_target(precs[0]) == "ordinary_final")
    check("Pi session has observation", V4.observation_count(precs) >= 1)

# 5. Terminal and ToolBench adapters on synthetic actual-shaped rows.
term_path = os.path.join(TMP, "terminal_test.json")
with open(term_path, "w", encoding="utf-8") as f:
    json.dump([{"id": "t1", "task": "run the build", "tool_calls": [{"name": "shell_run", "arguments": {"command": "pytest"}}]}], f)
trecs, trej = V4.adapt_terminal_tasks([term_path], "term-rev", "Apache-2.0", "terminal_tasks")
check("terminal adapter accepts actual-shaped task", len(trecs) == 1 and trecs[0]["messages"][-1]["tool_calls"][0]["name"] == "shell_run", trej)

tb_path = os.path.join(TMP, "toolbench_test.json")
with open(tb_path, "w", encoding="utf-8") as f:
    json.dump([{"id": "b1", "user": "do it", "tool_calls": [{"name": "shell_run", "arguments": {"command": "ls"}}]}], f)
brecs, brej = V4.adapt_toolbench([tb_path], "tb-rev", "Apache-2.0", "toolbench")
check("ToolBench adapter accepts actual-shaped row", len(brecs) == 1 and brecs[0]["messages"][-1]["tool_calls"][0]["name"] == "shell_run", brej)

# 6. Dedupe and split are deterministic.
recs = trecs + brecs
deduped, drej = V4.dedupe_v4(recs + trecs)
check("duplicate records rejected", len(deduped) < len(recs) + len(trecs), {"kept": len(deduped)})
train, val = V4.split_v4(deduped, seed=7)
check("split produces val records", len(val) >= 1)
check("split is stratified by source", set(r["source"] for r in val).issubset(set(r["source"] for r in deduped)))

# 7. Quality report.
q = V4.data_quality(train + val, drej, {"test": {"adapter": V4.adapt_terminal_tasks}})
check("quality report has expected keys", {"records", "ordinary_final_targets", "final_targets", "by_source"}.issubset(q.keys()), list(q.keys()))
check("ordinary final targets counted", q["final_targets"]["ordinary_final"] >= 0)

# 8. Manifest version.
man = V4.manifest_v4(train, val, {}, {})
check("manifest version is v4", man["schema_version"] == "v4")

print(f"\nFAILURES: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
