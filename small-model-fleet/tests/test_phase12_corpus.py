"""Phase 12 regression tests for the approved-source corpus rebuild.

Offline only. Covers the properties the rebuilt corpus must hold:

- every emitted record declares the canonical 14-tool interface;
- no tool call carries unknown argument keys or malformed arguments;
- a failed execution is never emitted as a successful completion;
- per-source accounting closes (raw = malformed + filtered + rejected + accepted);
- the manifest's per-source counts equal the corpus's own source counter;
- quarantined sources cannot enter a build.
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
import smf_license as LIC  # noqa: E402
import build_corpus_v6 as BUILDER  # noqa: E402

TMP = paths.temp_path("test-phase12-corpus")
os.makedirs(TMP, exist_ok=True)

FAILS = []


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name +
          (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def w_jsonl(lines, name):
    path = os.path.join(TMP, name)
    with open(path, "w", encoding="utf-8") as fh:
        for line in lines:
            fh.write(json.dumps(line) + "\n")
    return path


DEC_OH = LIC.fixture_decision(V6.OPENHANDS_DS, "rev", declared_license="cc-by-4.0")
DEC_WC = LIC.fixture_decision(V6.WHITECIRCLE_DS, "rev", declared_license="cc-by-4.0")
DEC_CODEX = LIC.fixture_decision(V6.CODEX_DS, "rev", declared_license="mit")
DEC_PI = LIC.fixture_decision("thomasmustier/pi-computer-use-sessions", "rev",
                              declared_license="mit")

CANONICAL = V6.canonical_tool_names()


def oh_row(exit_status="submit", trajectory=None, resolved=1, instance="acme__repo-1"):
    return {
        "trajectory_id": instance, "instance_id": instance, "repo": "acme/repo",
        "resolved": resolved, "exit_status": exit_status,
        "trajectory": trajectory or [],
    }


def oh_bash(call_id, command):
    return {"content": None, "role": "assistant", "tool_calls": [
        {"id": call_id, "type": "function",
         "function": {"name": "execute_bash", "arguments": {"command": command}}}]}


def oh_obs(call_id, content):
    return {"content": content, "role": "tool", "tool_call_id": call_id,
            "name": "execute_bash"}


def oh_finish(call_id, message):
    return {"content": None, "role": "assistant", "tool_calls": [
        {"id": call_id, "type": "function",
         "function": {"name": "finish", "arguments": {"message": message}}}]}


def oh_ok_traj():
    return [
        {"content": "system", "role": "system"},
        {"content": "Fix the bug.", "role": "user"},
        oh_bash("c1", "pytest -q"),
        oh_obs("c1", "1 passed\n[The command completed with exit code 0.]"),
        oh_finish("c2", "Fixed the bug and the test passes."),
    ]


# ------------------------------------------------------------------ 1. OpenHands
OK_OH = w_jsonl([oh_row(trajectory=oh_ok_traj())], "oh_ok.jsonl")
recs, rej = V6.adapt_openhands_completion([OK_OH], revision="rev", license=DEC_OH)
check("oh: successful submit accepted", len(recs) == 1 and not rej, str(rej[:1]))
check("oh: 14 canonical tools", [D.tool_name(t) for t in recs[0]["tools"]] == CANONICAL)
check("oh: strict args valid", not V6.validate_canonical_v6(recs[0]),
      str(V6.validate_canonical_v6(recs[0])))

FAILED_OH = w_jsonl([
    oh_row(exit_status="RuntimeError: Agent reached maximum iteration limit",
           trajectory=oh_ok_traj(), instance="acme__repo-2")],
    "oh_failed_status.jsonl")
_, rej = V6.adapt_openhands_completion([FAILED_OH], revision="rev", license=DEC_OH)
check("oh: max-iteration exit_status filtered, not accepted",
      len(rej) == 1 and rej[0]["reason"] == "exit_status_not_submit", str(rej[:1]))

FINISH_AFTER_FAIL = w_jsonl([
    oh_row(trajectory=[
        {"content": "system", "role": "system"},
        {"content": "Fix the bug.", "role": "user"},
        oh_bash("c1", "pytest -q"),
        oh_obs("c1", "1 failed\n[The command completed with exit code 1.]"),
        oh_finish("c2", "All done."),
    ], instance="acme__repo-3")], "oh_finish_after_fail.jsonl")
_, rej = V6.adapt_openhands_completion([FINISH_AFTER_FAIL], revision="rev", license=DEC_OH)
check("oh: finish after failed shell rejected",
      len(rej) == 1 and rej[0]["reason"] == "finish_after_failed_shell_run", str(rej[:1]))

# A file read whose content mentions an exit code is not a failed execution.
READ_MENTIONS_EXIT = w_jsonl([
    oh_row(trajectory=[
        {"content": "system", "role": "system"},
        {"content": "Fix the bug.", "role": "user"},
        {"content": None, "role": "assistant", "tool_calls": [
            {"id": "c1", "type": "function",
             "function": {"name": "str_replace_editor",
                          "arguments": {"command": "view", "path": "/workspace/test.sh"}}}]},
        {"content": "if [ $? -ne 0 ]; then echo '[The command completed with exit code 1.]'; fi",
         "role": "tool", "tool_call_id": "c1", "name": "str_replace_editor"},
        oh_finish("c2", "Fixed the bug."),
    ], instance="acme__repo-4")], "oh_read_mentions_exit.jsonl")
recs, rej = V6.adapt_openhands_completion([READ_MENTIONS_EXIT], revision="rev",
                                          license=DEC_OH)
check("oh: read content is not parsed as an exit code", len(recs) == 1, str(rej[:1]))

# ------------------------------------------------------------------ 2. Whitecircle
def wc_row(task_id, messages, tools="[]", num_turns=1):
    return {"task_id": task_id, "messages": json.dumps(messages),
            "tools": tools, "num_turns": num_turns}


WC_FAIL_ADMIT = w_jsonl([
    wc_row("acme__repo-9", [
        {"role": "user", "content": "Create b.py."},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "w1", "type": "function",
             "function": {"name": "write",
                          "arguments": {"path": "/workspace/b.py", "content": "x\n"}}}]},
        {"role": "tool", "tool_call_id": "w1", "content": "Successfully wrote b.py."},
        {"role": "assistant", "content": "I was unable to fix the bug in this repo."},
    ])], "wc_failure_admission.jsonl")
_, rej = V6.adapt_whitecircle_openai([WC_FAIL_ADMIT], revision="rev", license=DEC_WC)
check("wc: final failure admission rejected",
      len(rej) == 1 and rej[0]["reason"] == "final_failure_admission", str(rej[:1]))

# ------------------------------------------------------------------ 3. Pi canonicalisation
def pi_session(events, name):
    return w_jsonl([{"type": "message", "message": e} for e in events], name)


PI_OK = pi_session([
    {"role": "user", "content": "Open TextEdit and type."},
    {"role": "assistant", "content": [
        {"type": "toolCall", "id": "p1", "name": "screenshot", "arguments": {"app": "TextEdit"}}]},
    {"role": "toolResult", "toolCallId": "p1", "content": "screenshot ok"},
    {"role": "assistant", "content": [
        {"type": "toolCall", "id": "p2", "name": "type_text",
         "arguments": {"text": "hello", "window": "@w1", "ref": "@e1"}}]},
    {"role": "toolResult", "toolCallId": "p2", "content": "typed"},
    {"role": "assistant", "content": "Done typing."},
], "pi_ok.jsonl")
recs, rej = V6.adapt_pi_sessions_v6([PI_OK], revision="rev", license=DEC_PI,
                                    name_map=V5.THOMAS_PI_NAME_MAP, source="pi_thomas")
check("pi: session accepted", len(recs) == 1, str(rej[:2]))
if recs:
    calls = [c for m in recs[0]["messages"] if m["role"] == "assistant"
             for c in (m.get("tool_calls") or [])]
    check("pi: 14 canonical tools", [D.tool_name(t) for t in recs[0]["tools"]] == CANONICAL)
    check("pi: source-only args dropped",
          all(set(c["arguments"]) <= {"text", "app_name", "path", "command", "summary",
                                      "question", "x", "y", "pid", "src", "dst",
                                      "max_bytes", "content"} for c in calls),
          str([c["arguments"] for c in calls]))
    check("pi: dropped keys recorded",
          "dropped_argument_keys" in (recs[0].get("meta") or {}),
          str(recs[0].get("meta")))

PI_BAD_ARGS = pi_session([
    {"role": "user", "content": "Type."},
    {"role": "assistant", "content": [
        {"type": "toolCall", "id": "p1", "name": "screenshot",
         "arguments": {"raw": "{not-json"}}]},
    {"role": "toolResult", "toolCallId": "p1", "content": "screenshot ok"},
    {"role": "assistant", "content": "Done."},
], "pi_bad_args.jsonl")
_, rej = V6.adapt_pi_sessions_v6([PI_BAD_ARGS], revision="rev", license=DEC_PI,
                                 name_map=V5.THOMAS_PI_NAME_MAP, source="pi_thomas")
check("pi: malformed arguments rejected",
      any(r.get("reason") == "malformed_arguments" for r in rej), str(rej[:3]))

# ------------------------------------------------------------------ 4. strict args
tools_by = D.tools_by_name(V6.target_tools())
bad_unknown = {"name": "shell_run", "arguments": {"command": "ls", "cwd": "/tmp"}}
check("strict: unknown argument key rejected",
      V6.strict_call_problems(tools_by, bad_unknown) != [], "")
bad_malformed = {"name": "ui_type", "arguments": {"__malformed__": "{"}}
check("strict: malformed arguments rejected",
      V6.strict_call_problems(tools_by, bad_malformed) != [], "")
good = {"name": "shell_run", "arguments": {"command": "ls"}}
check("strict: canonical call passes", V6.strict_call_problems(tools_by, good) == [])

# ------------------------------------------------------------------ 5. build accounting
def stats_source(**kw):
    spec = {"dataset_id": V6.OPENHANDS_DS, "adapter": V6.adapt_openhands_completion,
            "args": {"paths": [OK_OH], "revision": "rev"}, "source": V6.OPENHANDS_DS,
            "expected_source": V6.OPENHANDS_DS, "decision": DEC_OH,
            "input_schema": "test", "filtering_rules": ["test"],
            "accounting_basis": "jsonl_rows"}
    spec.update(kw)
    return spec


built = V6.build_v6({"openhands": stats_source()}, allow_fixture=True,
                    compute_input_hashes=True)
stats = built["source_stats"]["openhands"]
check("accounting: raw = malformed+filtered+rejected+accepted",
      stats["raw_units"] == (stats["malformed"] + stats["filtered"]
                             + stats["rejected_total"] + stats["accepted_in_corpus"]),
      str(stats))
check("accounting: input hash recorded",
      stats["inputs"][0]["sha256"] is not None, str(stats["inputs"]))
check("accounting: identity helper clean",
      V6.source_accounting_v6(built["source_stats"]) == [],
      str(V6.source_accounting_v6(built["source_stats"])))
check("build: by_source equals record count",
      built["by_source"] == {V6.OPENHANDS_DS: len(built["records"])},
      str(built["by_source"]))

# A mixed fixture exercises the reject paths and keeps the identity closed.
MIXED_OH = w_jsonl([
    oh_row(trajectory=oh_ok_traj(), instance="acme__repo-1"),
    oh_row(exit_status="Timeout: APITimeoutError", trajectory=oh_ok_traj(),
           instance="acme__repo-2"),
    oh_row(trajectory=[
        {"content": "system", "role": "system"},
        {"content": "Fix.", "role": "user"},
        oh_bash("c1", "pytest"),
        oh_obs("c1", "failed\n[The command completed with exit code 1.]"),
        oh_finish("c2", "done"),
    ], instance="acme__repo-3"),
], "oh_mixed.jsonl")
built = V6.build_v6(
    {"openhands": stats_source(args={"paths": [MIXED_OH], "revision": "rev"})},
    allow_fixture=True, compute_input_hashes=True)
st = built["source_stats"]["openhands"]
check("accounting: mixed fixture closes",
      st["raw_units"] == (st["malformed"] + st["filtered"] + st["rejected_total"]
                          + st["accepted_in_corpus"]) == 3, str(st))
check("accounting: filtered counted separately", st["filtered"] == 1, str(st))
check("accounting: rejected counted separately", st["rejected_total"] == 1, str(st))
check("accounting: filter reasons sum", sum(st["filter_reasons"].values()) == st["filtered"])
check("accounting: reject reasons sum",
      sum(st["reject_reasons"].values()) == st["rejected_adapter"], str(st["reject_reasons"]))

# ------------------------------------------------------------------ 6. manifest verification
OUT = os.path.join(TMP, "manifest_sources")
os.makedirs(OUT, exist_ok=True)
corpus = os.path.join(OUT, "v6_corpus.jsonl")
with open(corpus, "w", encoding="utf-8") as fh:
    for r in built["records"]:
        fh.write(json.dumps(r) + "\n")
man = V6.manifest_v6(
    built["train"], built["val"], built["records"], built["quality"], built["rejected"],
    {}, built["partitions"], built["lifecycle"], built["contamination"],
    built["token_stats"], V6._sha256_file(corpus), "0" * 64, "0" * 64, "0" * 64,
    built["plans"], V6.tool_matrix_v6(built["quality"]),
    artifact_inventory={"v6_corpus.jsonl": {
        "path": "v6_corpus.jsonl", "bytes": os.path.getsize(corpus),
        "sha256": V6._sha256_file(corpus), "rows": len(built["records"])}},
    source_stats=built["source_stats"], by_source=built["by_source"])
with open(os.path.join(OUT, "v6_manifest.json"), "w", encoding="utf-8") as fh:
    json.dump(man, fh)

ver = V6.verify_manifest_v6(OUT)
check("manifest: source counts match corpus and verify passes", ver["ok"], str(ver["errors"]))

tampered = json.loads(json.dumps(man))
tampered["by_source"][V6.OPENHANDS_DS] = 0
with open(os.path.join(OUT, "v6_manifest.json"), "w", encoding="utf-8") as fh:
    json.dump(tampered, fh)
ver = V6.verify_manifest_v6(OUT)
check("manifest: wrong by_source fails verification",
      any(e.startswith("by_source_actual_mismatch") or e.startswith("source_count_mismatch")
          for e in ver["errors"]), str(ver["errors"]))

tampered = json.loads(json.dumps(man))
tampered["source_stats"]["openhands"]["rejected_total"] = 99
with open(os.path.join(OUT, "v6_manifest.json"), "w", encoding="utf-8") as fh:
    json.dump(tampered, fh)
ver = V6.verify_manifest_v6(OUT)
check("manifest: broken accounting fails verification",
      any(e.startswith("source_accounting") for e in ver["errors"]), str(ver["errors"]))

tampered = json.loads(json.dumps(man))
tampered["source_stats"]["openhands"]["inputs"][0]["sha256"] = None
with open(os.path.join(OUT, "v6_manifest.json"), "w", encoding="utf-8") as fh:
    json.dump(tampered, fh)
ver = V6.verify_manifest_v6(OUT)
check("manifest: missing input hash fails verification",
      any(e.startswith("input_hash_missing") for e in ver["errors"]), str(ver["errors"]))

# ------------------------------------------------------------------ 7. gates
QUAR = {"dataset_id": V6.OPENHANDS_DS, "adapter": V6.adapt_openhands_completion,
        "args": {"paths": [OK_OH], "revision": "rev"}, "source": V6.OPENHANDS_DS,
        "expected_source": V6.OPENHANDS_DS,
        "decision": {"dataset_id": V6.OPENHANDS_DS, "decision": "QUARANTINE",
                     "revision": "rev", "license": "cc-by-4.0"}}
try:
    V6.build_v6({"openhands": QUAR}, allow_fixture=True)
    check("gate: quarantined decision refused", False, "no exception")
except LIC.LicenseError:
    check("gate: quarantined decision refused", True)

approved_sources = {}
errors = BUILDER.check_build(built, approved_sources)
check("builder gate: unapproved source rejected",
      any("unapproved source" in e for e in errors), str(errors))

# ------------------------------------------------------------------ 8. run-level invariants
ALL = built["records"]
check("run: train and val groups disjoint",
      not ({V6.group_key_v6(r) for r in built["train"]}
           & {V6.group_key_v6(r) for r in built["val"]}))
check("run: every record has record_uid",
      all((r.get("meta") or {}).get("record_uid") for r in ALL))
check("run: split membership is tagged",
      all((r.get("meta") or {}).get("split") in ("train", "val") for r in ALL))
check("run: every record canonical",
      all(V6.validate_canonical_v6(r) == [] for r in ALL),
      str([V6.validate_canonical_v6(r) for r in ALL][:1]))

print(f"\nFAILURES: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
