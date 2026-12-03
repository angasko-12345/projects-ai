"""Fail-closed licence and provenance resolution (Phase 10A).

A Hugging Face licence field is *evidence about what the uploader declared*, not
proof that the uploader had the right to license the content. This module
therefore never turns a dataset card into permission on its own. A dataset can be
stamped ``APPROVED`` only when all of the following exist in
``data/dataset_decisions.json``:

* an explicit recorded decision made by a human (``decision``);
* a pinned revision (``revision``);
* at least one evidence reference (``evidence[].url`` + ``recorded_at``);
* a catalogue row whose declared licence and revision agree with the decision.

Every failure is an exception, never a warning. The hard invariant is that a
dataset whose declared licence is ``other`` can never be approving, even if the
decision file says so.

The module is a leaf: no network, no GPU, no writes, no subprocess.
"""
from __future__ import annotations

import json
import os
from typing import Any

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(PROJECT_ROOT, "data")
DECISIONS_PATH = os.path.join(DATA_DIR, "dataset_decisions.json")
SUPPLEMENT_PATH = os.path.join(DATA_DIR, "catalog_supplement.json")

APPROVING = ("APPROVED", "APPROVED_WITH_CONDITIONS")
STATUSES = (
    "APPROVED",
    "APPROVED_WITH_CONDITIONS",
    "QUARANTINE",
    "REJECTED",
    "RESEARCH_ONLY",
    "NEEDS_HUMAN_REVIEW",
    "NOT_INGESTED",
    "UNKNOWN",
)


class LicenseError(RuntimeError):
    """Base class for every fail-closed licence/provenance failure."""


class CatalogMissError(LicenseError):
    """The dataset has no catalogue row, so its licence cannot be checked."""


class ProvenanceError(LicenseError):
    """A decision, pinned revision, or evidence reference is missing."""


class LicenseMismatchError(LicenseError):
    """Declared licence, requested licence, revision, or 'other' invariant failed."""


class QuarantineError(LicenseError):
    """A quarantined dataset was asked to enter a training corpus."""


# ---------------------------------------------------------------------------
# normalisation
# ---------------------------------------------------------------------------

_ALIASES = {
    "apache-2.0": "apache-2.0",
    "apache 2.0": "apache-2.0",
    "apache_2_0": "apache-2.0",
    "apache2": "apache-2.0",
    "mit": "mit",
    "mit-license": "mit",
    "cc-by-4.0": "cc-by-4.0",
    "cc by 4.0": "cc-by-4.0",
    "cc-by-sa-4.0": "cc-by-sa-4.0",
    "cc0-1.0": "cc0-1.0",
    "bsd-2-clause": "bsd-2-clause",
    "bsd-3-clause": "bsd-3-clause",
    "isc": "isc",
    "gpl-2.0-only": "gpl-2.0-only",
    "gpl-3.0-only": "gpl-3.0-only",
    "agpl-3.0-only": "agpl-3.0-only",
    "lgpl": "lgpl",
    "apache-1.0": "apache-1.0",
    "cc-by-nc-4.0": "cc-by-nc-4.0",
    "cc-by-nc-sa-4.0": "cc-by-nc-sa-4.0",
    "other": "other",
    "unknown": None,
    "none": None,
    "": None,
}


def normalize_license(value: Any) -> str | None:
    """Return a canonical licence id, or ``None`` when nothing was declared.

    ``other`` is preserved as ``other``. It is not a licence id and must never be
    treated as one: callers compare it to the approving set and fail closed.
    """
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    # "License: MIT" or a leading dash from a malformed README line.
    if ":" in text:
        text = text.split(":", 1)[1].strip()
    text = text.lstrip("-* ").strip()
    if text in _ALIASES:
        return _ALIASES[text]
    # Tolerate trailing qualifiers such as "mit (see below)".
    for alias, canonical in _ALIASES.items():
        if text.startswith(alias):
            return canonical
    return text


# ---------------------------------------------------------------------------
# loading
# ---------------------------------------------------------------------------


def _temp_root() -> str:
    """Approved temp root without creating anything."""
    env = os.environ.get("SMF_TMP")
    if env:
        return env
    if os.name == "nt":
        return r"D:\tmp\small-model-fleet"
    if os.path.isdir("/kaggle"):
        return "/kaggle/working"
    return "/tmp"


