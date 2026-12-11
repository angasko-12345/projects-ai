"""Reproducibility record for an evaluation run (P0, R5).

Every functional report written by the runner contains the fields listed in the
plan's §7.6: what code ran (commit, branch, dirty state, working-tree
fingerprint including the *contents* of untracked files), what data it ran on
(dataset version and per-file SHA-256), where it ran (Python, OS, packages), how
it was configured (flags, thresholds, seed), the per-suite results with their
failures, and a final verdict.

:func:`fingerprint` hashes everything that must be identical for two runs to
count as the same evidence. It deliberately excludes ``generated_at_utc`` and
any duration field, so a repeated run on the same commit, dataset, config and
seed produces the same fingerprint.
"""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path
from typing import Any

REPORT_VERSION = 1

#: Packages worth recording. Missing entries are recorded as None rather than
#: omitted, so an environment change is visible instead of invisible.
TRACKED_PACKAGES = (
    "PySide6",
    "sympy",
    "matplotlib",
    "psutil",
    "pypdf",
    "pyttsx3",
    "pytest",
    "ruff",
)

#: Fields that describe *when* a run happened and must not affect its fingerprint.
VOLATILE_KEYS = frozenset({"generated_at_utc", "duration_ms", "duration_s"})


# -- helpers -----------------------------------------------------------------
def utc_timestamp() -> str:
    """ISO-8601 UTC timestamp with a trailing Z, second precision."""

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    """SHA-256 of a file's contents."""

    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git(root: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):  # pragma: no cover - no git
        return ""
    return result.stdout if result.returncode == 0 else ""


def _parse_porcelain(payload: str) -> list[tuple[str, str]]:
    """Parse ``git status --porcelain -z`` into ``(status, path)`` pairs."""

    entries: list[tuple[str, str]] = []
    fields = payload.split("\0")
    index = 0
    while index < len(fields):
        field = fields[index]
        index += 1
        if len(field) < 4:
            continue
        status = field[:2]
        path = field[3:]
        entries.append((status, path))
        # Renames and copies carry the original path as the next field.
        if status[0] in {"R", "C"} or status[1] in {"R", "C"}:
            index += 1
    return entries


def project_prefix(root: Path) -> str:
    """Path of ``root`` relative to the git repository root, with a trailing /."""

    prefix = _git(root, "rev-parse", "--show-prefix").strip()
    return prefix


