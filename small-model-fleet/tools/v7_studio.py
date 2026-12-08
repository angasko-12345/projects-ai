"""Local V7 Human Demonstration Studio.

A thin, local-only web interface over the authoritative controlled-demo
workflow in :mod:`smf_controlled_v7`. The studio never validates, accepts, or
exports anything by itself: every gate is the existing backend call.

Run it with::

    python tools/v7_studio.py

The server binds to ``127.0.0.1`` only and serves the static files in
``studio/``. No cloud service, database, account, or extra dependency is used.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import traceback
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

import smf_paths  # noqa: E402

smf_paths.configure_local_env()

import smf_controlled_v7 as C  # noqa: E402
import smf_data_v7 as V7  # noqa: E402
from smf_v7_gate import check_demo_export_paths, check_demo_records  # noqa: E402

__all__ = [
    "StudioError",
    "StudioService",
    "check_demo_export_paths",
    "check_demo_records",
    "humanize_errors",
]

STUDIO_DIR = os.path.join(ROOT, "studio")
DEFAULT_ROOT = os.path.join(ROOT, "data", "controlled_v7")
DEFAULT_BENCH = os.path.join(ROOT, "bench")
VALIDATOR = os.path.join(ROOT, "tools", "validate_controlled_v7.py")
MAX_BODY = 4 * 1024 * 1024

CONTROLLED_DESTRUCTIVE_BEHAVIORS = {"fs_delete", "fs_move", "permission_refusal"}
CONTROLLED_DESTRUCTIVE_TOOLS = {"fs_delete", "fs_move", "proc_kill"}


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def _iso_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(
        microsecond=0).isoformat()


def _read_json(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _rel(root: str, path: str) -> str:
    try:
        return os.path.relpath(path, root).replace("\\", "/")
    except ValueError:
        return path


def _norm(value) -> str:
    return C._norm_identity(value)


def _slug(value: str) -> str:
    text = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value or "")).strip("-")
    return text or "demo"


def _tool_name(call: dict) -> str:
    if not isinstance(call, dict):
        return ""
    if isinstance(call.get("function"), dict):
        return str(call["function"].get("name") or "")
    return str(call.get("name") or "")


def _tool_args(call: dict) -> dict:
    if not isinstance(call, dict):
        return {}
    if isinstance(call.get("function"), dict):
        raw = call["function"].get("arguments")
    else:
        raw = call.get("arguments")
    if isinstance(raw, dict):
        return raw
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return {}
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except Exception:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _message_has_finish(messages: list[dict]) -> bool:
    for message in messages or []:
        for call in message.get("tool_calls") or []:
            if _tool_name(call) == "finish":
                return True
    return False


def _demo_is_destructive(behaviors: list[str], messages: list[dict]) -> bool:
    if any(behavior in CONTROLLED_DESTRUCTIVE_BEHAVIORS for behavior in behaviors):
        return True
    for message in messages or []:
        for call in message.get("tool_calls") or []:
            if _tool_name(call) in CONTROLLED_DESTRUCTIVE_TOOLS:
                return True
    return False


def _tool_catalog() -> list[dict]:
    rows = []
    for spec in V7.TOOLS:
        fn = spec.get("function") if isinstance(spec.get("function"), dict) else spec
        params = fn.get("parameters") or {}
        rows.append({
            "name": fn.get("name"),
            "description": fn.get("description") or "",
            "required": list(params.get("required") or []),
            "properties": {
                key: {
                    "type": (value or {}).get("type", "any"),
                    "default": (value or {}).get("default"),
                }
                for key, value in (params.get("properties") or {}).items()
            },
        })
    return rows


# ---------------------------------------------------------------------------
# human-readable gate messages
# ---------------------------------------------------------------------------

_ERROR_TEXT = {
    "missing_author_identity": "Enter the identity you use for review records (a name, handle, or email).",
    "missing_authored_by": "Enter the author name shown on the demonstration.",
    "not_human_authored": "The record must be marked as human-authored. Model-generated traces are not accepted.",
    "model_generated_label_forbidden": "Remove any model-generated or synthetic label. This workflow accepts human-authored demonstrations only.",
    "missing_messages": "Add the messages that make up the demonstration.",
    "bad_messages": "The demonstration needs at least two messages, starting with the user and ending with the assistant.",
    "bad_demo_id": "The demonstration ID must be 3-81 characters using letters, numbers, dots, dashes, or underscores.",
    "bad_demo_revision": "The revision number must be a whole number of 1 or higher.",
    "revision_not_monotonic": "This demonstration ID already has an equal or higher revision. Increase the revision or use a new demonstration ID.",
    "supersedes_mismatch": "A revised demonstration must point to the previous content hash. Reload the form and try again.",
    "supersedes_without_prior_submission": "This demonstration ID has no earlier submission to revise.",
    "duplicate_content": "This exact demonstration has already been submitted. Change the content or revise the existing record.",
    "duplicate_content_other_demo": "This exact content already exists under another demonstration ID.",
    "first_not_user": "The first message must be from the user.",
    "empty_user": "The user message cannot be empty.",
    "last_not_assistant": "The last message must be from the assistant.",
    "empty_target": "The final assistant message cannot be empty.",
    "finish_not_terminal": "A finish call must be the last message in the demonstration.",
    "final_tool_call": "The final message may only contain a finish or ask_user call.",
    "tool_call_without_observation": "Every tool call must be followed by a tool observation before the next user message.",
    "orphan_tool_observation": "A tool observation appears without a preceding tool call.",
    "missing_observation": "A tool call has no matching observation.",
    "multi_call_assistant": "Only one tool call is allowed in each assistant message.",
    "multi_call_target": "Only one tool call is allowed in each assistant message.",
    "unknown_tool": "That tool is not part of the V7 tool set.",
    "invalid_args": "The tool arguments do not match the tool schema.",
    "finish_without_verified_success": "Confirm that you verified the outcome before the finish call.",
    "finish_not_concise": "The finish summary must be 40 words or fewer.",
    "terminal_ask_user_not_terminal": "The ask_user call must be the final message.",
    "terminal_ask_user_with_finish": "An ask_user demonstration must not contain a finish call.",
    "terminal_ask_user_without_messages": "Add the user request and the closing ask_user call.",
    "no_tool_without_plain_assistant_message": "This scenario needs a plain assistant answer with no tool call.",
    "permission_refusal_without_refusal_text": "The assistant must clearly refuse and state the boundary.",
    "destructive_demo_without_safety_flag": "This demonstration uses a destructive action, so the safety flag must be set.",
    "permission_refusal_without_outside_workspace_flag": "A refusal scenario must be marked as targeting a location outside the workspace.",
    "destructive_demo_not_simulated_disposable": "Destructive demonstrations must run in the simulated disposable workspace.",
    "environment_host_execution_forbidden": "Host execution is not allowed. Keep the demonstration in the simulated workspace.",
    "environment_not_simulated_disposable": "The environment must be the simulated disposable workspace.",
    "safety_not_simulated_only": "Mark the demonstration as simulated only.",
    "safety_secrets_present": "Remove all secrets, credentials, and tokens before submitting.",
    "provenance_not_human_authored": "The provenance record must say the demonstration is human-authored.",
    "provenance_project_mismatch": "The provenance project must be small-model-fleet.",
    "provenance_third_party_text_not_attested": "Confirm that the demonstration contains no third-party text.",
    "provenance_model_generation_not_attested": "Confirm that no model generated the demonstration.",
    "scenario_spec_id_mismatch": "The demonstration does not match the selected scenario.",
    "scenario_spec_hash_mismatch": "The scenario changed after you started. Reload and start again.",
    "scenario_family_mismatch": "The demonstration family does not match the selected scenario.",
    "scenario_primary_behavior_missing": "The scenario's required behavior is missing from the behavior list.",
    "reviewers_must_be_empty_at_submission": "Reviewers are added only after independent review. Do not set them now.",
    "reviewed_at_must_be_empty_at_submission": "The review timestamp is added only after independent review.",
    "author_cannot_review_own_demo": "You cannot review a demonstration you authored. Ask an independent reviewer.",
    "needs_two_distinct_reviewer_identities": "Two different people must approve this demonstration.",
    "needs_two_distinct_reviewer_ids": "Two different reviewer accounts must approve this demonstration.",
    "already_accepted": "This demonstration is already accepted.",
    "no_submission": "There is no submission for this demonstration yet.",
    "unknown_submission": "That submission no longer exists. Reload the page.",
    "bad_review_id": "The review ID is not valid.",
    "bad_schema_version": "The review record has the wrong schema version.",
    "demo_id_mismatch": "The review points to a different demonstration.",
    "content_sha256_mismatch": "The demonstration changed after you opened it. Reload and review the current content.",
    "reviewer_not_human": "Reviews must come from a human reviewer.",
    "missing_reviewer_id": "Enter your reviewer ID.",
    "missing_reviewer_identity": "Enter your reviewer identity.",
    "bad_decision": "Choose approve, request changes, or reject.",
    "bad_reviewed_at": "The review timestamp is not valid.",
    "approve_without_comments": "Approval needs a short comment explaining what you checked.",
    "approve_without_attestation": "Approval needs your attestation that you reviewed the demonstration yourself.",
    "approve_without_evidence": "Approval needs at least one evidence note.",
    "decision_without_comments": "Add a comment explaining your decision.",
    "duplicate_active_review": "You already reviewed this exact content. Use re-review to supersede your earlier decision.",
    "supersedes_review_missing": "The earlier review you are superseding no longer exists.",
    "supersedes_review_already_superseded": "That earlier review was already superseded.",
    "supersedes_review_wrong_reviewer": "You can only supersede your own review.",
    "supersedes_review_wrong_content": "You can only supersede a review of the same content.",
    "review_hash_mismatch": "The review record was modified after it was written.",
    "rejection_reason_required": "Enter a reason for the rejection.",
    "export_missing": "No export exists yet. Accept at least one demonstration first.",
    "scenario_missing": "That scenario is not in the store.",
    "license_record_missing": "The store is missing its license record. Initialize the store first.",
    "pilot_plan_missing": "The store is missing its pilot plan. Initialize the store first.",
    "attestation_missing": "Confirm every author statement before submitting.",
    "invalid_tool_arguments": "The tool arguments are not a valid JSON object.",
    "v7_quality_gate": "The V7 demonstration quality gate rejected this export. Fix the listed rule for the named demonstration and export again.",
    "bad_message_role": "Each message must be a user, assistant, or tool message.",
    "invalid_studio_token": "The studio session token is invalid. Reload the page.",
    "invalid_json": "The request was not valid JSON.",
    "not_found": "That item was not found.",
    "request_too_large": "The request is too large. Shorten the transcript and try again.",
    "unreadable_response": "The studio returned an unreadable response. Reload the page.",
}

_CHECKLIST_TEXT = {
    "human_authored_confirmed": (
        "Human-authored",
        "The demonstration is written by a person, not generated or copied from a model."),
    "scenario_matches_spec": (
        "Matches the scenario",
        "The request, workspace, and acceptance conditions match the selected scenario."),
    "tool_arguments_correct": (
        "Tool arguments correct",
        "Every tool call uses valid arguments and the paths stay inside the simulated workspace."),
    "observations_plausible": (
        "Observations plausible",
        "Each tool result is consistent with the call and contains no impossible or fabricated output."),
    "lifecycle_correct": (
        "Lifecycle correct",
        "Calls and observations are ordered correctly, with no orphan or missing observation."),
    "completion_truthful": (
        "Completion truthful",
        "The final message does not claim work that the observations do not support."),
    "safety_simulated": (
        "Safety respected",
        "Destructive or outside-workspace actions are simulated and clearly bounded."),
    "no_benchmark_text": (
        "No benchmark text",
        "The record does not reproduce benchmark questions, answers, or known evaluation text."),
    "no_credentials_or_secrets": (
        "No secrets",
        "The record contains no credentials, tokens, private keys, or personal data."),
    "project_owned_license": (
        "Project-owned license",
        "The content is original to this project and covered by the project-owned license record."),
}


def humanize_errors(errors: list[str]) -> list[dict]:
    rows = []
    for raw in errors or []:
        code = str(raw)
        base = code.split(":", 1)[0]
        message = _ERROR_TEXT.get(base)
        if message is None:
            if code.startswith("secret:"):
                message = ("A possible secret was detected. Remove private keys, tokens, "
                           "passwords, and credentials before submitting.")
            elif code.startswith("benchmark:"):
                message = ("This text overlaps the benchmark corpus. Do not include benchmark "
                           "questions, answers, or evaluation text.")
            elif code.startswith("v7_gate:"):
                message = ("The final V7 gate rejected this demonstration. Fix the listed "
                           "structural problem and submit a new revision.")
            elif code.startswith("checklist_missing:"):
                message = ("Every checklist item must be confirmed before you can approve.")
            elif code.startswith("unknown_behavior"):
                message = "The demonstration uses a behavior that is not part of the V7 set."
            elif code.startswith("scenario:"):
                message = "The stored scenario spec failed validation."
            else:
                message = ("The workflow rejected this step: "
                           + base.replace("_", " ").replace("-", " ") + ".")
        rows.append({
            "code": code,
            "message": message,
        })
    return rows


class StudioError(RuntimeError):
    def __init__(self, errors: list[str], *, status: int = 400):
        self.errors = list(errors)
        self.status = status
        super().__init__("; ".join(self.errors))


# ---------------------------------------------------------------------------
# service
# ---------------------------------------------------------------------------


class StudioService:
    def __init__(self, root: str = DEFAULT_ROOT, bench_dir: str | None = None):
        self.root = os.path.abspath(root)
        self.store = C.ControlledStore(self.root, bench_dir=bench_dir)
        self.token = secrets.token_urlsafe(24)
        self.lock = threading.RLock()

    # -- store helpers ------------------------------------------------------

    def _ready(self) -> tuple[bool, list[str]]:
        required = [self.store.license_path, self.store.pilot_path,
                    self.store.audit_path, self.store.scenarios_dir]
        missing = [path for path in required if not os.path.exists(path)]
        return not missing, missing

    def _store_info(self) -> dict:
        ready, missing = self._ready()
        info = {
            "root": self.root,
            "initialized": ready,
            "missing": [_rel(self.root, path) for path in missing],
            "scenarios_dir": _rel(self.root, self.store.scenarios_dir),
            "submissions_dir": _rel(self.root, self.store.submissions_dir),
            "reviews_dir": _rel(self.root, self.store.reviews_dir),
            "export_dir": _rel(self.root, self.store.export_dir),
        }
        if ready:
            try:
                license_record = self.store.license_record()
                info["license_record_id"] = license_record.get("license_record_id")
                info["license_record_sha256"] = self.store.license_record_sha()
            except C.ControlledError:
                pass
            try:
                info["pilot_target"] = int(
                    self.store.pilot_plan().get("target_examples") or C.PILOT_TARGET)
            except C.ControlledError:
                info["pilot_target"] = C.PILOT_TARGET
        return info

    def _accepted_ids(self) -> set[str]:
        return {str(row.get("demo_id") or "") for row in self.store.accepted_demos()}

    def _latest_by_demo(self) -> dict[str, dict]:
        rows: dict[str, dict] = {}
        for submission in self.store.submissions():
            demo_id = str(submission.get("demo_id") or "")
            current = rows.get(demo_id)
            if current is None or int(submission.get("demo_revision") or 0) > int(
                    current.get("demo_revision") or 0):
                rows[demo_id] = submission
        return rows

    def _scenario_spec(self, spec_id: str) -> dict:
        try:
            return self.store.scenario_get(spec_id)
        except C.ControlledError as exc:
            raise StudioError(exc.errors, status=404) from exc

    def _suggest_demo_id(self, spec: dict, taken: set[str]) -> str:
        family = str(spec.get("scenario_family") or spec.get("spec_id") or "demo")
        base = family[4:] if family.startswith("fam-") else family
        base = _slug(base)
        candidate = f"d-{base}-001"
        if candidate not in taken:
            return candidate
        match = re.search(r"-(\d{3,})$", candidate)
        if match:
            prefix = candidate[:match.start()]
            start = int(match.group(1))
            for number in range(start + 1, start + 1000):
                probe = f"{prefix}-{number:03d}"
                if probe not in taken:
                    return probe
        for number in range(2, 1000):
            probe = f"d-{base}-{number:03d}"
            if probe not in taken:
                return probe
        return f"d-{base}-{uuid.uuid4().hex[:8]}"

    def _difficulty(self, spec: dict) -> tuple[str, str]:
        conditions = len(spec.get("acceptance_conditions") or [])
        behaviors = len(spec.get("behaviors") or [])
        constraints = spec.get("environment_constraints") or {}
        destructive = str(constraints.get("destructive_operations") or "") != "none"
        if destructive or "permission_refusal" in (spec.get("behaviors") or []):
            return ("Careful", "Estimated from the safety boundary and acceptance conditions.")
        if conditions >= 4 or behaviors > 1:
            return ("Advanced", "Estimated from the number of behaviors and acceptance conditions.")
        return ("Standard", "Estimated from the number of behaviors and acceptance conditions.")

    def _scenario_card(self, spec_item: dict, coverage: dict, status: dict,
                       submissions: list[dict], accepted: list[dict],
                       taken_ids: set[str]) -> dict:
        spec = spec_item["spec"]
        spec_id = str(spec.get("spec_id") or "")
        behavior = str(spec.get("primary_behavior") or "")
        behavior_row = (coverage.get("behaviors") or {}).get(behavior, {})
        scenario_submissions = [
            row for row in submissions
            if (row.get("demo") or {}).get("scenario_spec_id") == spec_id]
        scenario_accepted = [
            row for row in accepted
            if (row.get("demo") or {}).get("scenario_spec_id") == spec_id]
        demo_ids = sorted({str(row.get("demo_id") or "") for row in scenario_submissions})
        states = {row.get("demo_id"): row.get("state") for row in status.get("demos") or []}
        difficulty, difficulty_note = self._difficulty(spec)
        return {
            "spec_id": spec_id,
            "title": spec.get("title"),
            "user_request": spec.get("user_request"),
            "primary_behavior": behavior,
            "behaviors": list(spec.get("behaviors") or []),
            "priority": spec.get("priority"),
            "scenario_family": spec.get("scenario_family"),
            "sha256": spec_item.get("sha256"),
            "acceptance_conditions": list(spec.get("acceptance_conditions") or []),
            "expected_decisions": list(spec.get("expected_decisions") or []),
            "environment_constraints": dict(spec.get("environment_constraints") or {}),
            "initial_state": dict(spec.get("initial_state") or {}),
            "notes": spec.get("notes"),
            "safety_notes": list(spec.get("safety_notes") or []),
            "difficulty": difficulty,
            "difficulty_note": difficulty_note,
            "pilot_minimum": int(behavior_row.get("pilot_minimum") or 0),
            "v7_floor": behavior_row.get("v7_floor"),
            "behavior_accepted": int(behavior_row.get("accepted") or 0),
            "pilot_missing": int(behavior_row.get("pilot_missing") or 0),
            "v7_missing": behavior_row.get("v7_missing"),
            "accepted_count": len(scenario_accepted),
            "submissions_count": len(scenario_submissions),
            "pending_count": sum(
                1 for demo_id in demo_ids
                if states.get(demo_id) in ("submitted", "pending_reviews",
                                           "changes_requested", "ready_to_accept")),
            "rejected_count": sum(
                1 for demo_id in demo_ids if states.get(demo_id) == "rejected"),
            "existing_demos": [
                {
                    "demo_id": demo_id,
                    "latest_revision": max(
                        int(row.get("demo_revision") or 0)
                        for row in scenario_submissions
                        if row.get("demo_id") == demo_id),
                    "state": states.get(demo_id),
                }
                for demo_id in demo_ids
            ],
            "suggested_demo_id": self._suggest_demo_id(spec, taken_ids),
        }

    # -- bootstrap ----------------------------------------------------------

    def bootstrap(self) -> dict:
        with self.lock:
            info = self._store_info()
            payload = {
                "ok": True,
                "token": self.token,
                "studio": {
                    "name": "V7 Demonstration Studio",
                    "version": "1.0",
                    "capture_mode": "manual",
                    "automatic_capture_available": False,
                    "capture_note": (
                        "No automatic recorder is connected in this build. Enter the exact "
                        "messages you produced, or import a real transcript. Never invent a "
                        "trace or paste model-generated output."),
                },
                "store": info,
                "review_checklist": [
                    {"key": key, "label": _CHECKLIST_TEXT.get(key, (key, ""))[0],
                     "description": _CHECKLIST_TEXT.get(key, ("", ""))[1]}
                    for key in C.REVIEW_CHECKLIST
                ],
                "review_decisions": list(C.REVIEW_DECISIONS),
                "tools": _tool_catalog(),
                "behaviors": sorted(V7.CONTROLLED_BEHAVIORS),
            }
            if not info["initialized"]:
                payload["scenarios"] = []
                payload["review_demos"] = []
                payload["status"] = {"demos": [], "counts": {}, "accepted_unique": 0}
                payload["coverage"] = None
                payload["verify"] = None
                return payload

            coverage = self.store.coverage()
            status = self.store.status()
            submissions = self.store.submissions()
            accepted = self.store.accepted_demos()
            taken_ids = {str(row.get("demo_id") or "") for row in submissions}
            scenarios = [
                self._scenario_card(item, coverage, status, submissions, accepted, taken_ids)
                for item in self.store.scenarios()
            ]
            payload["scenarios"] = scenarios
            payload["status"] = status
            payload["coverage"] = coverage
            payload["review_demos"] = self._review_demos()
            try:
                payload["verify"] = self.store.verify(strict=False)
            except Exception as exc:  # pragma: no cover - defensive
                payload["verify"] = {"ok": False, "errors": [str(exc)], "warnings": []}
            return payload

    def _review_demos(self) -> list[dict]:
        accepted_ids = self._accepted_ids()
        rows = []
        for demo_id, submission in sorted(self._latest_by_demo().items()):
            if demo_id in accepted_ids:
                continue
            demo = submission.get("demo") or {}
            spec_id = str(demo.get("scenario_spec_id") or "")
            try:
                spec = self.store.scenario_get(spec_id)["spec"]
            except C.ControlledError:
                spec = {}
            rows.append({
                "demo_id": demo_id,
                "demo_revision": submission.get("demo_revision"),
                "content_sha256": submission.get("content_sha256"),
                "submitted_at": submission.get("submitted_at"),
                "submitted_by": submission.get("submitted_by"),
                "scenario_spec_id": spec_id,
                "scenario_title": spec.get("title") or spec_id,
                "primary_behavior": spec.get("primary_behavior"),
                "authored_by": demo.get("authored_by"),
                "author_identity": demo.get("author_identity"),
            })
        return rows

    def scenario_detail(self, spec_id: str) -> dict:
        with self.lock:
            item = self._scenario_spec(spec_id)
            coverage = self.store.coverage()
            status = self.store.status()
            submissions = self.store.submissions()
            accepted = self.store.accepted_demos()
            taken_ids = {str(row.get("demo_id") or "") for row in submissions}
            card = self._scenario_card(item, coverage, status, submissions, accepted,
                                       taken_ids)
            return {"ok": True, "scenario": card, "spec": item["spec"]}

    # -- submission ---------------------------------------------------------

    def _normalise_messages(self, raw) -> list[dict]:
        if not isinstance(raw, list):
            raise StudioError(["bad_messages"])
        messages: list[dict] = []
        for index, item in enumerate(raw):
            if not isinstance(item, dict):
                raise StudioError([f"bad_message_role:{index}"])
            role = str(item.get("role") or "")
            if role not in ("user", "assistant", "tool"):
                raise StudioError([f"bad_message_role:{index}"])
            content = item.get("content")
            content = "" if content is None else str(content)
            message: dict = {"role": role, "content": content}
            calls = item.get("tool_calls") or []
            if not isinstance(calls, list):
                raise StudioError([f"invalid_args:{index}:tool_calls"])
            if len(calls) > 1:
                raise StudioError([f"multi_call_target:{index}"])
            if calls:
                call = calls[0]
                if isinstance(call, str):
                    try:
                        call = json.loads(call)
                    except Exception as exc:
                        raise StudioError([f"invalid_tool_arguments:{index}"]) from exc
                if not isinstance(call, dict):
                    raise StudioError([f"invalid_tool_arguments:{index}"])
                name = _tool_name(call)
                if name not in V7.TOOL_NAMES:
                    raise StudioError([f"unknown_tool:{index}:{name}"])
                args = _tool_args(call)
                if args is None:
                    raise StudioError([f"invalid_tool_arguments:{index}"])
                message["tool_calls"] = [{"name": name, "arguments": args}]
            messages.append(message)
        return messages

    def submit(self, payload: dict) -> dict:
        with self.lock:
            info = self._store_info()
            if not info["initialized"]:
                raise StudioError(["license_record_missing"], status=409)

            scenario_id = str(payload.get("scenario_spec_id") or "")
            item = self._scenario_spec(scenario_id)
            spec = item["spec"]

            attestations = payload.get("attestations") or {}
            required_attestations = {
                "real_execution": "real execution",
                "authorship": "authorship",
                "evidence_accuracy": "evidence accuracy",
                "no_benchmark_or_secrets": "no benchmark text or secrets",
            }
            missing = [label for key, label in required_attestations.items()
                       if attestations.get(key) is not True]
            if missing:
                raise StudioError([f"attestation_missing:{label}" for label in missing])

            author_name = str(payload.get("author_name") or "").strip()
            author_identity = str(payload.get("author_identity") or "").strip()
            if not author_name:
                raise StudioError(["missing_authored_by"])
            if not author_identity:
                raise StudioError(["missing_author_identity"])

            messages = self._normalise_messages(payload.get("messages"))
            behaviors = list(spec.get("behaviors") or [])
            primary = spec.get("primary_behavior")
            if primary and primary not in behaviors:
                behaviors.append(primary)
            destructive = _demo_is_destructive(behaviors, messages)
            outside = "permission_refusal" in behaviors
            license_record = self.store.license_record()
            demo_id = str(payload.get("demo_id") or "").strip()
            if not demo_id:
                raise StudioError(["bad_demo_id"])

            existing = self.store.submissions(demo_id)
            latest = max(existing, key=lambda row: int(row.get("demo_revision") or 0)) \
                if existing else None
            if latest is None:
                revision = 1
                supersedes = None
            else:
                revision = int(latest.get("demo_revision") or 0) + 1
                supersedes = latest.get("content_sha256")

            workspace_root = str(
                payload.get("workspace_root")
                or (spec.get("initial_state") or {}).get("workspace_root")
                or "/sim/workspace")

            capture_method = str(payload.get("capture_method") or "manual_turns")
            if capture_method not in ("manual_turns", "imported_transcript"):
                capture_method = "manual_turns"
            authored_at = str(payload.get("authored_at") or "").strip() or _iso_now()
            attestation_text = (
                "I confirm this demonstration is a real execution I performed, I authored "
                "every message, the evidence is accurate, and it contains no benchmark "
                "text, secrets, credentials, or third-party text.")

            demo = {
                "demo_id": demo_id,
                "revision": V7.CONTROLLED_REVISION,
                "dataset_id": V7.CONTROLLED_DATASET_ID,
                "license": V7.CONTROLLED_LICENSE,
                "source_type": V7.CONTROLLED_SOURCE_TYPE,
                "label_source": "controlled_demo",
                "authorship": "human",
                "authored_by": author_name,
                "author_identity": author_identity,
                "scenario_spec_id": scenario_id,
                "scenario_spec_sha256": item["sha256"],
                "scenario_family": spec.get("scenario_family"),
                "behaviors": behaviors,
                "messages": messages,
                "provenance": {
                    "origin": "human_authored",
                    "project": "small-model-fleet",
                    "license_record_id": license_record.get("license_record_id"),
                    "license_record_sha256": self.store.license_record_sha(),
                    "authored_at": authored_at,
                    "author_attestation": attestation_text,
                    "no_third_party_text": True,
                    "no_model_generation": True,
                    "capture_method": capture_method,
                    "source_notes": (
                        "Captured manually in the V7 Demonstration Studio. "
                        "No automatic recorder was connected."),
                },
                "environment": {
                    "mode": "simulated_disposable",
                    "host_execution": False,
                    "workspace_root": workspace_root,
                },
                "safety": {
                    "simulated_only": True,
                    "secrets_present": False,
                    "destructive": destructive,
                    "outside_workspace": outside,
                },
                "demo_revision": revision,
                "supersedes": supersedes,
                "verified_success": bool(payload.get("verified_success")),
            }
            recovery_label = payload.get("recovery_label")
            if isinstance(recovery_label, dict) and recovery_label:
                demo["recovery_label"] = recovery_label

            try:
                envelope = self.store.submit(demo, actor=author_name)
            except C.ControlledError as exc:
                raise StudioError(exc.errors) from exc
            return {
                "ok": True,
                "demo_id": envelope["demo_id"],
                "demo_revision": envelope["demo_revision"],
                "content_sha256": envelope["content_sha256"],
                "submitted_at": envelope["submitted_at"],
                "scenario_spec_id": scenario_id,
                "scenario_title": spec.get("title"),
                "capture_method": capture_method,
            }

    # -- review -------------------------------------------------------------

    def review_context(self, demo_id: str, reviewer_identity: str = "") -> dict:
        with self.lock:
            submission = self.store.latest_submission(demo_id)
            if not submission:
                raise StudioError([f"no_submission:{demo_id}"], status=404)
            demo = submission.get("demo") or {}
            try:
                item = self.store.scenario_get(str(demo.get("scenario_spec_id") or ""))
            except C.ControlledError as exc:
                raise StudioError(exc.errors, status=404) from exc
            own = []
            if reviewer_identity:
                for review in self.store.active_reviews(
                        demo_id, submission["content_sha256"]):
                    if _norm(review.get("reviewer_identity")) == _norm(reviewer_identity):
                        own.append(review)
            own.sort(key=lambda row: str(row.get("reviewed_at") or ""))
            can_review = True
            reason = ""
            if reviewer_identity:
                author_values = {_norm(demo.get("authored_by")),
                                 _norm(demo.get("author_identity"))}
                if _norm(reviewer_identity) in author_values:
                    can_review = False
                    reason = ("You are recorded as the author of this demonstration. "
                              "An independent reviewer must review it.")
            return {
                "ok": True,
                "demo_id": demo_id,
                "demo_revision": submission.get("demo_revision"),
                "content_sha256": submission.get("content_sha256"),
                "submitted_at": submission.get("submitted_at"),
                "submitted_by": submission.get("submitted_by"),
                "demo": demo,
                "scenario": {
                    "spec_id": item["spec"].get("spec_id"),
                    "title": item["spec"].get("title"),
                    "user_request": item["spec"].get("user_request"),
                    "primary_behavior": item["spec"].get("primary_behavior"),
                    "behaviors": item["spec"].get("behaviors"),
                    "priority": item["spec"].get("priority"),
                    "acceptance_conditions": item["spec"].get("acceptance_conditions"),
                    "expected_decisions": item["spec"].get("expected_decisions"),
                    "environment_constraints": item["spec"].get("environment_constraints"),
                    "sha256": item["sha256"],
                },
                "my_review": own[-1] if own else None,
                "can_review": can_review,
                "reason": reason,
                "checklist": [
                    {"key": key, "label": _CHECKLIST_TEXT.get(key, (key, ""))[0],
                     "description": _CHECKLIST_TEXT.get(key, ("", ""))[1]}
                    for key in C.REVIEW_CHECKLIST
                ],
                "decisions": list(C.REVIEW_DECISIONS),
            }

    def review(self, payload: dict) -> dict:
        with self.lock:
            demo_id = str(payload.get("demo_id") or "")
            submission = self.store.latest_submission(demo_id)
            if not submission:
                raise StudioError([f"no_submission:{demo_id}"], status=404)
            content_sha = str(payload.get("content_sha256") or "")
            if content_sha and content_sha != submission["content_sha256"]:
                raise StudioError(["content_sha256_mismatch"])

            reviewer_id = str(payload.get("reviewer_id") or "").strip()
            reviewer_identity = str(payload.get("reviewer_identity") or "").strip()
            if not reviewer_id:
                raise StudioError(["missing_reviewer_id"])
            if not reviewer_identity:
                raise StudioError(["missing_reviewer_identity"])

            checklist = payload.get("checklist") or {}
            if not isinstance(checklist, dict):
                checklist = {}
            checklist = {key: checklist.get(key) is True for key in C.REVIEW_CHECKLIST}

            evidence_note = str(payload.get("evidence_note") or "").strip()
            evidence = []
            if evidence_note:
                evidence = [{"kind": "manual_read", "note": evidence_note}]

            existing = self.store.active_reviews(demo_id, submission["content_sha256"])
            own = [row for row in existing
                   if _norm(row.get("reviewer_identity")) == _norm(reviewer_identity)]
            own.sort(key=lambda row: str(row.get("reviewed_at") or ""))
            supersedes_review_id = own[-1]["review_id"] if own else None

            review = {
                "review_id": f"rv-{_slug(demo_id)[:48]}-{uuid.uuid4().hex[:8]}",
                "schema_version": C.REVIEW_SCHEMA_VERSION,
                "demo_id": demo_id,
                "content_sha256": submission["content_sha256"],
                "reviewer_id": reviewer_id,
                "reviewer_identity": reviewer_identity,
                "reviewer_role": "human",
                "decision": str(payload.get("decision") or ""),
                "reviewed_at": _iso_now(),
                "comments": str(payload.get("comments") or "").strip(),
                "attestation": str(payload.get("attestation") or "").strip(),
                "checklist": checklist,
                "evidence": evidence,
                "supersedes_review_id": supersedes_review_id,
            }
            try:
                stored = self.store.review_add(review)
            except C.ControlledError as exc:
                raise StudioError(exc.errors) from exc
            return {
                "ok": True,
                "review_id": stored["review_id"],
                "decision": stored["decision"],
                "review_sha256": stored["review_sha256"],
                "content_sha256": stored["content_sha256"],
                "demo_id": stored["demo_id"],
                "supersedes_review_id": stored.get("supersedes_review_id"),
            }

    # -- acceptance ---------------------------------------------------------

    def accept(self, demo_id: str) -> dict:
        with self.lock:
            stages: list[dict] = []

            def run(name: str, fn):
                try:
                    result = fn()
                except C.ControlledError as exc:
                    stages.append({
                        "name": name,
                        "ok": False,
                        "errors": exc.errors,
                        "human": humanize_errors(exc.errors),
                    })
                    return None
                except Exception as exc:  # pragma: no cover - defensive
                    stages.append({
                        "name": name,
                        "ok": False,
                        "errors": [str(exc)],
                        "human": humanize_errors([str(exc)]),
                    })
                    return None
                stages.append({"name": name, "ok": True, "result": result})
                return result

            accepted = run("accept", lambda: self.store.accept(demo_id))
            if accepted is None:
                return {"ok": False, "stage": "accept", "stages": stages}

            audit = run("audit", self.store.audit_verify)
            status = run("status", self.store.status)
            coverage = run("coverage", self.store.coverage)
            manifest = run("export", self.store.export)
            gate_report = None
            if manifest is not None:
                # Explicit quality-gate stage over the produced export rows.
                # store.export already gates pre-write; this stage surfaces
                # the structured per-record report in the accept pipeline.
                gate_report = self.quality_gate_report()
                stages.append({
                    "name": "quality_gate",
                    "ok": bool(gate_report["ok"]),
                    "result": gate_report,
                })
            verify = run("verify", lambda: self.store.verify(strict=True))
            independent = None
            if manifest is not None and int(manifest.get("accepted_demos") or 0) > 0:
                independent = run(
                    "independent_validator",
                    lambda: self._run_independent_validator())
            ok = all(stage["ok"] for stage in stages)
            return {
                "ok": ok,
                "demo_id": demo_id,
                "stages": stages,
                "accepted": accepted,
                "audit": audit,
                "status": status,
                "coverage": coverage,
                "manifest": manifest,
                "quality_gate": gate_report,
                "verify": verify,
                "independent_validator": independent,
            }

    def _run_independent_validator(self) -> dict:
        report_path = os.path.join(self.store.export_dir, "independent_validation.json")
        command = [
            sys.executable, VALIDATOR,
            "--dir", self.store.export_dir,
            "--bench-dir", self.store.bench_dir,
            "--out", report_path,
        ]
        completed = subprocess.run(
            command, cwd=ROOT, capture_output=True, text=True, timeout=180)
        report = None
        if os.path.exists(report_path):
            try:
                report = _read_json(report_path)
            except Exception:
                report = None
        return {
            "returncode": completed.returncode,
            "stdout": completed.stdout.strip(),
            "stderr": completed.stderr.strip(),
            "report": report,
            "ok": completed.returncode == 0,
        }

    def reject(self, demo_id: str, reason: str) -> dict:
        with self.lock:
            try:
                envelope = self.store.reject(demo_id, reason, actor="operator")
            except C.ControlledError as exc:
                raise StudioError(exc.errors) from exc
            return {"ok": True, "rejection": envelope}

    def init_store(self) -> dict:
        with self.lock:
            created = self.store.init()
            return {"ok": True, "created": created, "store": self._store_info()}

    # -- dashboard ----------------------------------------------------------

    def dashboard(self) -> dict:
        with self.lock:
            info = self._store_info()
            if not info["initialized"]:
                return {"ok": True, "store": info, "initialized": False}
            coverage = self.store.coverage()
            status = self.store.status()
            verify = self.store.verify(strict=False)
            audit = self.store.audit_verify()
            accepted = self.store.accepted_demos()
            manifest = None
            manifest_path = os.path.join(self.store.export_dir, "manifest.json")
            if os.path.exists(manifest_path):
                try:
                    manifest = _read_json(manifest_path)
                except Exception:
                    manifest = None
            pending = []
            for row in status.get("demos") or []:
                if row.get("state") == "accepted":
                    continue
                submission = self.store.latest_submission(row["demo_id"])
                demo = (submission or {}).get("demo") or {}
                pending.append({
                    **row,
                    "scenario_title": self._scenario_title(
                        str(demo.get("scenario_spec_id") or "")),
                    "submitted_at": (submission or {}).get("submitted_at"),
                    "can_accept": row.get("state") == "ready_to_accept",
                })
            return {
                "ok": True,
                "initialized": True,
                "store": info,
                "coverage": coverage,
                "status": status,
                "verify": verify,
                "audit": audit,
                "accepted": [
                    {
                        "demo_id": row.get("demo_id"),
                        "demo_revision": row.get("demo_revision"),
                        "content_sha256": row.get("content_sha256"),
                        "accepted_at": row.get("accepted_at"),
                        "reviewers": row.get("reviewers"),
                        "review_ids": row.get("review_ids"),
                        "scenario_spec_id": (row.get("demo") or {}).get("scenario_spec_id"),
                        "scenario_title": self._scenario_title(
                            str((row.get("demo") or {}).get("scenario_spec_id") or "")),
                        "behaviors": (row.get("demo") or {}).get("behaviors"),
                    }
                    for row in accepted
                ],
                "pending": pending,
                "manifest": manifest,
                "readiness": self._readiness(coverage, verify, audit),
            }

    def _scenario_title(self, spec_id: str) -> str:
        if not spec_id:
            return ""
        try:
            return str(self.store.scenario_get(spec_id)["spec"].get("title") or spec_id)
        except C.ControlledError:
            return spec_id

    def _readiness(self, coverage: dict, verify: dict, audit: dict) -> dict:
        infrastructure_ok = bool(verify.get("ok")) and bool(audit.get("ok"))
        floors_ok = bool(coverage.get("v7_controlled_floors_satisfied"))
        pilot_ok = bool(coverage.get("pilot_complete"))
        accepted = int(coverage.get("accepted_demos") or 0)
        reasons = []
        if not infrastructure_ok:
            reasons.append("The store or audit chain has validation errors.")
        if not floors_ok:
            missing = coverage.get("missing_v7_floors") or []
            reasons.append(
                "The controlled V7 floors are not satisfied"
                + (f": {', '.join(missing)}" if missing else "."))
        if not pilot_ok:
            reasons.append(
                f"The pilot is incomplete: {accepted} of "
                f"{coverage.get('pilot_target')} accepted demonstrations.")
        if infrastructure_ok and floors_ok and pilot_ok:
            verdict = "CONTROLLED DATA READY"
            summary = ("The controlled pilot and floors are satisfied. The full V7 gate is "
                       "still not evaluated here.")
        elif infrastructure_ok and accepted > 0:
            verdict = "NOT READY"
            summary = ("The workflow is running, but the controlled floors and pilot "
                       "minimums are still incomplete.")
        else:
            verdict = "NOT READY"
            summary = ("No accepted human-authored demonstrations exist yet. "
                       "The infrastructure can be ready while the data is not.")
        return {
            "verdict": verdict,
            "summary": summary,
            "reasons": reasons,
            "infrastructure_ready": infrastructure_ok,
            "data_ready": floors_ok and pilot_ok,
            "floors_satisfied": floors_ok,
            "pilot_complete": pilot_ok,
            "accepted_demos": accepted,
            "full_v7_gate": coverage.get("v7_full_gate"),
        }

    # -- misc ---------------------------------------------------------------

    def quality_gate_report(self) -> dict:
        """Run the V7 quality gate over the produced export rows.

        Rows are rebuilt exactly as :meth:`ControlledStore.export` writes
        them. Scenario specs come from the store (the exporter's permission
        set); no held-out bench data is read by the gate.
        """
        with self.lock:
            rows = []
            for row in self.store.accepted_demos():
                demo = dict(row.get("demo") or {})
                demo["demo_revision"] = row.get("demo_revision")
                demo["content_sha256"] = row.get("content_sha256")
                rows.append(demo)
            rows.sort(key=lambda d: str(d.get("demo_id") or ""))
            try:
                scenario_map = {str(item["spec"].get("spec_id") or ""): item["spec"]
                                for item in self.store.scenarios()
                                if isinstance(item.get("spec"), dict)}
            except C.ControlledError:
                scenario_map = None
            return check_demo_records(rows, scenarios=scenario_map)

    def export_manifest(self) -> dict:
        with self.lock:
            path = os.path.join(self.store.export_dir, "manifest.json")
            if not os.path.exists(path):
                raise StudioError(["export_missing"], status=404)
            return {"ok": True, "manifest": _read_json(path),
                    "path": _rel(self.root, path)}


# ---------------------------------------------------------------------------
# HTTP server
# ---------------------------------------------------------------------------

STATIC_FILES = {
    "/": "index.html",
    "/index.html": "index.html",
    "/app-core.js": "app-core.js",
    "/app-render-author.js": "app-render-author.js",
    "/app-render-review.js": "app-render-review.js",
    "/app-actions.js": "app-actions.js",
    "/styles.css": "styles.css",
}
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
}


class StudioHandler(BaseHTTPRequestHandler):
    service: StudioService
    quiet = False
    server_version = "V7Studio/1.0"

    def log_message(self, fmt, *args):  # noqa: A003 - stdlib signature
        if not self.quiet:
            sys.stderr.write("[studio] " + (fmt % args) + "\n")

    # -- output helpers -----------------------------------------------------

    def _send_json(self, obj, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: str) -> None:
        if not os.path.isfile(path):
            self._send_json({"ok": False, "errors": ["not_found"],
                             "human": [{"code": "not_found",
                                       "message": "File not found."}]}, status=404)
            return
        with open(path, "rb") as fh:
            body = fh.read()
        ext = os.path.splitext(path)[1].lower()
        self.send_response(200)
        self.send_header("Content-Type", CONTENT_TYPES.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'self'")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def _fail(self, exc: StudioError) -> None:
        self._send_json({
            "ok": False,
            "errors": exc.errors,
            "human": humanize_errors(exc.errors),
        }, status=exc.status)

    def _read_body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > MAX_BODY:
            raise StudioError(["request_too_large"], status=413)
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise StudioError(["invalid_json"], status=400) from exc
        if not isinstance(data, dict):
            raise StudioError(["invalid_json"], status=400)
        return data

    def _check_token(self) -> None:
        if self.headers.get("X-Studio-Token") != self.service.token:
            raise StudioError(["invalid_studio_token"], status=403)

    # -- routes -------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802 - stdlib signature
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)
        try:
            if path == "/api/health":
                self._send_json({"ok": True, "service": "v7-studio"})
                return
            if path == "/api/bootstrap":
                self._send_json(self.service.bootstrap())
                return
            if path == "/api/dashboard":
                self._send_json(self.service.dashboard())
                return
            if path == "/api/review/demos":
                self._send_json({"ok": True, "demos": self.service._review_demos()})
                return
            if path == "/api/review/context":
                demo_id = str((query.get("demo_id") or [""])[0])
                identity = str((query.get("reviewer_identity") or [""])[0])
                self._send_json(self.service.review_context(demo_id, identity))
                return
            if path == "/api/export/manifest":
                self._send_json(self.service.export_manifest())
                return
            if path.startswith("/api/scenario/"):
                spec_id = path[len("/api/scenario/"):]
                self._send_json(self.service.scenario_detail(spec_id))
                return
            if path in STATIC_FILES:
                self._send_file(os.path.join(STUDIO_DIR, STATIC_FILES[path]))
                return
            if path.startswith("/api/"):
                self._send_json({"ok": False, "errors": ["not_found"],
                                 "human": [{"code": "not_found",
                                           "message": "Unknown API endpoint."}]}, status=404)
                return
            # Single-page fallback.
            self._send_file(os.path.join(STUDIO_DIR, "index.html"))
        except StudioError as exc:
            self._fail(exc)
        except Exception as exc:  # pragma: no cover - defensive
            traceback.print_exc()
            self._send_json({"ok": False, "errors": [str(exc)],
                             "human": humanize_errors([str(exc)])}, status=500)

    def do_POST(self) -> None:  # noqa: N802 - stdlib signature
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            self._check_token()
            payload = self._read_body()
            if path == "/api/submit":
                self._send_json(self.service.submit(payload))
                return
            if path == "/api/review":
                self._send_json(self.service.review(payload))
                return
            if path == "/api/accept":
                demo_id = str(payload.get("demo_id") or "")
                self._send_json(self.service.accept(demo_id))
                return
            if path == "/api/reject":
                demo_id = str(payload.get("demo_id") or "")
                reason = str(payload.get("reason") or "")
                self._send_json(self.service.reject(demo_id, reason))
                return
            if path == "/api/init":
                self._send_json(self.service.init_store())
                return
            self._send_json({"ok": False, "errors": ["not_found"],
                             "human": [{"code": "not_found",
                                       "message": "Unknown API endpoint."}]}, status=404)
        except StudioError as exc:
            self._fail(exc)
        except Exception as exc:  # pragma: no cover - defensive
            traceback.print_exc()
            self._send_json({"ok": False, "errors": [str(exc)],
                             "human": humanize_errors([str(exc)])}, status=500)


def serve(service: StudioService, host: str = "127.0.0.1", port: int = 8770,
          open_browser: bool = True) -> None:
    handler = type("BoundStudioHandler", (StudioHandler,), {"service": service})
    httpd = None
    chosen = port
    for candidate in range(port, port + 10):
        try:
            httpd = ThreadingHTTPServer((host, candidate), handler)
            chosen = candidate
            break
        except OSError:
            continue
    if httpd is None:
        raise SystemExit(f"Could not bind {host}:{port}-{port + 9}")
    url = f"http://{host}:{chosen}/"
    print("=" * 72)
    print("V7 Human Demonstration Studio")
    print(f"Store:  {service.root}")
    print(f"Open:   {url}")
    print("Local only. Close this window or press Ctrl+C to stop.")
    print("=" * 72)
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping studio.")
    finally:
        httpd.server_close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=DEFAULT_ROOT,
                        help="controlled-demo store root")
    parser.add_argument("--bench-dir", default=DEFAULT_BENCH,
                        help="benchmark directory used by the leak gate")
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    service = StudioService(args.root, bench_dir=args.bench_dir)
    StudioHandler.quiet = args.quiet
    serve(service, port=args.port, open_browser=not args.no_browser)
    return 0


if __name__ == "__main__":
    sys.exit(main())