def default_catalog_path() -> str | None:
    explicit = os.environ.get("SMF_CATALOG")
    if explicit:
        return explicit
    candidate = os.path.join(_temp_root(), "phase-8-v4-distillation", "DATASET_CATALOG.json")
    return candidate if os.path.exists(candidate) else None


def load_decisions(path: str | None = None) -> dict:
    path = path or os.environ.get("SMF_DECISIONS") or DECISIONS_PATH
    if not os.path.exists(path):
        raise ProvenanceError(f"decision registry is missing: {path}")
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or "datasets" not in data:
        raise ProvenanceError(f"malformed decision registry: {path}")
    if not isinstance(data["datasets"], dict) or not data["datasets"]:
        raise ProvenanceError(f"decision registry has no datasets: {path}")
    for ds_id, entry in data["datasets"].items():
        if not isinstance(entry, dict):
            raise ProvenanceError(f"decision for {ds_id} is not an object")
        if entry.get("decision") not in STATUSES:
            raise ProvenanceError(f"decision for {ds_id} has invalid status {entry.get('decision')!r}")
        if entry.get("decision") in APPROVING and normalize_license(entry.get("declared_license")) == "other":
            raise LicenseMismatchError(f"{ds_id}: licence 'other' cannot be approving")
    return data


def _load_supplement(path: str | None = None) -> list[dict]:
    path = path or SUPPLEMENT_PATH
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    rows = data.get("datasets") if isinstance(data, dict) else data
    return list(rows or [])


def load_catalog(base_path: str | None = None, supplement_path: str | None = None) -> dict[str, dict]:
    """Load the generated catalogue plus the pinned supplement, keyed by id.

    The supplement is authoritative for sources the generated catalogue never
    saw. If both contain a row, their revision and licence must agree.
    """
    rows: list[dict] = []
    base_path = base_path or default_catalog_path()
    if base_path and os.path.exists(base_path):
        with open(base_path, encoding="utf-8") as fh:
            data = json.load(fh)
        rows.extend(data if isinstance(data, list) else data.get("datasets") or [])
    supplement = _load_supplement(supplement_path)
    rows.extend(supplement)
    catalog: dict[str, dict] = {}
    for row in rows:
        ds_id = row.get("id")
        if not ds_id:
            continue
        if ds_id in catalog:
            prev = catalog[ds_id]
            if normalize_license(prev.get("license")) != normalize_license(row.get("license")):
                raise LicenseMismatchError(
                    f"{ds_id}: catalogue and supplement disagree on licence "
                    f"({prev.get('license')!r} vs {row.get('license')!r})"
                )
            if prev.get("revision") and row.get("revision") and prev["revision"] != row["revision"]:
                raise LicenseMismatchError(
                    f"{ds_id}: catalogue and supplement disagree on revision "
                    f"({prev['revision']!r} vs {row['revision']!r})"
                )
        catalog[ds_id] = row
    # Fail closed view: a row whose declared licence is 'other' can never show
    # up as approving. The generated Phase 8 catalogue predates this rule, so
    # correct it in the merged copy the builders see (Phase 8 files untouched).
    for row in catalog.values():
        if normalize_license(row.get("license")) == "other" and row.get("license_status") in APPROVING:
            row["license_status"] = "QUARANTINE"
            row.setdefault("license_evidence", {})["fail_closed_reason"] = (
                "declared 'other'; corrected to QUARANTINE by Phase 10A load_catalog"
            )
    return catalog


# ---------------------------------------------------------------------------
# resolution
# ---------------------------------------------------------------------------


def _check_evidence(ds_id: str, entry: dict) -> list[dict]:
    evidence = entry.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        raise ProvenanceError(f"{ds_id}: no evidence reference recorded")
    clean = []
    for item in evidence:
        if not isinstance(item, dict) or not item.get("url") or not item.get("recorded_at"):
            raise ProvenanceError(f"{ds_id}: evidence entry needs url and recorded_at")
        clean.append({"url": item["url"], "recorded_at": item["recorded_at"],
                      "kind": item.get("kind", "declared_license")})
    return clean


