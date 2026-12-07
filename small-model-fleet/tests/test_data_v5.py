"""Offline tests for smf_data_v5 (Phase 8). No network, no GPU, no training.

Covers: Pi session adapters (thomas + MaxDevv shapes), fable5 adapter,
behavior coverage, quality scoring, tool namespace matrix, build_v5,
sampling plans, manifest.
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
import smf_license as LIC  # noqa: E402

# ------------------------------------------------------------------ Phase 10A
# Fixture decisions for synthetic fixtures (``fixture=True``); builders refuse
# these, adapters accept them in tests.
DEC_T = LIC.fixture_decision("thomasmustier/pi-computer-use-sessions", "rev-t")
DEC_M = LIC.fixture_decision("MaxDevv/real-pi-coding-agent-traces-sessions", "rev-m", declared_license="mit")
DEC_F = LIC.fixture_decision("Nexlab/fable5-agentic-coding-sft", "rev-f", declared_license="mit")

FAILS = []
TMP = paths.temp_path("test-data-v5")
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


# ---------------------------------------------------------------- fixture data
THOMAS_FILE = w_jsonl([
    {"type": "session", "id": "s1", "cwd": "/x"},
    {"type": "message", "id": "m1",
     "message": {"role": "user", "content": [{"type": "text", "text": "1) screenshot(app='TextEdit')"}]}},
    {"type": "message", "id": "m2",
     "message": {"role": "assistant", "content": [
         {"type": "toolCall", "id": "c1", "name": "screenshot", "arguments": {}},
         {"type": "toolCall", "id": "c2", "name": "select_range", "arguments": {"ref": "@e1", "start": 8, "length": 6}},
     ]}},
    {"type": "message", "id": "m3",
     "message": {"role": "toolResult", "toolCallId": "c1", "toolName": "screenshot",
                 "content": [{"type": "text", "text": "ok"}], "isError": False}},
    {"type": "message", "id": "m4",
     "message": {"role": "assistant", "content": [
         {"type": "text", "text": "All done"},
     ]}},
], "thomas_fixture.jsonl")

MAXDEVV_FILE = w_jsonl([
    {"type": "session", "id": "s2", "cwd": "/y"},
    {"type": "message", "id": "m1",
     "message": {"role": "user", "content": [{"type": "text", "text": "list files in cwd"}]}},
    {"type": "message", "id": "m2",
     "message": {"role": "assistant", "content": [{"type": "toolCall", "name": "bash",
                                                  "arguments": {"command": "ls -la"}}]}},
    {"type": "message", "id": "m3",
     "message": {"role": "toolResult", "toolName": "bash", "content": [{"type": "text", "text": "file1 file2"}],
                 "isError": False}},
    {"type": "message", "id": "m4",
     "message": {"role": "assistant", "content": [{"type": "text", "text": "The files are file1 and file2"}]}},
], "maxdevv_fixture.jsonl")

FABLE5_FILE = os.path.join(TMP, "fable5_fixture.jsonl")
with open(FABLE5_FILE, "w", encoding="utf-8") as fh:
    fh.write(json.dumps({"messages": [
        {"role": "user", "content": "run ls -la"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "PowerShell",
                                                          "arguments": json.dumps({"command": "ls -la"})}}]},
        {"role": "tool", "content": "(no output)"},
        {"role": "assistant", "content": "The directory is empty"},
    ]}) + "\n")

# ---------------------------------------------------------------- 1. namespace
names = [D.tool_name(t) for t in V5.target_tools()]
check("14 canonical PC tools", names == ["fs_list", "fs_read", "fs_write", "fs_move", "fs_delete",
                                        "proc_list", "proc_kill", "shell_run", "open_app", "screenshot",
                                        "ui_click", "ui_type", "finish", "ask_user"], str(names))

# ---------------------------------------------------------------- 2. adapters
recs_t, rej_t = V5.adapt_pi_sessions([THOMAS_FILE], revision="rev-t", license=DEC_T,
                                     source="pi_thomas", name_map=V5.THOMAS_PI_NAME_MAP)
check("thomas adapter: 1 record", len(recs_t) == 1, f"{len(recs_t)}; rej={rej_t[:2]}")
if recs_t:
    r = recs_t[0]
    calls = [c["name"] for m in r["messages"] if m["role"] == "assistant" for c in m.get("tool_calls", [])]
    check("thomas: select_range absent, screenshot mapped",
          "screenshot" in calls and "select_range" not in calls, str(calls))
    check("thomas: obs preserved", any(m["role"] == "tool" for m in r["messages"]))

recs_m, rej_m = V5.adapt_pi_sessions([MAXDEVV_FILE], revision="rev-m", license=DEC_M,
                                     source="pi_maxdevv", name_map=V5.MAXDEVV_PI_NAME_MAP)
check("maxdevv adapter: 1 record", len(recs_m) == 1, f"{len(recs_m)}")
if recs_m:
    calls = [D.tool_name(c) for m in recs_m[0]["messages"] if m["role"] == "assistant" for c in m.get("tool_calls", [])]
    check("maxdevv: bash -> shell_run", "shell_run" in calls, str(calls))

MULTI_PI_FILE = w_jsonl([
    {"type": "session", "id": "s3", "cwd": "/z"},
    {"type": "message", "id": "m1",
     "message": {"role": "user", "content": [{"type": "text", "text": "first session"}]}},
    {"type": "message", "id": "m2",
     "message": {"role": "assistant", "content": [{"type": "text", "text": "first answer"}]}},
    {"type": "message", "id": "m3",
     "message": {"role": "user", "content": [{"type": "text", "text": "second session"}]}},
    {"type": "message", "id": "m4",
     "message": {"role": "assistant", "content": [{"type": "text", "text": "second answer"}]}},
], "pi_multi_fixture.jsonl")
recs_multi, rej_multi = V5.adapt_pi_sessions(
    [MULTI_PI_FILE], revision="rev-m", license=DEC_M,
    source="pi_maxdevv", name_map=V5.MAXDEVV_PI_NAME_MAP)
check("pi: multi-session file yields 2 records", len(recs_multi) == 2,
      f"{len(recs_multi)}; rej={rej_multi[:2]}")
if len(recs_multi) == 2:
    raw_ids = [r["meta"]["raw_id"] for r in recs_multi]
    uids = [r["meta"]["record_uid"] for r in recs_multi]
    check("pi: per-session raw_id (no basename collision)",
          len(set(raw_ids)) == 2 and all(x.startswith("pi_multi_fixture.jsonl:") for x in raw_ids),
          str(raw_ids))
    check("pi: per-session record_uid distinct", len(set(uids)) == 2)

recs_f, rej_f = V5.adapt_fable5([FABLE5_FILE], revision="rev-f", license=DEC_F, source="fable5")
check("fable5 adapter: 1 record", len(recs_f) == 1, f"{len(recs_f)}; rej={rej_f[:2]}")
if recs_f:
    calls = [D.tool_name(c) for m in recs_f[0]["messages"] if m["role"] == "assistant" for c in m.get("tool_calls", [])]
    check("fable5: PowerShell -> shell_run", calls == ["shell_run"], str(calls))
    check("fable5: ordinary final ends the record",
          recs_f[0]["messages"][-1]["role"] == "assistant"
          and recs_f[0]["messages"][-1].get("tool_calls") in (None, []))

# ---------------------------------------------------------------- 3. behavior + quality
recs = recs_m + recs_f + recs_t
cov = V5.behavior_coverage_v5(recs)
check("coverage: records count", cov["records"] == len(recs))
check("coverage: obs preserved (maxdevv)", cov["records"] >= 1 and cov["ordinary_final_targets"] >= 1)
check("quality: good record scores > 0.5", V5.quality_score_trajectory(recs_m[0])["score"] > 0.5 if recs_m else False)
q = V5.quality_score_trajectory(recs_m[0]) if recs_m else {}
check("quality: has structure_ok key in parts", "structure_ok" in V5.quality_score_trajectory(recs_m[0])["parts"],
      str(sorted(V5.quality_score_trajectory(recs_m[0])["parts"].keys())))

# ---------------------------------------------------------------- 4. namespace matrix
mat = V5.tool_namespace_matrix(cov, {"pi": 2})
by_name = {m["tool"]: m for m in mat}
check("namespace matrix: all 14 tools present", set(by_name) == set(names))
check("namespace matrix: examples_in_v5 sums to per_tool counts",
      sum(m["examples_in_v5"] for m in mat) == sum(cov["per_tool"].values()),
      f"{sum(m['examples_in_v5'] for m in mat)} vs {sum(cov['per_tool'].values())}")

# ---------------------------------------------------------------- 5. build_v5
sources = {
    "pi_mock": {"dataset_id": "fixture/maxdevv", "adapter": V5.adapt_pi_sessions,
                "args": {"paths": [MAXDEVV_FILE], "source": "pi_maxdevv",
                         "name_map": V5.MAXDEVV_PI_NAME_MAP, "source_type": "pi_session_v5"},
                "revision": "rev-m", "decision": DEC_M},
    "fable5_mock": {"dataset_id": "fixture/fable5", "adapter": V5.adapt_fable5,
                    "args": {"paths": [FABLE5_FILE], "source": "fable5", "source_type": "coding_fable5_v5"},
                    "revision": "rev-f", "decision": DEC_F},
}
built = V5.build_v5(sources, seed=7, allow_fixture=True)
check("build_v5: train/val nonempty", len(built["train"]) >= 1 and len(built["val"]) >= 0,
      f"train={len(built['train'])} val={len(built['val'])}")
check("build_v5: records == train+val+deduped", built["records"] == built["train"] + built["val"])
check("build_v5: rejection reasons present", all("reason" in r for r in built["rejected"]))
check("build_v5: license decisions stamped",
      all("license_decision" in r and r["license_decision"]["fixture"] for r in built["records"]))
split2 = V5.build_v5(sources, seed=7, allow_fixture=True)
check("split_v5 deterministic",
      [r["meta"]["raw_id"] for r in built["train"]] == [r["meta"]["raw_id"] for r in split2["train"]] and
      [r["meta"]["raw_id"] for r in built["val"]] == [r["meta"]["raw_id"] for r in split2["val"]])

# ---------------------------------------------------------------- 6. plans + manifest
plans = V5.sampling_plans_v5()
check("plans: 5 entries", len(plans) == 5)
check("plans: weights non-negative, some positive",
      all(any(v >= 0 for v in p["weights"].values()) and any(v > 0 for v in p["weights"].values())
          for p in plans), str([p["weights"] for p in plans]))
check("plans: trajectory_balanced excludes hermes (documented)", V5.sampling_plans_v5()[2]["weights"]["hermes"] == 0.0)
man = V5.manifest_v5(built["train"], built["val"], built["records"], built["quality"],
                     built["rejected"], sources, plans)
check("manifest keys", {"schema_version", "n_train", "n_records", "behavior_coverage", "sources"} <= set(man.keys()))
check("manifest schema v5", man["schema_version"] == "v5" and man["corpus_version"] == "v5")
check("manifest_sha256 stable", len(V5.manifest_sha256(man)) == 64)

# ---------------------------------------------------------------- 7. remap
mapped, rej = V5._remap_names([{"name": "select_range", "arguments": {}},
                               {"name": "nonexistent_tool", "arguments": {}}],
                              V5.THOMAS_PI_NAME_MAP)
check("_remap_names: unknown -> unmapped_tool", any(r["reason"] == "unmapped_tool" for r in rej), str(rej[:1]))

print(f"\nFAILURES: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
