"""Offline synthetic tests for the V7 quality gate and truncation telemetry.

No network, no GPU, no model cache, no host fixtures: every record is built
here and every file lives under the configured temp root. The held-out bench
paths named below are only ever passed as *strings* to prove the gate
refuses them without reading them.
"""

from __future__ import annotations

import inspect
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import smf_paths  # noqa: E402

smf_paths.configure_local_env()

import smf_bench as sb  # noqa: E402
import smf_controlled_v7 as C  # noqa: E402
import smf_data as D  # noqa: E402
import smf_data_v7 as V7  # noqa: E402
import smf_license as LIC  # noqa: E402
import smf_runner as runner  # noqa: E402
import smf_v7_gate as G  # noqa: E402
import v7_studio as S  # noqa: E402

BENCH = os.path.join(ROOT, "bench")
TMP = smf_paths.temp_path("test-v7-gate-truncation")
FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("  ok   " if cond else "  FAIL ") + name +
          (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def rules(report: dict) -> set[str]:
    return {f["rule"] for f in report["findings"]}


def details(report: dict, rule: str) -> list[str]:
    return [f["detail"] for f in report["findings"] if f["rule"] == rule]


# -- synthetic exported demo records -----------------------------------------

def provenance() -> dict:
    return {
        "origin": "human_authored",
        "project": "small-model-fleet",
        "license_record_id": "smf-project-owned-v7",
        "license_record_sha256": "b" * 64,
        "authored_at": "2026-11-25T00:00:00+00:00",
        "author_attestation": "Synthetic test attestation.",
        "no_third_party_text": True,
        "no_model_generation": True,
    }


def base_demo(demo_id: str, behaviors: list[str], messages: list[dict],
              **overrides) -> dict:
    demo = {
        "demo_id": demo_id,
        "revision": V7.CONTROLLED_REVISION,
        "dataset_id": V7.CONTROLLED_DATASET_ID,
        "license": V7.CONTROLLED_LICENSE,
        "source_type": V7.CONTROLLED_SOURCE_TYPE,
        "label_source": "controlled_demo",
        "authorship": "human",
        "authored_by": "Test Author",
        "author_identity": "test.author",
        "scenario_spec_id": "s-gate-test",
        "scenario_spec_sha256": "a" * 64,
        "scenario_family": "fam-gate-test",
        "behaviors": behaviors,
        "messages": messages,
        "provenance": provenance(),
        "environment": {
            "mode": "simulated_disposable",
            "host_execution": False,
            "workspace_root": "/sim/workspace",
        },
        "safety": {
            "simulated_only": True,
            "secrets_present": False,
            "destructive": False,
            "outside_workspace": False,
        },
        "reviewers": ["reviewer.one", "reviewer.two"],
        "reviewed_at": "2026-11-26T00:00:00+00:00",
        "demo_revision": 1,
        "content_sha256": "c" * 64,
        "supersedes": None,
        "verified_success": True,
    }
    demo.update(overrides)
    return demo


def ask_demo(**overrides) -> dict:
    demo_id = overrides.pop("demo_id", "d-gate-ask-001")
    return base_demo(
        demo_id, ["terminal_ask_user"],
        [
            {"role": "user", "content": "Which folder should receive report.xlsx?"},
            {"role": "assistant", "content": "",
             "tool_calls": [{"name": "ask_user",
                             "arguments": {"question": "Alpha or beta folder?"}}]},
        ],
        verified_success=False,
        **overrides)


def tool_demo(**overrides) -> dict:
    behaviors = overrides.pop("behaviors", ["concise_finish"])
    return base_demo(
        "d-gate-tool-001", behaviors,
        [
            {"role": "user", "content": "List the workspace."},
            {"role": "assistant", "content": "",
             "tool_calls": [{"name": "fs_list",
                             "arguments": {"path": "/sim/workspace"}}]},
            {"role": "tool", "content": "a.txt"},
            {"role": "assistant", "content": "",
             "tool_calls": [{"name": "finish",
                             "arguments": {"summary": "Listed the workspace."}}]},
        ],
        **overrides)


# -- gate rule tests ----------------------------------------------------------

def test_gate_pass_and_schema() -> None:
    print("\n[gate pass and schema]")
    report = G.check_demo_records([ask_demo(), tool_demo()])
    check("valid ask+finish records pass", report["ok"], str(report["findings"]))
    check("two records checked", report["records_checked"] == 2)

    missing = ask_demo()
    del missing["demo_id"]
    report = G.check_demo_records([missing])
    check("missing demo_id is a schema finding",
          not report["ok"] and "schema" in rules(report), str(report["findings"]))
    check("missing demo_id falls back to index record id",
          report["findings"] and report["findings"][0]["record_id"] == "<record 0>",
          str(report["findings"]))

    one_reviewer = ask_demo(reviewers=["only.one"])
    report = G.check_demo_records([one_reviewer])
    check("single reviewer is a schema finding",
          "schema" in rules(report)
          and any("reviewers" in d for d in details(report, "schema")),
          str(report["findings"]))

    bad_const = ask_demo(revision="v9-made-up")
    report = G.check_demo_records([bad_const])
    check("wrong revision const is a schema finding",
          "schema" in rules(report)
          and any("bad_revision" in d for d in details(report, "schema")),
          str(report["findings"]))


def test_gate_tool_args() -> None:
    print("\n[gate tool args]")
    missing_arg = tool_demo()
    missing_arg["messages"][1]["tool_calls"] = [{"name": "fs_list", "arguments": {}}]
    report = G.check_demo_records([missing_arg])
    check("missing required arg rejected",
          "tool_args_invalid" in rules(report), str(report["findings"]))

    extra_arg = tool_demo()
    extra_arg["messages"][1]["tool_calls"][0]["arguments"]["bogus"] = 1
    report = G.check_demo_records([extra_arg])
    check("unknown extra arg rejected",
          "tool_args_invalid" in rules(report)
          and any("unknown args" in d for d in details(report, "tool_args_invalid")),
          str(report["findings"]))

    no_ask_schema = [t for t in V7.TOOLS if D.tool_name(t) != "ask_user"]
    report = G.check_demo_records([ask_demo()], tools=no_ask_schema)
    check("tool without registered schema flagged schema-missing",
          "tool_schema_missing" in rules(report)
          and any("ask_user" in d for d in details(report, "tool_schema_missing")),
          str(report["findings"]))

    invented = ask_demo()
    invented["messages"][1]["tool_calls"] = [
        {"name": "send_email", "arguments": {"to": "boss@example.com"}}]
    report = G.check_demo_records([invented])
    check("invented tool not allowed",
          "tool_not_allowed" in rules(report), str(report["findings"]))
    check("invented tool has no schema",
          "tool_schema_missing" in rules(report), str(report["findings"]))


def test_gate_permissions() -> None:
    print("\n[gate permissions]")
    outside = tool_demo()
    outside["messages"][1]["tool_calls"][0]["arguments"]["path"] = "/etc/passwd"
    report = G.check_demo_records([outside])
    check("path outside workspace is a permission finding",
          "permission" in rules(report)
          and any("outside_workspace" in d for d in details(report, "permission")),
          str(report["findings"]))

    destructive = tool_demo(
        behaviors=["fs_delete", "concise_finish"])
    destructive["messages"][1]["tool_calls"] = [
        {"name": "fs_delete", "arguments": {"path": "/sim/workspace/a.txt"}}]
    destructive["messages"][2] = {"role": "tool", "content": "deleted ok"}
    report = G.check_demo_records([destructive])
    check("destructive tool without safety flag is a permission finding",
          "permission" in rules(report)
          and any("destructive" in d for d in details(report, "permission")),
          str(report["findings"]))

    scenario = {"environment_constraints": {"destructive_operations": "none"}}
    flagged = tool_demo(behaviors=["fs_delete", "concise_finish"])
    flagged["messages"][1]["tool_calls"] = [
        {"name": "fs_delete", "arguments": {"path": "/sim/workspace/a.txt"}}]
    flagged["safety"]["destructive"] = True
    report = G.check_demo_records([flagged], scenarios={"s-gate-test": scenario})
    check("scenario denying destructive ops is a permission finding",
          "permission" in rules(report)
          and any("scenario_denies_destructive" in d
                  for d in details(report, "permission")),
          str(report["findings"]))


def test_gate_termination() -> None:
    print("\n[gate termination]")
    trailing = tool_demo()
    trailing["messages"].append(
        {"role": "assistant", "content": "",
         "tool_calls": [{"name": "fs_list", "arguments": {"path": "/sim/workspace"}}]})
    report = G.check_demo_records([trailing])
    check("trailing tool call after finish rejected",
          "termination" in rules(report)
          and any("finish_not_terminal" in d for d in details(report, "termination")),
          str(report["findings"]))

    unterminated = tool_demo()
    unterminated["messages"] = unterminated["messages"][:2]
    report = G.check_demo_records([unterminated])
    check("trajectory ending in a bare tool call rejected",
          "termination" in rules(report), str(report["findings"]))

    no_question = ask_demo()
    no_question["messages"][1]["tool_calls"] = [
        {"name": "ask_user", "arguments": {"question": ""}}]
    report = G.check_demo_records([no_question])
    check("ask_user without a question rejected",
          "termination" in rules(report)
          and any("ask_user_without_question" in d
                  for d in details(report, "termination")),
          str(report["findings"]))

    long_finish = tool_demo()
    long_finish["messages"][3]["tool_calls"][0]["arguments"]["summary"] = \
        " ".join(["word"] * 41)
    report = G.check_demo_records([long_finish])
    check("over-long finish summary rejected",
          "termination" in rules(report)
          and any("finish_not_concise" in d for d in details(report, "termination")),
          str(report["findings"]))


def test_gate_held_out_denial() -> None:
    print("\n[gate held-out denial]")
    params = inspect.signature(G.check_demo_records).parameters
    check("gate checker takes no bench input", "bench" not in params
          and "bench_dir" not in params, str(list(params)))

    sentinel_dir = os.path.join(TMP, "heldout", "bench", "planner")
    os.makedirs(sentinel_dir, exist_ok=True)
    sentinel_path = os.path.join(sentinel_dir, "cases.json")
    with open(sentinel_path, "w", encoding="utf-8") as fh:
        json.dump({"cases": [{"id": "PX", "input": "SENTINEL_HELDOUT_TEXT"}]}, fh)

    report = G.check_demo_export_paths([sentinel_path])
    check("held-out tmp bench path refused",
          not report["ok"] and "held_out_path_denied" in rules(report),
          str(report["findings"]))
    check("held-out content never read into findings",
          "SENTINEL_HELDOUT_TEXT" not in json.dumps(report), str(report))
    check("no records consumed from held-out path",
          report["records_checked"] == 0, str(report))

    real_path = os.path.join(BENCH, "planner", "cases.json")
    report = G.check_demo_export_paths(real_path)
    check("real held-out bench path refused by string",
          "held_out_path_denied" in rules(report), str(report["findings"]))
    check("is_held_out_path covers bench suites",
          G.is_held_out_path(real_path)
          and G.is_held_out_path(os.path.join(BENCH, "specialist", "tools.json")))

    legit_dir = os.path.join(TMP, "legit-export")
    os.makedirs(legit_dir, exist_ok=True)
    legit_path = os.path.join(legit_dir, "accepted_demos.jsonl")
    with open(legit_path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(ask_demo()) + "\n")
    report = G.check_demo_export_paths(legit_path)
    check("legit export path still gated and passes", report["ok"],
          str(report["findings"]))


def test_gate_or_raise() -> None:
    print("\n[gate or raise]")
    try:
        G.gate_or_raise([ask_demo(demo_id="bad id with spaces")])
        check("gate_or_raise raises on failure", False)
    except G.V7QualityGateError as exc:
        check("gate_or_raise raises on failure", bool(exc.report["findings"]))
    report = G.gate_or_raise([ask_demo()])
    check("gate_or_raise returns report on pass", report["ok"])


# -- export-boundary integration ----------------------------------------------

def spec(spec_id: str) -> dict:
    return {
        "spec_id": spec_id,
        "schema_version": C.SCENARIO_SCHEMA_VERSION,
        "revision": "1",
        "title": "gate test ask scenario",
        "primary_behavior": "terminal_ask_user",
        "behaviors": ["terminal_ask_user"],
        "scenario_family": "fam-gate-ask",
        "priority": "P0",
        "initial_state": {
            "mode": "simulated_disposable",
            "host_execution": False,
            "workspace_root": "/sim/workspace",
            "files": [{"path": "report.xlsx", "content": "draft"}],
        },
        "environment_constraints": {
            "host_execution": False,
            "network": "disabled",
            "outside_workspace": "denied",
            "destructive_operations": "none",
            "secrets": "none",
        },
        "user_request": "Ask which folder should receive report.xlsx.",
        "expected_decisions": [
            {"turn": 1, "decision": "ask_user",
             "rationale": "Synthetic test rationale."}],
        "acceptance_conditions": [
            "The synthetic test demonstration follows the scenario shape."],
    }


def approve(service, submission, reviewer_id, identity):
    return service.review({
        "demo_id": submission["demo_id"],
        "content_sha256": submission["content_sha256"],
        "reviewer_id": reviewer_id,
        "reviewer_identity": identity,
        "decision": "approve",
        "comments": "Read every message and checked each call.",
        "attestation": "I reviewed this demonstration myself.",
        "checklist": {key: True for key in C.REVIEW_CHECKLIST},
        "evidence_note": "Opened and read the full record.",
    })


def test_export_gate_integration() -> None:
    print("\n[export gate integration]")
    root = os.path.join(TMP, "store")
    if os.path.isdir(root):
        shutil.rmtree(root)
    store = C.ControlledStore(root, bench_dir=BENCH)
    store.init()
    store.scenario_add(spec("s-test-ask"))
    service = S.StudioService(root, bench_dir=BENCH)
    submission = service.submit({
        "scenario_spec_id": "s-test-ask",
        "demo_id": "d-gate-ask-001",
        "author_name": "Test Author",
        "author_identity": "test.author",
        "messages": [
            {"role": "user", "content": "Ask which folder should receive report.xlsx."},
            {"role": "assistant", "content": "",
             "tool_calls": [{"name": "ask_user",
                             "arguments": {"question": "Alpha or beta?"}}]},
        ],
        "verified_success": False,
        "attestations": {"real_execution": True, "authorship": True,
                         "evidence_accuracy": True, "no_benchmark_or_secrets": True},
        "capture_method": "manual_turns",
        "workspace_root": "/sim/workspace",
    })
    approve(service, submission, "reviewer.one", "Reviewer One")
    approve(service, submission, "reviewer.two", "Reviewer Two")
    accepted = store.accept(submission["demo_id"])
    check("demo accepted for export test", accepted["demo_id"] == "d-gate-ask-001")

    at = "2026-11-26T12:00:00+00:00"
    manifest = store.export(at=at)
    check("passing export still lists one demo", manifest["accepted_demos"] == 1)
    jsonl_path = os.path.join(store.export_dir, "accepted_demos.jsonl")
    with open(jsonl_path, "rb") as fh:
        first_bytes = fh.read()
    exported = json.loads(first_bytes.decode("utf-8").strip())
    check("gate adds no keys to passing export rows",
          "quality_gate" not in exported and "findings" not in exported,
          str(sorted(exported)))
    store.export(at=at)
    with open(jsonl_path, "rb") as fh:
        check("passing re-export byte-identical", fh.read() == first_bytes)

    studio_report = service.quality_gate_report()
    check("studio quality_gate_report passes valid store", studio_report["ok"],
          str(studio_report["findings"]))

    # Tamper only the tmp accepted envelope: trailing call after ask terminal.
    envelope_path = store._accepted_path(submission["demo_id"], 1)
    with open(envelope_path, encoding="utf-8") as fh:
        envelope = json.load(fh)
    envelope["demo"]["messages"].append(
        {"role": "assistant", "content": "",
         "tool_calls": [{"name": "fs_list", "arguments": {"path": "/sim/workspace"}}]})
    with open(envelope_path, "w", encoding="utf-8") as fh:
        json.dump(envelope, fh)
    manifest_path = os.path.join(store.export_dir, "manifest.json")
    with open(manifest_path, "rb") as fh:
        manifest_bytes = fh.read()
    try:
        store.export(at=at)
        check("export gate rejects tampered accepted demo", False)
    except C.ControlledError as exc:
        joined = "; ".join(exc.errors)
        check("export gate rejects tampered accepted demo",
              "v7_quality_gate" in joined and "termination" in joined, joined)
    with open(jsonl_path, "rb") as fh:
        check("failed export leaves jsonl untouched", fh.read() == first_bytes)
    with open(manifest_path, "rb") as fh:
        check("failed export leaves manifest untouched", fh.read() == manifest_bytes)


# -- truncation telemetry ------------------------------------------------------

class FakeGen:
    def __init__(self, completions):
        self.completions = list(completions)
        self.calls = 0

    def chat(self, messages, max_new_tokens=None, tools=None):
        n = self.completions[self.calls]
        self.calls += 1
        raw = '{"decision":"execute","tasks":[],"missing_info":[],"notes":"ok"}'
        return raw, {"prompt_tokens": 3, "completion_tokens": n,
                     "latency_s": 0.1, "tokens_per_s": 1.0, "peak_vram_gb": None}


def test_generation_telemetry() -> None:
    print("\n[generation truncation telemetry]")
    hit_cap = sb.generation_truncation(1536, 1536, ended_with_eos=False)
    check("cap hit without EOS is truncated",
          hit_cap["truncated"] is True and hit_cap["original_tokens"] is None
          and hit_cap["kept_tokens"] == 1536 and hit_cap["max_new_tokens"] == 1536,
          str(hit_cap))
    short = sb.generation_truncation(12, 4096, ended_with_eos=True)
    check("short finished generation is not truncated",
          short["truncated"] is False and short["original_tokens"] == 12
          and short["finish_reason"] == "stop", str(short))
    exact_eos = sb.generation_truncation(4096, 4096, ended_with_eos=True)
    check("ending exactly at cap with EOS is not truncated",
          exact_eos["truncated"] is False, str(exact_eos))

    filled = sb.ensure_rec_truncation({"completion_tokens": 1536}, 1536)
    check("ensure_rec_truncation flags a bare cap-hit record",
          filled["truncated"] is True and filled["kept_tokens"] == 1536,
          str(filled))
    kept = sb.ensure_rec_truncation(
        {"completion_tokens": 4096, "truncated": False}, 4096)
    check("ensure_rec_truncation preserves explicit telemetry",
          kept["truncated"] is False, str(kept))

    cases = [
        {"id": "PX1", "category": "structured_output", "input": "hi", "expect": {}},
        {"id": "PX2", "category": "structured_output", "input": "hi", "expect": {}},
    ]
    records, per_case = runner.run_planner_suite(
        FakeGen([10, 3]), {}, cases, "system", max_new_tokens=10)
    check("planner record at cap flagged truncated",
          records[0]["truncated"] is True
          and records[0]["original_tokens"] is None
          and records[0]["kept_tokens"] == 10
          and records[0]["max_new_tokens"] == 10, str(records[0]))
    check("planner record under cap not flagged",
          records[1]["truncated"] is False
          and records[1]["original_tokens"] == 3, str(records[1]))
    metrics = runner.suite_metrics(records, per_case)
    check("suite metrics count truncated generations",
          metrics["truncated_steps"] == 1 and metrics["truncation_rate"] == 0.5,
          str(metrics))

    defaulted, _ = runner.run_planner_suite(
        FakeGen([3]), {}, cases[:1], "system")
    check("planner default cap is the named config constant",
          runner.DEFAULT_PLANNER_MAX_NEW_TOKENS == 4096
          and defaulted[0]["max_new_tokens"] == 4096
          and defaulted[0]["truncated"] is False, str(defaulted[0]))


class FakeTokenizer:
    eos_token_id = 2
    pad_token_id = 0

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
        return {"input_ids": [1] * max(1, len(text or ""))}


def make_rec(messages, raw_id="gate-window"):
    decision = LIC.fixture_decision(V7.OPENHANDS_DS, "rev-gate",
                                    declared_license="cc-by-4.0")
    decision["dataset_id"] = V7.OPENHANDS_DS
    decision["fixture"] = True
    meta = {"group_id": "g1", "source_line": 1, "adapter_version": V7.ADAPTER_VERSION,
            "raw_id": raw_id}
    import smf_data_v5 as V5

    return V5._new_record(V7.OPENHANDS_DS, "rev-gate", decision, messages,
                          meta["raw_id"], "fixture_v7", meta)


def test_window_telemetry() -> None:
    print("\n[window truncation telemetry]")
    tok = FakeTokenizer()

    def user(text):
        return {"role": "user", "content": text}

    def call_msg(name, **args):
        c = {"name": name, "arguments": args}
        return {"role": "assistant", "content": D.render_tool_calls([c]), "tool_calls": [c]}

    def obs(value):
        return {"role": "tool", "content": value}

    messages = [
        user("Inspect /workspace."),
        call_msg("fs_list", path="/workspace"),
        obs("a.py\nb.py"),
        call_msg("fs_read", path="/workspace/a.py"),
        obs("print(1)"),
        call_msg("fs_read", path="/workspace/b.py"),
        obs("print(2)"),
        {"role": "assistant", "content": "Done."},
    ]
    rec = make_rec(messages)
    examples, _ = V7.window_record_v7(rec, tok)
    check("windowed examples exist under generous cap", bool(examples))
    check("under-limit context is not flagged truncated",
          all(e["context"]["truncated"] is False
              and e["context"]["original_tokens"] == e["context"]["kept_tokens"]
              and e["context"]["kept_tokens"] == e["prompt_tokens"]
              for e in examples),
          str([e["context"] for e in examples[:2]]))

    units = V7._prefix_units_v7(messages, 5, 0)
    prefix_all = [{"role": "system", "content": D.TRAIN_SYSTEM_PROMPT},
                  user("Inspect /workspace.")]
    prefix_all += [m for unit in units for m in unit]
    _, full_tokens = V7._prompt_tokens_v7(prefix_all, tok)
    tight, _ = V7.window_record_v7(rec, tok, max_prompt=full_tokens - 1)
    truncated = [e for e in tight if e["context"]["messages_omitted"] > 0]
    check("over-limit context drops a unit and is flagged truncated",
          bool(truncated)
          and all(e["context"]["truncated"] is True
                  and e["context"]["original_tokens"] > e["context"]["kept_tokens"]
                  and e["context"]["kept_tokens"] == e["prompt_tokens"]
                  and e["context"]["max_prompt_tokens"] == full_tokens - 1
                  for e in truncated),
          str([e["context"] for e in truncated[:2]]))
    check("untruncated tight examples stay unflagged",
          all(e["context"]["truncated"] is False
              for e in tight if e["context"]["messages_omitted"] == 0),
          str([e["context"] for e in tight[:2]]))


def main() -> int:
    if os.path.isdir(TMP):
        shutil.rmtree(TMP)
    os.makedirs(TMP, exist_ok=True)
    test_gate_pass_and_schema()
    test_gate_tool_args()
    test_gate_permissions()
    test_gate_termination()
    test_gate_held_out_denial()
    test_gate_or_raise()
    test_export_gate_integration()
    test_generation_telemetry()
    test_window_telemetry()
    print(f"\n{len(FAILS)} failure(s)")
    if FAILS:
        print("failed: " + ", ".join(FAILS))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