def resolve(dataset_id: str, revision: str | None = None,
            requested_license: Any = None,
            catalog: dict[str, dict] | None = None,
            decisions: dict | None = None) -> dict:
    """Resolve one dataset to a decision, or raise.

    ``catalog=None`` skips the catalogue comparison (tests only). Builders must
    pass a catalogue; the audit tool always does.
    """
    decisions = decisions if decisions is not None else load_decisions()
    entry = (decisions.get("datasets") or {}).get(dataset_id)
    if entry is None:
        raise CatalogMissError(f"{dataset_id}: no explicit licence decision recorded")

    status = entry["decision"]
    declared = normalize_license(entry.get("declared_license"))
    pinned = entry.get("revision")

    if status != "NOT_INGESTED":
        if not pinned:
            raise ProvenanceError(f"{dataset_id}: decision has no pinned revision")
        if revision and str(revision) != str(pinned):
            raise ProvenanceError(
                f"{dataset_id}: revision {str(revision)[:12]!r} does not match pinned {str(pinned)[:12]!r}"
            )

    evidence = _check_evidence(dataset_id, entry)
    catalog_checked = False

    if catalog is not None:
        row = catalog.get(dataset_id)
        if row is None:
            raise CatalogMissError(f"{dataset_id}: not present in the dataset catalogue")
        catalog_checked = True
        row_license = normalize_license(row.get("license"))
        if row_license != declared:
            raise LicenseMismatchError(
                f"{dataset_id}: catalogue licence {row_license!r} != decision {declared!r}"
            )
        row_revision = row.get("revision")
        if row_revision and pinned and str(row_revision) != str(pinned):
            raise LicenseMismatchError(
                f"{dataset_id}: catalogue revision {str(row_revision)[:12]!r} != pinned {str(pinned)[:12]!r}"
            )

    if requested_license is not None:
        requested = normalize_license(requested_license)
        if requested != declared:
            raise LicenseMismatchError(
                f"{dataset_id}: requested licence {requested!r} != declared {declared!r}"
            )

    if declared == "other" and status in APPROVING:
        raise LicenseMismatchError(f"{dataset_id}: licence 'other' can never be approving")

    resolved_status = status
    if status in APPROVING and entry.get("human_review_required") and not entry.get("reviewed_at"):
        resolved_status = "NEEDS_HUMAN_REVIEW"

    return {
        "dataset_id": dataset_id,
        "revision": pinned,
        "declared_license": declared,
        "decision": status,
        "status": resolved_status,
        "conditions": list(entry.get("conditions") or []),
        "reason": entry.get("reason", ""),
        "evidence": evidence,
        "catalog_checked": catalog_checked,
        "human_review_required": bool(entry.get("human_review_required")),
        "reviewed_at": entry.get("reviewed_at"),
        "fixture": bool(entry.get("fixture")),
    }


def assert_trainable(dataset_id: str, revision: str | None = None,
                     requested_license: Any = None,
                     catalog: dict[str, dict] | None = None,
                     decisions: dict | None = None) -> dict:
    """Return the decision only if the dataset may enter train/val.

    Raises otherwise. This is the gate every builder must call before invoking an
    adapter.
    """
    decision = resolve(dataset_id, revision=revision, requested_license=requested_license,
                       catalog=catalog, decisions=decisions)
    if decision.get("fixture"):
        raise LicenseError(f"{dataset_id}: fixture decision cannot enter a real corpus")
    if decision["status"] == "QUARANTINE":
        raise QuarantineError(f"{dataset_id}: quarantined - {decision['reason']}")
    if decision["status"] not in APPROVING:
        raise LicenseError(f"{dataset_id}: status {decision['status']} is not trainable")
    return decision


# ---------------------------------------------------------------------------
# adapter-facing helpers
# ---------------------------------------------------------------------------


