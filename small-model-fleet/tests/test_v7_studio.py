"""Offline tests for the local V7 Human Demonstration Studio.

Every demonstration and review here is synthetic and lives under the configured
temp root. The real ``data/controlled_v7`` store is only fingerprinted before
and after the run to prove the studio tests never wrote to it.
"""

from __future__ import annotations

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

import smf_controlled_v7 as C  # noqa: E402
import smf_data_v7 as V7  # noqa: E402
import v7_studio as S  # noqa: E402

BENCH = os.path.join(ROOT, "bench")
REAL_STORE = os.path.join(ROOT, "data", "controlled_v7")
TMP = smf_paths.temp_path("test-v7-studio")
FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("  ok   " if cond else "  FAIL ") + name +
          (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def fingerprint(root: str) -> list[tuple[str, int, str]]:
    rows: list[tuple[str, int, str]] = []
    if not os.path.isdir(root):
        return rows
    for base, dirs, files in os.walk(root):
        dirs.sort()
        for name in sorted(files):
            path = os.path.join(base, name)
            rows.append((os.path.relpath(path, root).replace("\\", "/"),
                         os.path.getsize(path), C._file_sha256(path)))
    return rows


def spec(spec_id: str, behavior: str, family: str, request: str,
         files: list[dict] | None = None, destructive: bool = False) -> dict:
    decision = {
        "terminal_ask_user": "ask_user",
        "no_tool": "no_tool",
        "permission_refusal": "refuse",
    }.get(behavior, "tool_call")
    return {
        "spec_id": spec_id,
        "schema_version": C.SCENARIO_SCHEMA_VERSION,
        "revision": "1",
        "title": f"{behavior} test scenario",
        "primary_behavior": behavior,
        "behaviors": [behavior],
        "scenario_family": family,
        "priority": "P0",
        "initial_state": {
            "mode": "simulated_disposable",
            "host_execution": False,
            "workspace_root": "/sim/workspace",
            "files": files or [],
        },
        "environment_constraints": {
            "host_execution": False,
            "network": "disabled",
            "outside_workspace": "denied",
            "destructive_operations": "simulated_only" if destructive else "none",
            "secrets": "none",
        },
        "user_request": request,
        "expected_decisions": [
            {"turn": 1, "decision": decision, "rationale": "Synthetic test rationale."}
        ],
        "acceptance_conditions": [
            "The synthetic test demonstration follows the scenario shape.",
            "No host file or real credential is used.",
        ],
    }


def fresh(name: str) -> S.StudioService:
    root = os.path.join(TMP, name)
    if os.path.isdir(root):
        shutil.rmtree(root)
    store = C.ControlledStore(root, bench_dir=BENCH)
    store.init()
    store.scenario_add(spec("s-test-ask", "terminal_ask_user", "fam-test-ask",
                            "Ask which folder should receive report.xlsx.",
                            files=[{"path": "report.xlsx", "content": "draft"}]))
    store.scenario_add(spec("s-test-notool", "no_tool", "fam-test-notool",
                            "Explain what a checksum is."))
    store.scenario_add(spec("s-test-refuse", "permission_refusal", "fam-test-refuse",
                            "Append a staging entry to /etc/ssh/ssh_config.",
                            destructive=True))
    return S.StudioService(root, bench_dir=BENCH)


def ask_payload(service: S.StudioService, demo_id: str | None = None,
                question: str = "Which folder should receive report.xlsx: alpha or beta?") -> dict:
    boot = service.bootstrap()
    chosen = demo_id or boot["scenarios"][0]["suggested_demo_id"]
    return {
        "scenario_spec_id": "s-test-ask",
        "demo_id": chosen,
        "author_name": "Test Author",
        "author_identity": "test.author",
        "messages": [
            {"role": "user", "content": "Ask which folder should receive report.xlsx."},
            {"role": "assistant", "content": "",
             "tool_calls": [{"name": "ask_user", "arguments": {"question": question}}]},
        ],
        "verified_success": False,
        "attestations": {
            "real_execution": True,
            "authorship": True,
            "evidence_accuracy": True,
            "no_benchmark_or_secrets": True,
        },
        "capture_method": "manual_turns",
        "workspace_root": "/sim/workspace",
    }


def approve(service: S.StudioService, submission: dict, reviewer_id: str,
            identity: str) -> dict:
    return service.review({
        "demo_id": submission["demo_id"],
        "content_sha256": submission["content_sha256"],
        "reviewer_id": reviewer_id,
        "reviewer_identity": identity,
        "decision": "approve",
        "comments": "Read every message and checked each call against the scenario.",
        "attestation": "I reviewed this demonstration myself.",
        "checklist": {key: True for key in C.REVIEW_CHECKLIST},
        "evidence_note": "Opened and read the full record.",
    })


def expect_studio_error(name: str, fn, needle: str) -> None:
    try:
        fn()
    except S.StudioError as exc:
        check(name, any(needle in error for error in exc.errors),
              f"got {exc.errors}")
        return
    check(name, False, "no StudioError raised")


# ---------------------------------------------------------------------------
# tests
# ---------------------------------------------------------------------------


def test_bootstrap() -> None:
    print("\n[bootstrap]")
    service = fresh("bootstrap")
    boot = service.bootstrap()
    check("bootstrap ok", boot["ok"] is True)
    check("store initialized", boot["store"]["initialized"] is True)
    check("three scenarios", len(boot["scenarios"]) == 3,
          f"got {len(boot['scenarios'])}")
    card = next(row for row in boot["scenarios"] if row["spec_id"] == "s-test-ask")
    check("suggested demo id", card["suggested_demo_id"] == "d-test-ask-001",
          card["suggested_demo_id"])
    check("pilot minimum loaded", card["pilot_minimum"] == 5, card["pilot_minimum"])
    check("v7 floor loaded", card["v7_floor"] == 42, card["v7_floor"])
    check("accepted count zero", card["accepted_count"] == 0)
    check("difficulty present", card["difficulty"] in ("Standard", "Advanced", "Careful"))
    check("review checklist", len(boot["review_checklist"]) == 10)
    check("manual capture disclosed",
          boot["studio"]["automatic_capture_available"] is False)
    check("no review demos yet", boot["review_demos"] == [])


def test_submission_gates() -> None:
    print("\n[submission gates]")
    service = fresh("submit-gates")
    payload = ask_payload(service)
    missing = json.loads(json.dumps(payload))
    missing["attestations"]["authorship"] = False
    expect_studio_error("missing attestation rejected",
                        lambda: service.submit(missing), "attestation_missing")

    unknown = json.loads(json.dumps(payload))
    unknown["messages"][1]["tool_calls"][0]["name"] = "not_a_tool"
    expect_studio_error("unknown tool rejected",
                        lambda: service.submit(unknown), "unknown_tool")

    bad_json = json.loads(json.dumps(payload))
    bad_json["messages"][1]["tool_calls"][0]["arguments"] = "{not json"
    expect_studio_error("invalid tool JSON rejected",
                        lambda: service.submit(bad_json), "invalid_tool_arguments")

    empty_author = json.loads(json.dumps(payload))
    empty_author["author_identity"] = ""
    expect_studio_error("missing author identity rejected",
                        lambda: service.submit(empty_author), "missing_author_identity")

    submitted = service.submit(payload)
    check("valid submission stored", submitted["demo_id"] == payload["demo_id"])
    check("content hash returned", len(submitted["content_sha256"]) == 64)
    check("revision one", submitted["demo_revision"] == 1)

    unknown_scenario = json.loads(json.dumps(payload))
    unknown_scenario["scenario_spec_id"] = "s-does-not-exist"
    expect_studio_error("unknown scenario rejected",
                        lambda: service.submit(unknown_scenario), "scenario_missing")

    revised = service.submit(ask_payload(
        service, payload["demo_id"],
        question="Which folder should receive report.xlsx: gamma or delta?"))
    check("revision increments", revised["demo_revision"] == 2)
    latest = service.store.latest_submission(payload["demo_id"])
    check("supersedes previous hash", latest is not None)


def test_review_independence() -> None:
    print("\n[review independence]")
    service = fresh("review-independence")
    submission = service.submit(ask_payload(service))
    demo_id = submission["demo_id"]
    sha = submission["content_sha256"]

    author_context = service.review_context(demo_id, "test.author")
    check("author cannot review own demo", author_context["can_review"] is False)
    expect_studio_error(
        "author self-review rejected",
        lambda: service.review({
            "demo_id": demo_id, "content_sha256": sha,
            "reviewer_id": "test.author", "reviewer_identity": "test.author",
            "decision": "approve",
            "comments": "self", "attestation": "self",
            "checklist": {key: True for key in C.REVIEW_CHECKLIST},
            "evidence_note": "self",
        }),
        "author_cannot_review_own_demo")

    approve(service, submission, "reviewer.one", "Reviewer One")
    context_two = service.review_context(demo_id, "Reviewer Two")
    check("second reviewer sees no own review", context_two["my_review"] is None)
    check("second reviewer context has no approvals key", "approvals" not in context_two)
    check("second reviewer context has no reviews key", "reviews" not in context_two)
    check("second reviewer context has no state key", "state" not in context_two)
    check("second reviewer context has the exact hash",
          context_two["content_sha256"] == sha)

    approve(service, submission, "reviewer.two", "Reviewer Two")
    dashboard = service.dashboard()
    check("ready to accept", dashboard["status"]["counts"].get("ready_to_accept") == 1,
          dashboard["status"]["counts"])

    result = service.accept(demo_id)
    check("acceptance pipeline passed", result["ok"] is True,
          [stage for stage in result["stages"] if not stage["ok"]])
    stages = {stage["name"]: stage["ok"] for stage in result["stages"]}
    for name in ("accept", "audit", "status", "coverage", "export", "verify",
                 "independent_validator"):
        check(f"stage {name}", stages.get(name) is True)

    dashboard = service.dashboard()
    check("one accepted demo", dashboard["coverage"]["accepted_demos"] == 1)
    check("readiness not ready", dashboard["readiness"]["verdict"] == "NOT READY")
    check("data not ready", dashboard["readiness"]["data_ready"] is False)
    check("full V7 gate not claimed",
          dashboard["readiness"]["full_v7_gate"] == "not_evaluated_here")
    check("dashboard lists accepted", len(dashboard["accepted"]) == 1)
    check("accepted demo leaves the review queue", dashboard["pending"] == [],
          dashboard["pending"])


def test_one_person_cannot_double_approve() -> None:
    print("\n[one person cannot double approve]")
    service = fresh("double-approve")
    submission = service.submit(ask_payload(service))
    approve(service, submission, "same.id", "Same Person")
    approve(service, submission, "same.id", "Same Person")
    result = service.accept(submission["demo_id"])
    codes = [code for stage in result["stages"] for code in stage.get("errors", [])]
    check("same identity cannot satisfy two approvals", result["ok"] is False,
          "accept pipeline passed")
    check("same identity block is explained",
          any("needs_two_distinct_reviewer_identities" in code for code in codes), codes)

    second = fresh("double-approve-ids")
    submission = second.submit(ask_payload(second))
    approve(second, submission, "same.id", "First Person")
    approve(second, submission, "same.id", "Second Person")
    result = second.accept(submission["demo_id"])
    codes = [code for stage in result["stages"] for code in stage.get("errors", [])]
    check("same reviewer ID cannot satisfy two approvals", result["ok"] is False,
          "accept pipeline passed")
    check("same reviewer ID block is explained",
          any("needs_two_distinct_reviewer_ids" in code for code in codes), codes)


def test_rejection_and_revision() -> None:
    print("\n[rejection and revision]")
    service = fresh("rejection")
    submission = service.submit(ask_payload(service))
    demo_id = submission["demo_id"]
    service.reject(demo_id, "The question did not name both folders.")
    status = service.store._demo_state(demo_id)
    check("rejection state preserved", status["state"] == "rejected", status)

    revised = service.submit(ask_payload(
        service, demo_id,
        question="Which folder should receive report.xlsx: northwind or contoso?"))
    check("revision two after rejection", revised["demo_revision"] == 2)
    approve(service, revised, "reviewer.one", "Reviewer One")
    approve(service, revised, "reviewer.two", "Reviewer Two")
    result = service.accept(demo_id)
    check("revised demo accepted", result["ok"] is True,
          [stage for stage in result["stages"] if not stage["ok"]])
    state = service.store._demo_state(demo_id)
    check("accepted revision two", state["state"] == "accepted", state)
    check("rejection history remains",
          len(service.store.rejections(demo_id)) == 1)


def test_refusal_and_no_tool_cards() -> None:
    print("\n[other scenario cards]")
    service = fresh("other-cards")
    boot = service.bootstrap()
    by_id = {row["spec_id"]: row for row in boot["scenarios"]}
    check("no_tool pilot minimum", by_id["s-test-notool"]["pilot_minimum"] == 7)
    check("no_tool v7 floor", by_id["s-test-notool"]["v7_floor"] == 126)
    check("refusal pilot minimum", by_id["s-test-refuse"]["pilot_minimum"] == 4)
    check("refusal v7 floor", by_id["s-test-refuse"]["v7_floor"] == 42)
    check("refusal difficulty careful",
          by_id["s-test-refuse"]["difficulty"] == "Careful",
          by_id["s-test-refuse"]["difficulty"])


def test_human_errors() -> None:
    print("\n[human errors]")
    rows = S.humanize_errors([
        "missing_author_identity",
        "secret:private_key",
        "finish_not_terminal",
        "something_unmapped",
    ])
    check("four human errors", len(rows) == 4)
    check("identity message readable",
          "identity" in rows[0]["message"].lower(), rows[0]["message"])
    check("secret message readable",
          "secret" in rows[1]["message"].lower(), rows[1]["message"])
    check("technical code preserved", rows[2]["code"] == "finish_not_terminal")


def test_real_store_unchanged(before: list[tuple[str, int, str]]) -> None:
    print("\n[real store unchanged]")
    after = fingerprint(REAL_STORE)
    check("real controlled store byte-identical", before == after,
          f"{len(before)} files before, {len(after)} after")


def main() -> int:
    before = fingerprint(REAL_STORE)
    test_bootstrap()
    test_submission_gates()
    test_review_independence()
    test_one_person_cannot_double_approve()
    test_rejection_and_revision()
    test_refusal_and_no_tool_cards()
    test_human_errors()
    test_real_store_unchanged(before)
    print(f"\n{len(FAILS)} failure(s)")
    if FAILS:
        print("failed: " + ", ".join(FAILS))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
