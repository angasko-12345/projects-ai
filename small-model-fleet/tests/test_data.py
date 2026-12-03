"""Offline regression tests for dataset preparation.

Covers the defects found in the readiness audit: the flat xLAM tool shape, the
leakage gate, and conversations whose final turn is a tool observation. No
model, no network, no torch: the real Hub files are not touched here, one real
xLAM row is embedded as a fixture and the rest is synthetic.
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

import smf_paths as paths  # noqa: E402

paths.configure_local_env()

import smf_data as D  # noqa: E402

TMP = paths.temp_path("test-data")
os.makedirs(TMP, exist_ok=True)
FAILS = []


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def write_json(name, payload):
    path = os.path.join(TMP, name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f)
    return path


# Row 0 of lockon/xlam-function-calling-60k, fetched from the Hub on 2026-11-18.
# The tools field is flat and its parameters are a property map, not JSON Schema.
REAL_FLAT_ROW = {
    "id": 0,
    "query": "Where can I find live giveaways for beta access and games?",
    "answers": json.dumps([
        {"name": "live_giveaways_by_type", "arguments": {"type": "beta"}},
        {"name": "live_giveaways_by_type", "arguments": {"type": "game"}},
    ]),
    "tools": json.dumps([{
        "name": "live_giveaways_by_type",
        "description": "Retrieve live giveaways from the GamerPower API based on the specified type.",
        "parameters": {
            "type": {"description": "The type of giveaways to retrieve (e.g., game, loot, beta).", "type": "str", "default": "game"}
        },
    }]),
}

WRAPPED_TOOLS = [{
    "type": "function",
    "function": {
        "name": "live_giveaways_by_type",
        "description": "Retrieve live giveaways from the GamerPower API based on the specified type.",
        "parameters": {
            "type": "object",
            "properties": {"type": {"type": "string", "description": "The type of giveaways to retrieve."}},
            "required": ["type"],
        },
    },
}]

print("== tool canonicalisation ==")
flat = json.loads(REAL_FLAT_ROW["tools"])
canon = D.canonicalise_tools(flat)
check("one flat tool becomes one wrapped tool", len(canon) == 1 and canon[0]["type"] == "function")
fn = canon[0]["function"]
check("name and description survive", fn["name"] == "live_giveaways_by_type" and fn["description"].startswith("Retrieve"))
check("flat parameters become an object schema", fn["parameters"]["type"] == "object" and "properties" in fn["parameters"])
check("str alias becomes string", fn["parameters"]["properties"]["type"]["type"] == "string")
check("default makes a property optional", "required" not in fn["parameters"])
check("default value is not copied into the schema", "default" not in fn["parameters"]["properties"]["type"])

already = D.canonicalise_tools(WRAPPED_TOOLS)
check("already-wrapped tools are unchanged", already == WRAPPED_TOOLS, already)

required = D.canonicalise_tools([{
    "name": "f", "description": "d",
    "parameters": {"city": {"type": "str", "description": "c"}, "n": {"type": "int", "default": 1}},
}])
check("properties without a default are required", required[0]["function"]["parameters"]["required"] == ["city"], required)

dupes = D.canonicalise_tools(flat + [{"name": "live_giveaways_by_type", "description": "second"}])
check("duplicate tool names are removed", len(dupes) == 1)
check("malformed tool entries are dropped", D.canonicalise_tools([None, 3, {"description": "no name"}]) == [])

print("== xLAM normalisation ==")
path = write_json("xlam.json", [REAL_FLAT_ROW])
recs, stats = D.normalise_xlam(path)
check("real flat row normalises without KeyError", len(recs) == 1, stats)
rec = recs[0]
check("finish and ask_user are appended", len(rec["tools"]) == 3 and D.tool_name(rec["tools"][-1]) == "ask_user")
check("target is the final assistant turn", rec["messages"][-1]["role"] == "assistant")
check("target contains LFM3 tool-call XML", "<function=live_giveaways_by_type>" in rec["messages"][-1]["content"])
by_name = D.tools_by_name(rec["tools"])
check("valid call passes validation", D.validate_call(by_name, {"name": "live_giveaways_by_type", "arguments": {"type": "beta"}}) == [])
check("wrong argument type is rejected", D.validate_call(
    by_name, {"name": "live_giveaways_by_type", "arguments": {"type": 5}}) == ["bad type type"])
check("unknown tool is rejected", D.validate_call(by_name, {"name": "nope", "arguments": {}}) == ["unknown tool nope"])

bad_row = dict(REAL_FLAT_ROW, answers=json.dumps([{"name": "live_giveaways_by_type", "arguments": {"type": 5}}]))
bad_path = write_json("xlam_bad.json", [bad_row])
bad_recs, bad_stats = D.normalise_xlam(bad_path)
check("row with an invalid call is dropped", not bad_recs and bad_stats["dropped_invalid_args"] == 1, bad_stats)

wrapped_row = dict(REAL_FLAT_ROW, tools=json.dumps(WRAPPED_TOOLS))
wrapped_path = write_json("xlam_wrapped.json", [wrapped_row])
wrapped_recs, _ = D.normalise_xlam(wrapped_path)
check("already-wrapped xLAM row also normalises", len(wrapped_recs) == 1)

print("== conversation integrity ==")
call = {"role": "assistant", "content": D.render_tool_call("read_file", {"path": "D:/workspace/a.txt"})}
finish = {"role": "assistant", "content": D.render_tool_call("finish", {"summary": "done"})}
valid = [{"role": "user", "content": "read a"}, call, {"role": "tool", "content": "ok"},
         {"role": "user", "content": "now finish"}, finish]
check("multi-interaction assistant-final conversation is valid", D.validate_conversation(valid) == [])
check("tool-final conversation is rejected", D.validate_conversation([{"role": "user", "content": "x"}, call, {"role": "tool", "content": "ok"}]) == ["ends_with_tool"])
check("empty conversation is rejected", D.validate_conversation([]) == ["empty"])
check("conversation starting with a tool is rejected", D.validate_conversation([{"role": "tool", "content": "x"}, finish]) == ["first_not_user"])
check("orphan tool observation is rejected", D.validate_conversation([{"role": "user", "content": "x"}, {"role": "tool", "content": "ok"}, finish]) == ["orphan_tool"])
check("plain-text target is rejected", D.validate_conversation([{"role": "user", "content": "x"}, {"role": "assistant", "content": "done"}]) == ["target_without_call"])
check("empty target is rejected", D.validate_conversation([{"role": "user", "content": "x"}, {"role": "assistant", "content": "  "}]) == ["empty_target"])

TOOLS = [{"name": "read_file", "description": "read", "parameters": {"path": {"type": "str"}}}]
HERMES_BASE = {
    "id": "h",
    "tools": json.dumps(TOOLS),
    "category": "test",
    "subcategory": "test",
    "task": "test",
}


def hermes(conversations):
    return write_json("hermes.json", [dict(HERMES_BASE, conversations=conversations)])


valid_conv = [
    {"from": "system", "value": "ignored"},
    {"from": "human", "value": "read D:/workspace/a.txt"},
    {"from": "gpt", "value": '<tool_call>\n{"name": "read_file", "arguments": {"path": "D:/workspace/a.txt"}}\n</tool_call>'},
    {"from": "tool", "value": "contents"},
    {"from": "gpt", "value": "The file says hello."},
]
hrecs, hstats = D.normalise_hermes(hermes(valid_conv))
check("assistant-final Hermes row is kept", len(hrecs) == 1, hstats)
check("closing text becomes a finish call", "<function=finish>" in hrecs[0]["messages"][-1]["content"])

tool_final = valid_conv[:-1]
hrecs, hstats = D.normalise_hermes(hermes(tool_final))
check("tool-final Hermes row is rejected", not hrecs and hstats["dropped_ends_with_tool"] == 1, hstats)

hrecs, hstats = D.normalise_hermes(hermes([]))
check("empty Hermes conversation is rejected", not hrecs and hstats["dropped_shape"] == 1, hstats)

malformed = [{"from": "tool", "value": "orphan"}, {"from": "gpt", "value": "done"}]
hrecs, hstats = D.normalise_hermes(hermes(malformed))
check("malformed Hermes sequence is rejected", not hrecs and hstats["dropped_shape"] == 1, hstats)

no_assistant = [{"from": "human", "value": "hello"}]
hrecs, hstats = D.normalise_hermes(hermes(no_assistant))
check("conversation without an assistant is rejected", not hrecs and hstats["dropped_no_assistant"] == 1, hstats)

plain = [{"from": "human", "value": "hello"}, {"from": "gpt", "value": "I cannot help with that."}]
hrecs, hstats = D.normalise_hermes(hermes(plain))
check("plain-text Hermes answer is rejected as a target", not hrecs and hstats["dropped_target_without_call"] == 1, hstats)

multi = [
    {"from": "human", "value": "read two files"},
    {"from": "gpt", "value": '<tool_call>\n{"name": "read_file", "arguments": {"path": "D:/workspace/a.txt"}}\n</tool_call>'},
    {"from": "tool", "value": "A"},
    {"from": "gpt", "value": '<tool_call>\n{"name": "read_file", "arguments": {"path": "D:/workspace/b.txt"}}\n</tool_call>'},
    {"from": "tool", "value": "B"},
    {"from": "gpt", "value": "Both files were read."},
]
hrecs, _ = D.normalise_hermes(hermes(multi))
check("multiple tool interactions are kept", len(hrecs) == 1 and hrecs[0]["meta"]["n_observations"] == 2)

print("== dataset split and manifest ==")
two_path = write_json("xlam_two.json", [
    REAL_FLAT_ROW,
    dict(REAL_FLAT_ROW, id=1, query="Show me the current game giveaways instead."),
])
train, val, prep = D.build_dataset({"xlam": two_path}, xlam_limit=10, seed=13)
check("build_dataset returns clean records", len(train) == 1 and len(val) == 1, (len(train), len(val), prep))
man = D.manifest(train, val, prep, D.source_meta(), seed=13)
check("manifest records the actual seed", man["seed"] == 13, man["seed"])
check("manifest hashes the whole record", len(man["split_hash_train"]) == 64 and "assistant" in man["hash_algorithm"])
check("manifest records a revision for each source", all(v.get("revision_requested") for v in man["sources"].values()))
check("manifest counts source rows", man["prep_stats"]["xlam"]["source_rows"] == 2)
changed = json.loads(json.dumps(train[0]))
changed["messages"][-1]["content"] += " "
check("changing the assistant target changes the split hash",
      D.record_hash(changed) != D.record_hash(train[0]))

print("== target guards in tokenisation ==")
bad_rec = {"source": "x", "tools": [], "messages": [{"role": "user", "content": "x"}, {"role": "tool", "content": "obs"}]}
check("tool-final record cannot be tokenised", D.to_prompt_completion(bad_rec, object()) == (None, "target_not_assistant"))
empty_rec = {"source": "x", "tools": [], "messages": [{"role": "user", "content": "x"}, {"role": "assistant", "content": ""}]}
check("empty target cannot be tokenised", D.to_prompt_completion(empty_rec, object()) == (None, "empty_target"))

print("== leakage gate ==")
BENCH = os.path.join(TMP, "bench")
os.makedirs(os.path.join(BENCH, "bench", "planner"), exist_ok=True)
os.makedirs(os.path.join(BENCH, "bench", "specialist"), exist_ok=True)
LEAK_TEXT = "summarise the quarterly revenue spreadsheet for the north region"
with open(os.path.join(BENCH, "bench", "planner", "cases.json"), "w", encoding="utf-8") as f:
    json.dump({"suite": "planner", "version": "test", "cases": [{"id": "P1", "input": LEAK_TEXT, "expect": {}}]}, f)
with open(os.path.join(BENCH, "bench", "specialist", "cases.json"), "w", encoding="utf-8") as f:
    json.dump({"suite": "specialist", "version": "test", "cases": []}, f)

clean_rec = {"source": "x", "tools": [D.FINISH_TOOL], "messages": [
    {"role": "system", "content": D.TRAIN_SYSTEM_PROMPT},
    {"role": "user", "content": "rename the local draft folder to archive"},
    {"role": "assistant", "content": D.render_tool_call("finish", {"summary": "renamed"})},
]}
dirty_rec = json.loads(json.dumps(clean_rec))
dirty_rec["messages"][1]["content"] = LEAK_TEXT

clean = D.check_bench_overlap([clean_rec], bench_root=BENCH)
check("clean dataset passes", clean["ok"] and clean["n_over_threshold"] == 0, clean)
check("clean dataset is accepted by the gate", D.assert_no_leakage(clean) is clean)

leaky = D.check_bench_overlap([clean_rec, dirty_rec], bench_root=BENCH)
check("known-positive overlap is found", leaky["n_over_threshold"] >= 1, leaky)
try:
    D.assert_no_leakage(leaky)
    check("leaking dataset is refused", False)
except D.LeakageError:
    check("leaking dataset is refused", True)

assistant_leak = json.loads(json.dumps(clean_rec))
assistant_leak["messages"][1]["content"] = "rename the local draft folder"
assistant_leak["messages"][-1]["content"] = LEAK_TEXT + "\n" + D.render_tool_call("finish", {"summary": "x"})
found = D.check_bench_overlap([assistant_leak], bench_root=BENCH)
check("assistant targets are inspected too", found["n_over_threshold"] >= 1 and found["findings"][0]["role"] == "assistant", found)

missing = D.check_bench_overlap([clean_rec], bench_root=os.path.join(TMP, "does-not-exist"))
check("missing bench root is an error, not a pass", missing["error"].startswith("bench_root_missing"))
try:
    D.assert_no_leakage(missing)
    check("missing bench root blocks training", False)
except D.LeakageError:
    check("missing bench root blocks training", True)

empty_root = os.path.join(TMP, "empty-bench")
os.makedirs(empty_root, exist_ok=True)
empty = D.check_bench_overlap([clean_rec], bench_root=empty_root)
check("empty bench root is an error, not a pass", empty["error"].startswith("bench_empty"))
for bad in ({}, {"ok": True}, {"ok": True, "error": None, "n_over_threshold": "0", "threshold": 0.6,
             "bench_prompts_checked": 1, "findings": []}):
    try:
        D.assert_no_leakage(bad)
        check(f"malformed leakage result is refused: {bad!r}", False)
    except D.LeakageError:
        check(f"malformed leakage result is refused: {type(bad).__name__}", True)

print(f"\nFAILURES: {len(FAILS)}")
paths.safe_rmtree(TMP)
sys.exit(1 if FAILS else 0)