def validate_decision(decision: Any, revision: str, allow_fixture: bool = True) -> dict:
    """Validate a decision object handed to an ingestion adapter.

    Adapters no longer accept a bare licence string. They accept the object that
    ``resolve``/``assert_trainable`` produced, so the licence stamped on a record
    always has provenance.
    """
    if not isinstance(decision, dict):
        raise ProvenanceError("adapter requires a resolved licence decision object, not a string")
    if not decision.get("dataset_id"):
        raise ProvenanceError("licence decision has no dataset_id")
    if decision.get("decision") not in STATUSES:
        raise ProvenanceError(f"licence decision has invalid status {decision.get('decision')!r}")
    if decision["decision"] in APPROVING:
        if normalize_license(decision.get("declared_license")) == "other":
            raise LicenseMismatchError("licence 'other' can never be approving")
        if not decision.get("evidence"):
            raise ProvenanceError("approving decision has no evidence")
    if decision.get("revision") and revision and str(decision["revision"]) != str(revision):
        raise ProvenanceError(
            f"decision revision {str(decision['revision'])[:12]!r} != adapter revision {str(revision)[:12]!r}"
        )
    if decision.get("fixture") and not allow_fixture:
        raise LicenseError("fixture decision cannot be used by a builder")
    if decision["decision"] in APPROVING and decision.get("human_review_required") and not decision.get("reviewed_at"):
        raise LicenseError("human review is required before this decision can be used")
    return decision


def stamp(record: dict, decision: dict) -> dict:
    """Attach the licence string (compatibility) and the full decision (provenance)."""
    record["license"] = decision.get("declared_license")
    record["license_decision"] = {
        "dataset_id": decision["dataset_id"],
        "declared_license": decision.get("declared_license"),
        "status": decision.get("status") or decision.get("decision"),
        "revision": decision.get("revision"),
        "conditions": list(decision.get("conditions") or []),
        "reviewed_at": decision.get("reviewed_at"),
        "fixture": bool(decision.get("fixture")),
    }
    return record


# ---------------------------------------------------------------------------
# reporting helpers
# ---------------------------------------------------------------------------


def check_catalog_completeness(catalog: dict[str, dict], decisions: dict) -> list[str]:
    """Return trainable (approved, not human-review-gated) sources with no catalogue row.

    Quarantined sources are excluded: they cannot be ingested anyway, and their
    absence is part of their state, not a gap to close.
    """
    missing = []
    for ds_id, entry in (decisions.get("datasets") or {}).items():
        if entry.get("decision") == "NOT_INGESTED":
            continue
        if entry.get("decision") not in APPROVING or entry.get("human_review_required"):
            continue
        if ds_id not in catalog:
            missing.append(ds_id)
    return sorted(missing)


def approved_not_ingested(catalog: dict[str, dict], decisions: dict) -> list[str]:
    """Return catalogue ids that are approved but not yet ingested."""
    out = []
    for ds_id, row in catalog.items():
        entry = (decisions.get("datasets") or {}).get(ds_id)
        if row.get("license_status") in APPROVING and (entry is None or not entry.get("ingested")):
            out.append(ds_id)
    return sorted(out)


def reevaluate_catalog(rows: list[dict], decisions: dict) -> list[dict]:
    """Return a corrected copy of catalogue rows without mutating the original.

    Used by the Phase 10 audit: the generated Phase 8 catalogue is preserved, and
    the corrected view is written under the Phase 10 directory.
    """
    out = []
    for row in rows:
        row = dict(row)
        entry = (decisions.get("datasets") or {}).get(row.get("id"))
        if entry:
            row["license_decision"] = entry.get("decision")
            if entry.get("decision") in APPROVING:
                declared = normalize_license(entry.get("declared_license"))
                row["license_status"] = "QUARANTINE" if declared == "other" else entry["decision"]
            else:
                row["license_status"] = entry.get("decision")
            row["license"] = entry.get("declared_license")
        elif normalize_license(row.get("license")) == "other" and row.get("license_status") in APPROVING:
            # No recorded decision: fail closed instead of inheriting the bug.
            row["license_status"] = "QUARANTINE"
        out.append(row)
    return out


def fixture_decision(dataset_id: str, revision: str, declared_license: str = "mit") -> dict:
    """Test-only decision for synthetic fixtures.

    Builders reject ``fixture`` decisions, and the resolver refuses to approve a
    fixture whose declared licence is ``other``.
    """
    return {
        "dataset_id": f"fixture/{dataset_id}",
        "revision": revision,
        "declared_license": declared_license,
        "decision": "APPROVED",
        "status": "APPROVED",
        "conditions": [],
        "reason": "synthetic test fixture",
        "evidence": [{"url": f"fixture://{dataset_id}", "recorded_at": "1970-01-01T00:00:00Z",
                      "kind": "fixture"}],
        "catalog_checked": False,
        "human_review_required": False,
        "reviewed_at": "1970-01-01T00:00:00Z",
        "fixture": True,
    }