@dataclass(slots=True)
class RepositoryState:
    """What code the run used."""

    commit: str
    branch: str
    dirty: bool
    dirty_files: int
    working_tree_sha256: str
    paths: list[dict[str, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "commit": self.commit,
            "branch": self.branch,
            "dirty": self.dirty,
            "dirty_files": self.dirty_files,
            "working_tree_sha256": self.working_tree_sha256,
            "paths": self.paths,
        }


def repository_state(root: Path) -> RepositoryState:
    """Current commit plus a fingerprint of the working tree.

    The fingerprint covers, in sorted order: the tracked diff against HEAD and,
    for every untracked or newly added file inside the project, its path and the
    SHA-256 of its contents. Hashing names alone would make two different
    uncommitted runs look identical.
    """

    root = Path(root).resolve()
    commit = _git(root, "rev-parse", "HEAD").strip()
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
    prefix = project_prefix(root)
    # `--untracked-files=all` expands untracked directories into the files they
    # contain, so the fingerprint covers contents instead of a folder name.
    entries = [
        (status, path)
        for status, path in _parse_porcelain(
            _git(root, "status", "--porcelain", "-z", "--untracked-files=all")
        )
        if path.startswith(prefix)
    ]
    entries.sort(key=lambda item: item[1])

    parts: list[str] = []
    diff = _git(root, "diff", "HEAD", "--", ".")
    if diff:
        parts.append("diff:" + hashlib.sha256(diff.encode()).hexdigest())

    # ``path`` is repository-root relative, so resolve it from the repo root,
    # which is ``depth`` directories above the project root.
    depth = prefix.rstrip("/").count("/") + 1 if prefix else 0
    repo_root = root
    for _ in range(depth):
        repo_root = repo_root.parent

    paths: list[dict[str, str]] = []
    for status, path in entries:
        absolute = repo_root / path
        record = {"status": status, "path": path, "sha256": ""}
        if status.strip() in {"??", "A", "AM"} or status[0] == "A":
            try:
                record["sha256"] = sha256_file(absolute)
            except OSError:
                record["sha256"] = "unreadable"
            parts.append(f"new:{path}:{record['sha256']}")
        else:
            parts.append(f"changed:{path}:{status.strip()}")
        paths.append(record)

    fingerprint = hashlib.sha256("\n".join(parts).encode()).hexdigest()
    return RepositoryState(
        commit=commit,
        branch=branch,
        dirty=bool(entries),
        dirty_files=len(entries),
        working_tree_sha256=fingerprint,
        paths=paths,
    )


def environment() -> dict[str, Any]:
    """Interpreter, OS and dependency versions."""

    packages: dict[str, str | None] = {}
    for name in TRACKED_PACKAGES:
        try:
            packages[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            packages[name] = None
    return {
        "python": platform.python_version(),
        "python_full": sys.version.split()[0],
        "implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "system": platform.system(),
        "machine": platform.machine(),
        "packages": packages,
    }


def manifest_path(root: Path) -> Path:
    return Path(root) / "evaluation" / "datasets" / "manifest.json"


def load_manifest(root: Path) -> dict[str, Any]:
    """Read the dataset manifest (version, suites, gates)."""

    path = manifest_path(root)
    return json.loads(path.read_text(encoding="utf-8"))


def dataset_state(root: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """Per-file hashes for every declared dataset.

    A file whose hash is declared in the manifest must match it; a mismatch is a
    hard error because the report would otherwise claim a dataset it did not
    use. Files without a declared hash get theirs recorded.
    """

    root = Path(root)
    suites: dict[str, dict[str, Any]] = {}
    for name, spec in manifest.get("suites", {}).items():
        relative = spec["file"]
        path = root / relative
        if not path.exists():
            raise FileNotFoundError(f"dataset for suite {name!r} is missing: {relative}")
        digest = sha256_file(path)
        declared = spec.get("sha256")
        if declared and declared != digest:
            raise ValueError(
                f"dataset {relative} does not match its declared hash "
                f"({declared} != {digest}); refusing to report on it"
            )
        suites[name] = {
            "file": relative,
            "format": spec.get("format", "jsonl"),
            "sha256": digest,
            "cases": spec.get("cases"),
            "holdout": bool(spec.get("holdout", False)),
        }
    return {"version": manifest["dataset_version"], "suites": suites}


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    """Read a JSONL dataset, skipping blank lines only."""

    cases: list[dict[str, Any]] = []
    for number, line in enumerate(
        Path(path).read_text(encoding="utf-8").splitlines(), start=1
    ):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            payload = json.loads(stripped)
        except ValueError as error:
            raise ValueError(f"{path.name}:{number} is not valid JSON: {error}") from error
        if not isinstance(payload, dict):
            raise ValueError(f"{path.name}:{number} must be a JSON object")
        cases.append(payload)
    return cases


# -- report assembly ---------------------------------------------------------
def build_report(
    *,
    root: Path,
    mode: str,
    suites: list[dict[str, Any]],
    config: dict[str, Any],
    dataset: dict[str, Any],
    adaptations: list[dict[str, Any]] | None = None,
    regressions: list[dict[str, Any]] | None = None,
    notes: list[str] | None = None,
) -> dict[str, Any]:
    """Assemble the report dict described in the plan's §7.6."""

    repo = repository_state(Path(root))
    reports = list(regressions or [])
    # A frozen holdout is neither a pass nor a failure: it was not run. The
    # verdict only fails on suites that ran and missed a gate, or on a
    # regression against the recorded baseline.
    passed = all(
        suite.get("status") in {"pass", "held_out"} for suite in suites
    ) and not reports
    return {
        "report_version": REPORT_VERSION,
        "generated_at_utc": utc_timestamp(),
        "repository": repo.as_dict(),
        "dataset": dataset,
        "environment": environment(),
        "config": config,
        "mode": mode,
        "suites": suites,
        "adaptations": list(adaptations or []),
        "regressions": reports,
        "verdict": {"pass": passed, "regressions": reports},
        "notes": list(notes or []),
        "not_measured": [
            "open-ended natural language understanding",
            "interface rendering and interaction",
            "anything requiring network access (the application uses none)",
        ],
    }


def _strip_volatile(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _strip_volatile(item)
            for key, item in value.items()
            if key not in VOLATILE_KEYS
        }
    if isinstance(value, list):
        return [_strip_volatile(item) for item in value]
    return value


def fingerprint(report: dict[str, Any]) -> str:
    """SHA-256 of the report with timing fields removed.

    Two runs of the same commit, dataset, config and seed must produce the same
    fingerprint; a difference means the run is not the same evidence.
    """

    stable = _strip_volatile(report)
    stable.pop("generated_at_utc", None)
    payload = json.dumps(stable, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def write_json(path: Path, report: dict[str, Any]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(report)
    payload.setdefault("report_fingerprint", fingerprint(report))
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, default=str) + "\n",
        encoding="utf-8",
    )
    return path


def _format_metric(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def render_markdown(report: dict[str, Any]) -> str:
    """Human-readable companion to the JSON report."""

    repo = report["repository"]
    env = report["environment"]
    verdict = report["verdict"]
    lines = [
        f"# R-AGI evaluation report ({report['mode']})",
        "",
        f"- Verdict: **{'pass' if verdict['pass'] else 'FAIL'}**",
        f"- Generated: {report['generated_at_utc']}",
        f"- Report version: {report['report_version']}",
        f"- Fingerprint: `{report.get('report_fingerprint', '')}`",
        "",
        "## Repository",
        "",
        f"- Commit: `{repo['commit']}` on `{repo['branch']}`",
        f"- Dirty: {repo['dirty']} ({repo['dirty_files']} file(s))",
        f"- Working tree SHA-256: `{repo['working_tree_sha256']}`",
        "",
        "## Dataset",
        "",
        f"- Version: `{report['dataset']['version']}`",
        "",
        "| Suite data | File | SHA-256 |",
        "| --- | --- | --- |",
    ]
    for name, spec in sorted(report["dataset"]["suites"].items()):
        lines.append(f"| {name} | `{spec['file']}` | `{spec['sha256'][:16]}…` |")

    lines += [
        "",
        "## Environment",
        "",
        f"- Python {env['python']} ({env['implementation']})",
        f"- Platform: {env['platform']}",
        "- Packages: "
        + ", ".join(
            f"{name} {version or 'not installed'}"
            for name, version in sorted(env["packages"].items())
        ),
        "",
        "## Configuration",
        "",
        f"- Seed: {report['config'].get('seed')}",
        "- Flags: "
        + (
            ", ".join(
                f"{name}={value}"
                for name, value in sorted(report["config"].get("flags", {}).items())
            )
            or "none"
        ),
        "",
        "## Suites",
        "",
        "| Suite | Status | Cases | Metrics |",
        "| --- | --- | --- | --- |",
    ]
    for suite in report["suites"]:
        metrics = ", ".join(
            f"{key} {_format_metric(value)}"
            for key, value in sorted(suite["metrics"].items())
        )
        lines.append(
            f"| {suite['name']} | {suite['status']} | {suite['cases']} | {metrics} |"
        )

    failures = [
        (suite["name"], failure)
        for suite in report["suites"]
        for failure in suite.get("failures", [])
    ]
    lines += ["", "## Failures", ""]
    if failures:
        for suite_name, failure in failures:
            lines.append(f"- **{suite_name}**: {failure}")
    else:
        lines.append("None.")

    if report.get("regressions"):
        lines += ["", "## Regressions against the baseline", ""]
        for regression in report["regressions"]:
            label = f"{regression['suite']}.{regression['metric']}"
            if regression.get("baseline") is None:
                lines.append(
                    f"- {label}: not recorded in the baseline "
                    f"({regression.get('reason', 'missing')})"
                )
                continue
            # No "<" here: for a lower-is-better metric the regression is a rise.
            lines.append(
                f"- {label}: {_format_metric(regression['value'])} vs baseline "
                f"{_format_metric(regression['baseline'])}"
            )

    lines += ["", "## Adaptations", ""]
    if report.get("adaptations"):
        for adaptation in report["adaptations"]:
            lines.append(f"- {adaptation}")
    else:
        lines.append("None. No ranking weight was adjusted in this run.")

    lines += ["", "## Not measured by this report", ""]
    lines += [f"- {item}" for item in report.get("not_measured", [])]
    if report.get("notes"):
        lines += ["", "## Notes", ""]
        lines += [f"- {note}" for note in report["notes"]]
    lines.append("")
    return "\n".join(lines)


def write_markdown(path: Path, report: dict[str, Any]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    render = render_markdown(report)
    path.write_text(render + ("" if render.endswith("\n") else "\n"), encoding="utf-8")
    return path


def baseline_payload(report: dict[str, Any], phase: str) -> dict[str, Any]:
    """Condense a report into a baseline file for later ``--check`` runs."""

    return {
        "baseline_version": 1,
        "phase": phase,
        "dataset_version": report["dataset"]["version"],
        "generated_at_utc": report["generated_at_utc"],
        "gates": report["config"].get("gates", {}),
        "metrics": {
            suite["name"]: dict(suite["metrics"]) for suite in report["suites"]
        },
    }


__all__ = [
    "REPORT_VERSION",
    "RepositoryState",
    "baseline_payload",
    "build_report",
    "dataset_state",
    "environment",
    "fingerprint",
    "load_jsonl",
    "load_manifest",
    "manifest_path",
    "project_prefix",
    "render_markdown",
    "repository_state",
    "sha256_file",
    "utc_timestamp",
    "write_json",
    "write_markdown",
]
