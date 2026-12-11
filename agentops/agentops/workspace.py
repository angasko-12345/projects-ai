"""Non-Git sandbox workspaces: policy, estimation, sandboxing and copy-back.

A *git* target keeps the established behaviour byte-for-byte (isolated
``git worktree`` under ``<repo>/.agentops/worktrees``, merge on READY).  A
*non-Git* target instead gets a throwaway sandbox:

* the target tree is copied (minus hard exclusions and ``.gitignore``
  matches) into ``<target>/.agentops/sandboxes/<id>/workspace``;
* that workspace -- and only that workspace -- is ``git init``-ed with a
  repo-local identity and an initial snapshot commit, so every existing
  sandbox-unaware mechanism (planner no-modify snapshot, security prescan,
  verification, evidence collection) works inside it unchanged;
* AgentOps state stays at ``<target>/.agentops/state.sqlite``;
* on READY nothing is merged (there is nothing to merge into).  Instead a
  copy-back preview (filesystem diff against the copy-in hash manifest) is
  returned, and files are copied back only after explicit confirmation,
  per-file refusing any path whose target side changed since the snapshot.

Secrets decision (deliberate): ``.env*`` files are *skipped, not copied*.
An agent CLI is an external program that may send file contents to a
provider, and ``git worktree`` checkouts likewise never materialise ignored
``.env`` files, so copying them into a sandbox agents run in would widen
exposure for no benefit AgentOps controls.  Apps that genuinely need values
at verification time can receive them through the existing config
``pass_env`` mechanism (named environment variables handed to the child),
never through a copied secret file.  ``.env*`` paths are listed (names only,
in estimates/manifests) but their contents are never read, hashed, committed,
diffed, logged, or copied back; the sandbox ``.git/info/exclude`` also
carries ``.env*`` so even an ``.env`` an agent creates inside the sandbox is
never tracked by sandbox git.

Symlink decision: symlinks (files and directories) are never followed.  Any
symlink anywhere in the target is skipped and its relative path recorded --
following one could read or write outside the target the operator approved.

Registry: sandbox records live in ``<target>/.agentops/sandboxes.json``
(workflow id, sandbox/container and workspace paths, target, manifest path,
base commit).  No database schema is involved.  Like the Phase 3 in-process
active-workflow registry, cross-process liveness is a documented limitation:
a recovery pass in another process cannot tell a live in-process sandbox
from an interrupted one except through the active-workflow registry of the
store instance it runs on, so sweeps only ever remove sandboxes whose
workflow id was terminalised by that same recovery pass and is not marked
active on that store.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from uuid import uuid4

from .config import find_repository_root
from .git import GitError, GitWorktreeManager

#: Directories never copied into a sandbox (any level) and never counted in
#: an estimate: AgentOps' own state, nested repositories, and regenerable
#: build/vendor output.
EXCLUDED_DIRECTORY_NAMES = frozenset(
    {
        ".agentops",
        ".git",
        "node_modules",
        ".venv",
        "__pycache__",
        "target",
        "dist",
        "build",
    }
)

REGISTRY_NAME = "sandboxes.json"
MANIFEST_NAME = "manifest.json"

WARN_BYTES = 10 * 1024 * 1024
WARN_FILES = 500
HARD_BYTES = 50 * 1024 * 1024
HARD_FILES = 2500

#: Upper bound on directory entries one estimate/copy walk visits.  Hitting
#: it marks the estimate ``truncated``; policy tiers are then decided from
#: the entries actually observed (already far past every cap by then for
#: file-heavy trees), documented rather than silently guessed.
DEFAULT_MAX_WALK_ENTRIES = 100_000

_SANDBOX_USER_NAME = "AgentOps Sandbox"
_SANDBOX_USER_EMAIL = "agentops-sandbox@localhost"
_SANDBOX_BRANCH = "main"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _remove_tree(path: Path) -> None:
    """Remove a tree including Git's read-only object files (Windows).

    Plain ``shutil.rmtree`` cannot unlink git's 0444 objects on Windows and
    would silently strand the sandbox (``ignore_errors``) -- cleanup must
    actually happen, so permission errors clear the read-only bit and retry.
    """

    def _retry(function, target_path, _error):  # noqa: ANN001 - shutil callback shapes vary
        try:
            os.chmod(target_path, 0o700)
            function(target_path)
        except OSError:
            pass

    try:
        shutil.rmtree(path, onexc=_retry)  # Python 3.12+
    except TypeError:  # Python 3.11
        shutil.rmtree(path, onerror=lambda func, pth, exc: _retry(func, pth, exc))  # type: ignore[call-arg]


remove_tree = _remove_tree


# ---------------------------------------------------------------------------
# Errors (the GUI-lane seam: typed, carrying structured policy/preview data)
# ---------------------------------------------------------------------------


class WorkspaceError(RuntimeError):
    """Base for workspace/sandbox failures."""


class WorkspacePolicyError(WorkspaceError):
    """A policy decision that refuses or requires confirmation.

    Carries the originating :class:`PolicyDecision` (``decision``), its
    ``estimate`` and top-level ``listing`` so a GUI can render the exact
    confirmation surface without re-walking the target.
    """

    def __init__(self, message: str, decision: PolicyDecision) -> None:
        super().__init__(message)
        self.decision = decision

    @property
    def estimate(self) -> WorkspaceEstimate | None:
        return self.decision.estimate

    @property
    def listing(self) -> tuple[str, ...]:
        return self.decision.top_level_listing

    @property
    def tier(self) -> PolicyTier:
        return self.decision.tier

    def to_dict(self) -> dict[str, object]:
        return {"error": str(self), **self.decision.to_dict()}


class WorkspaceHardBlocked(WorkspacePolicyError):
    """Drive roots and ``%USERPROFILE%`` itself are never valid targets."""


class WorkspaceHardRefused(WorkspacePolicyError):
    """The estimate exceeds a hard cap (50 MiB / 2,500 files)."""


class WorkspaceConfirmationRequired(WorkspacePolicyError):
    """Explicit confirmation is required before proceeding."""


class CopyBackConfirmationRequired(WorkspaceError):
    """Copy-back was requested without explicit confirmation."""

    def __init__(self, preview: CopyBackPreview) -> None:
        self.preview = preview
        super().__init__(
            "Copy-back requires explicit confirmation: "
            f"{len(preview.entries)} changed file(s) in {preview.sandbox.path} "
            f"awaiting confirmation before copying into {preview.target}."
        )

    def to_dict(self) -> dict[str, object]:
        return {"error": str(self), **self.preview.to_dict()}


# Friendly aliases so callers can use either naming style.
HardBlockedWorkspaceError = WorkspaceHardBlocked
HardRefusedWorkspaceError = WorkspaceHardRefused
ConfirmationRequiredWorkspaceError = WorkspaceConfirmationRequired
WorkspaceBlockedError = WorkspaceHardBlocked


# ---------------------------------------------------------------------------
# Mode resolution
# ---------------------------------------------------------------------------


class WorkspaceMode(StrEnum):
    GIT = "git"
    NONGIT = "nongit"


@dataclass(frozen=True)
class WorkspaceResolution:
    """Where a target directory belongs: git root, or the directory itself."""

    mode: WorkspaceMode
    target: Path
    repository_root: Path | None = None

    @property
    def root(self) -> Path:
        return self.repository_root if self.repository_root is not None else self.target

    @property
    def is_git(self) -> bool:
        return self.mode is WorkspaceMode.GIT

    def to_dict(self) -> dict[str, object]:
        return {
            "mode": self.mode.value,
            "target": self.target.as_posix(),
            "repository_root": (
                self.repository_root.as_posix() if self.repository_root is not None else None
            ),
        }


def resolve_workspace_mode(directory: str | Path) -> WorkspaceResolution:
    """Classify ``directory`` with the existing git detection.

    Reuses ``config.find_repository_root`` (the pure-filesystem walk config
    resolution already uses): inside a Git repository the mode is ``git``
    and the target is that repository root; otherwise the mode is
    ``nongit`` and the target is the directory itself (resolved).
    """
    raw = Path(directory)
    try:
        resolved = raw.resolve()
    except OSError:
        resolved = raw.absolute()
    repository_root = find_repository_root(resolved)
    if repository_root is not None:
        return WorkspaceResolution(WorkspaceMode.GIT, repository_root, repository_root)
    return WorkspaceResolution(WorkspaceMode.NONGIT, resolved, None)


def detect_workspace_mode(directory: str | Path) -> WorkspaceMode:
    return resolve_workspace_mode(directory).mode


# ---------------------------------------------------------------------------
# .gitignore handling (target trees are not Git repositories, so the rules
# are honoured by a small matcher here instead of `git check-ignore`)
# ---------------------------------------------------------------------------


def _glob_to_regex(pattern: str) -> str:
    out: list[str] = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "*":
            if pattern[index : index + 2] == "**":
                if pattern[index : index + 3] == "**/":
                    out.append("(?:.*/)?")
                    index += 3
                    continue
                out.append(".*")
                index += 2
                continue
            out.append("[^/]*")
            index += 1
            continue
        if char == "?":
            out.append("[^/]")
            index += 1
            continue
        if char == "[":
            end = index + 1
            if end < len(pattern) and pattern[end] in "!^":
                end += 1
            if end < len(pattern) and pattern[end] == "]":
                end += 1
            while end < len(pattern) and pattern[end] != "]":
                end += 1
            if end >= len(pattern):
                out.append(re.escape(char))
                index += 1
                continue
            body = pattern[index + 1 : end]
            if body.startswith("!"):
                body = "^" + body[1:]
            out.append(f"[{body}]")
            index = end + 1
            continue
        out.append(re.escape(char))
        index += 1
    return "".join(out)


@dataclass(frozen=True)
class _GitignoreRule:
    base: str  # posix dir (relative to root, "" for root) the rule came from
    pattern: str
    negated: bool
    dir_only: bool
    anchored: bool
    regex: re.Pattern[str]

    def _matches_one(self, candidate: str) -> bool:
        if self.anchored:
            return self.regex.match(candidate) is not None
        # Unanchored patterns have no slash: they match any single path
        # component (a matching directory component ignores its subtree).
        return any(self.regex.match(part) is not None for part in candidate.split("/"))

    def matches(self, relpath: str, is_dir: bool = False) -> bool:
        if self.base:
            if relpath != self.base and not relpath.startswith(self.base + "/"):
                return False
            sub = relpath[len(self.base) + 1 :] if relpath != self.base else ""
            if not sub:
                return False
        else:
            sub = relpath
        parts = sub.split("/")
        # Ancestor prefixes are directories by construction, so a dir-only
        # pattern may match them; the full path may only match a dir-only
        # pattern when the path itself is a directory.
        for end in range(1, len(parts)):
            if self._matches_one("/".join(parts[:end])):
                return True
        if self.dir_only and not is_dir:
            return False
        return self._matches_one(sub)


def _parse_gitignore(text: str, base: str) -> list[_GitignoreRule]:
    rules: list[_GitignoreRule] = []
    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!")
        if negated:
            line = line[1:]
        elif line.startswith("\\!"):
            line = "!" + line[2:]
        elif line.startswith("\\#"):
            line = "#" + line[2:]
        if not line:
            continue
        dir_only = line.endswith("/")
        if dir_only:
            line = line[:-1]
        anchored = line.startswith("/") or "/" in line
        if line.startswith("/"):
            line = line[1:]
        if not line:
            continue
        rules.append(
            _GitignoreRule(
                base, line, negated, dir_only, anchored, re.compile(_glob_to_regex(line))
            )
        )
    return rules


def _is_ignored(relpath: str, is_dir: bool, rules: tuple[_GitignoreRule, ...]) -> bool:
    ignored = False
    for rule in rules:
        if rule.matches(relpath, is_dir):
            ignored = not rule.negated
    return ignored


def is_env_file(relpath: str | Path) -> bool:
    """True for ``.env*`` basenames (``.env``, ``.env.local``, ``.envrc``…)."""
    return Path(relpath).name.startswith(".env")


# ---------------------------------------------------------------------------
# Bounded estimate / copy walk
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EstimateEntry:
    relpath: str
    size: int

    def to_dict(self) -> dict[str, object]:
        return {"path": self.relpath, "size": self.size}


@dataclass(frozen=True)
class WorkspaceEstimate:
    """Exact accounted size of what a sandbox copy would carry.

    ``files`` may be supplied directly (unit tests feed fabricated entries);
    counts default to the entries.  ``.env*`` files and hard-excluded /
    gitignored paths are *not* entries -- they are not copied.
    """

    target: Path
    files: tuple[EstimateEntry, ...] = ()
    total_bytes: int | None = None
    file_count: int | None = None
    top_level_listing: tuple[str, ...] = ()
    skipped_symlinks: tuple[str, ...] = ()
    skipped_env_files: tuple[str, ...] = ()
    truncated: bool = False

    @property
    def accounted_bytes(self) -> int:
        return self.total_bytes if self.total_bytes is not None else sum(f.size for f in self.files)

    @property
    def accounted_files(self) -> int:
        return self.file_count if self.file_count is not None else len(self.files)

    def to_dict(self) -> dict[str, object]:
        return {
            "target": str(self.target),
            "file_count": self.accounted_files,
            "total_bytes": self.accounted_bytes,
            "top_level_listing": list(self.top_level_listing),
            "skipped_symlinks": list(self.skipped_symlinks),
            "skipped_env_files": list(self.skipped_env_files),
            "truncated": self.truncated,
        }


@dataclass(frozen=True)
class _WalkResult:
    files: tuple[EstimateEntry, ...]
    top_level_listing: tuple[str, ...]
    skipped_symlinks: tuple[str, ...]
    skipped_env_files: tuple[str, ...]
    truncated: bool


def _read_gitignore(directory: Path) -> str:
    candidate = directory / ".gitignore"
    try:
        if candidate.is_symlink() or not candidate.is_file():
            return ""
        # Bounded read: ignore rules beyond 1 MiB are not honoured.
        with candidate.open("rb") as handle:
            return handle.read(1024 * 1024).decode("utf-8", errors="replace")
    except OSError:
        return ""


def _walk(root: Path, *, max_entries: int = DEFAULT_MAX_WALK_ENTRIES) -> _WalkResult:
    """List copyable files under ``root`` (sorted, bounded, symlink-safe)."""
    if not root.is_dir():
        raise NotADirectoryError(f"Workspace directory does not exist: {root}")
    files: list[EstimateEntry] = []
    top_level: list[str] = []
    symlinks: list[str] = []
    env_files: list[str] = []
    visited = 0
    truncated = False
    # Stack of (directory, relpath prefix, rules in force there).
    stack: list[tuple[Path, str, tuple[_GitignoreRule, ...]]] = [(root, "", ())]
    while stack and not truncated:
        directory, prefix, inherited = stack.pop()
        text = _read_gitignore(directory)
        rules = inherited + tuple(_parse_gitignore(text, prefix)) if text else inherited
        try:
            with os.scandir(directory) as iterator:
                entries = sorted(iterator, key=lambda entry: entry.name)
        except OSError:
            continue
        subdirs: list[tuple[Path, str, tuple[_GitignoreRule, ...]]] = []
        for entry in entries:
            visited += 1
            if visited > max_entries:
                truncated = True
                break
            rel = entry.name if not prefix else f"{prefix}/{entry.name}"
            if not prefix:
                top_level.append(entry.name)
            if entry.is_symlink():
                symlinks.append(rel)
                continue
            if entry.is_dir(follow_symlinks=False):
                if entry.name in EXCLUDED_DIRECTORY_NAMES:
                    continue
                if _is_ignored(rel, True, rules):
                    continue
                subdirs.append((Path(entry.path), rel, rules))
                continue
            if not entry.is_file(follow_symlinks=False):
                continue
            if is_env_file(rel):
                env_files.append(rel)
                continue
            if _is_ignored(rel, False, rules):
                continue
            try:
                size = entry.stat(follow_symlinks=False).st_size
            except OSError:
                continue
            files.append(EstimateEntry(rel, size))
        # Push reversed so processing order stays lexicographic; the final
        # sort makes order exact regardless.
        stack.extend(reversed(subdirs))
    files.sort(key=lambda item: item.relpath)
    return _WalkResult(
        tuple(files),
        tuple(sorted(top_level)),
        tuple(sorted(symlinks)),
        tuple(sorted(env_files)),
        truncated,
    )


def estimate_workspace(
    target: str | Path, *, max_entries: int = DEFAULT_MAX_WALK_ENTRIES
) -> WorkspaceEstimate:
    """Account exactly what copying ``target`` into a sandbox would carry."""
    root = Path(target).resolve()
    walked = _walk(root, max_entries=max_entries)
    return WorkspaceEstimate(
        target=root,
        files=walked.files,
        top_level_listing=walked.top_level_listing,
        skipped_symlinks=walked.skipped_symlinks,
        skipped_env_files=walked.skipped_env_files,
        truncated=walked.truncated,
    )


def _top_level_listing(target: Path) -> tuple[str, ...]:
    try:
        return tuple(sorted(entry.name for entry in os.scandir(target)))
    except OSError:
        return ()


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# Policy gate
# ---------------------------------------------------------------------------


class PolicyTier(StrEnum):
    OK = "ok"
    CONFIRMATION_REQUIRED = "confirmation_required"
    HARD_BLOCK = "hard_block"
    HARD_REFUSE = "hard_refuse"


def _resolved(path: str | Path) -> Path:
    try:
        return Path(path).resolve()
    except OSError:
        return Path(path).absolute()


def _same_path(candidate: Path, reference: Path) -> bool:
    left, right = _resolved(candidate), _resolved(reference)
    if sys.platform == "win32":
        return str(left).casefold() == str(right).casefold()
    return left == right


def _is_drive_root(path: Path) -> bool:
    resolved = _resolved(path)
    return resolved.parent == resolved


def _home_directory(environ: dict[str, str] | None, home: str | Path | None) -> Path | None:
    if home is not None:
        return Path(home)
    env = dict(os.environ) if environ is None else environ
    for key in ("USERPROFILE", "HOME"):
        value = env.get(key)
        if value:
            return Path(value)
    try:
        return Path.home()
    except (RuntimeError, KeyError):
        return None


def default_scratch_roots(
    environ: dict[str, str] | None = None,
    home: str | Path | None = None,
    platform: str | None = None,
) -> tuple[Path, ...]:
    """Well-known scratch roots for the operator's machine.

    ``%TEMP%``/``%TMP%`` (from the environment), ``D:\\tmp`` on Windows,
    ``/tmp`` elsewhere, and the user's Desktop/Downloads roots.  Injectable
    via ``environ``/``home``/``platform`` (and fully overridable through the
    ``scratch_roots`` parameter of the policy functions) so tests never need
    the real machine layout.
    """
    platform = platform or sys.platform
    env = dict(os.environ) if environ is None else environ
    roots: list[Path] = []
    for key in ("TEMP", "TMP"):
        value = env.get(key)
        if value:
            roots.append(Path(value))
    if platform == "win32":
        roots.append(Path("D:\\tmp"))
    else:
        roots.append(Path("/tmp"))
    home_path = _home_directory(env, home)
    if home_path is not None:
        roots.append(home_path / "Desktop")
        roots.append(home_path / "Downloads")
    resolved_roots: list[Path] = []
    for root in roots:
        candidate = _resolved(root)
        if candidate not in resolved_roots:
            resolved_roots.append(candidate)
    return tuple(resolved_roots)


@dataclass(frozen=True)
class PolicyDecision:
    target: Path
    tier: PolicyTier
    allowed: bool
    requires_confirmation: bool
    reasons: tuple[str, ...] = ()
    estimate: WorkspaceEstimate | None = None
    top_level_listing: tuple[str, ...] = ()
    scratch_roots: tuple[Path, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "target": str(self.target),
            "tier": self.tier.value,
            "allowed": self.allowed,
            "requires_confirmation": self.requires_confirmation,
            "reasons": list(self.reasons),
            "estimate": self.estimate.to_dict() if self.estimate is not None else None,
            "top_level_listing": list(self.top_level_listing),
            "scratch_roots": [str(path) for path in self.scratch_roots],
        }


def evaluate_workspace_policy(
    target: str | Path,
    estimate: WorkspaceEstimate | None = None,
    *,
    confirmed: bool = False,
    environ: dict[str, str] | None = None,
    home: str | Path | None = None,
    platform: str | None = None,
    scratch_roots: tuple[str | Path, ...] | None = None,
) -> PolicyDecision:
    """Decide (without raising) whether ``target`` may be sandboxed.

    Order matters: hard blocks are decided before any walk (a drive root is
    never estimated), hard caps before confirmation tiers.  ``confirmed``
    only turns a confirmation tier into an ``allowed`` decision; it never
    overrides a hard block or a hard refusal.  Scratch treatment applies
    when the target *is* a scratch root itself (``D:\\tmp``, Desktop,
    Downloads, ``%TEMP%``…) -- a project directory inside one is a normal
    target the operator chose explicitly.
    """
    resolved = _resolved(target)
    roots = (
        tuple(_resolved(path) for path in scratch_roots)
        if scratch_roots is not None
        else default_scratch_roots(environ, home, platform)
    )
    listing = estimate.top_level_listing if estimate is not None else ()

    if _is_drive_root(resolved):
        return PolicyDecision(
            target=resolved,
            tier=PolicyTier.HARD_BLOCK,
            allowed=False,
            requires_confirmation=False,
            reasons=(f"target {resolved} is a drive root and is hard-blocked",),
            estimate=estimate,
            top_level_listing=listing or _top_level_listing(resolved),
            scratch_roots=roots,
        )
    home_path = _home_directory(environ, home)
    if home_path is not None and _same_path(resolved, home_path):
        return PolicyDecision(
            target=resolved,
            tier=PolicyTier.HARD_BLOCK,
            allowed=False,
            requires_confirmation=False,
            reasons=(
                f"target {resolved} is the user profile directory itself and is hard-blocked",
            ),
            estimate=estimate,
            top_level_listing=listing or _top_level_listing(resolved),
            scratch_roots=roots,
        )

    accounted = estimate if estimate is not None else estimate_workspace(resolved)
    listing = accounted.top_level_listing
    total_bytes = accounted.accounted_bytes
    file_count = accounted.accounted_files

    hard_reasons: list[str] = []
    if total_bytes > HARD_BYTES:
        hard_reasons.append(
            f"estimated size {total_bytes} bytes exceeds the hard limit of {HARD_BYTES} bytes"
        )
    if file_count > HARD_FILES:
        hard_reasons.append(
            f"estimated file count {file_count} exceeds the hard limit of {HARD_FILES} files"
        )
    if hard_reasons:
        return PolicyDecision(
            target=resolved,
            tier=PolicyTier.HARD_REFUSE,
            allowed=False,
            requires_confirmation=False,
            reasons=tuple(hard_reasons),
            estimate=accounted,
            top_level_listing=listing,
            scratch_roots=roots,
        )

    confirm_reasons: list[str] = []
    for scratch in roots:
        if _same_path(resolved, scratch):
            confirm_reasons.append(f"target {resolved} is a scratch root ({scratch})")
            break
    if total_bytes > WARN_BYTES:
        confirm_reasons.append(
            f"estimated size {total_bytes} bytes exceeds the confirmation threshold of "
            f"{WARN_BYTES} bytes"
        )
    if file_count > WARN_FILES:
        confirm_reasons.append(
            f"estimated file count {file_count} exceeds the confirmation threshold of "
            f"{WARN_FILES} files"
        )
    if confirm_reasons:
        return PolicyDecision(
            target=resolved,
            tier=PolicyTier.CONFIRMATION_REQUIRED,
            allowed=bool(confirmed),
            requires_confirmation=True,
            reasons=tuple(confirm_reasons),
            estimate=accounted,
            top_level_listing=listing,
            scratch_roots=roots,
        )
    return PolicyDecision(
        target=resolved,
        tier=PolicyTier.OK,
        allowed=True,
        requires_confirmation=False,
        reasons=(),
        estimate=accounted,
        top_level_listing=listing,
        scratch_roots=roots,
    )


def _decision_message(decision: PolicyDecision) -> str:
    estimate = decision.estimate
    if estimate is not None:
        scale = f"estimate: {estimate.accounted_files} files, {estimate.accounted_bytes} bytes" + (
            " (walk truncated)" if estimate.truncated else ""
        )
    else:
        scale = "estimate: not taken (hard-blocked before any walk)"
    shown = ", ".join(decision.top_level_listing[:20])
    if len(decision.top_level_listing) > 20:
        shown += f", … (+{len(decision.top_level_listing) - 20} more)"
    reasons = "; ".join(decision.reasons)
    return (
        f"Non-Git workspace {decision.tier.value} for {decision.target}: {reasons}. "
        f"{scale}. Top-level contents: {shown or '(empty)'}."
    )


def check_workspace_policy(
    target: str | Path,
    estimate: WorkspaceEstimate | None = None,
    **kwargs: object,
) -> PolicyDecision:
    """Evaluate and raise the typed policy errors; return the decision if allowed."""
    decision = evaluate_workspace_policy(target, estimate, **kwargs)  # type: ignore[arg-type]
    if decision.tier is PolicyTier.HARD_BLOCK:
        raise WorkspaceHardBlocked(_decision_message(decision), decision)
    if decision.tier is PolicyTier.HARD_REFUSE:
        raise WorkspaceHardRefused(_decision_message(decision), decision)
    if decision.tier is PolicyTier.CONFIRMATION_REQUIRED and not decision.allowed:
        raise WorkspaceConfirmationRequired(_decision_message(decision), decision)
    return decision


# Aliases for callers that prefer gate/enforce naming.
enforce_workspace_policy = check_workspace_policy
gate_workspace = check_workspace_policy
evaluate_policy = evaluate_workspace_policy


# ---------------------------------------------------------------------------
# Sandbox registry (target/.agentops/sandboxes.json -- no DB schema)
# ---------------------------------------------------------------------------


def agentops_dir_for(target: str | Path) -> Path:
    """The ``.agentops`` directory for a target (or an ``.agentops`` dir itself)."""
    path = _resolved(target)
    return path if path.name == ".agentops" else path / ".agentops"


def sandbox_registry_path(target: str | Path) -> Path:
    return agentops_dir_for(target) / REGISTRY_NAME


def load_sandbox_registry(target: str | Path) -> list[dict[str, object]]:
    """Registered sandbox records; a missing/corrupt registry reads as empty.

    Safety note: an unreadable registry yields no records, and sweeps only
    ever delete paths named by a record -- corrupt state deletes nothing.
    """
    path = sandbox_registry_path(target)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def _save_sandbox_registry(target: str | Path, records: list[dict[str, object]]) -> None:
    directory = agentops_dir_for(target)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / REGISTRY_NAME
    temporary = directory / f".sandboxes-{uuid4().hex}.tmp"
    temporary.write_text(json.dumps(records, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)


@dataclass
class Sandbox:
    """A created throwaway sandbox.

    ``path`` is the git-initialised workspace agents run in; ``sandbox_dir``
    is its private container (workspace + manifest) under
    ``<target>/.agentops/sandboxes/<id>/``.
    """

    id: str
    target: Path
    path: Path
    sandbox_dir: Path
    manifest_path: Path
    base_commit: str
    branch: str = _SANDBOX_BRANCH
    workflow_id: str | None = None
    created_at: str = field(default_factory=_utc_now)
    skipped_symlinks: tuple[str, ...] = ()
    skipped_env_files: tuple[str, ...] = ()

    @property
    def workspace_path(self) -> Path:
        return self.path

    @property
    def root(self) -> Path:
        return self.path

    @property
    def repository(self) -> Path:
        return self.target

    def to_record(self, status: str = "created") -> dict[str, object]:
        return {
            "id": self.id,
            "workflow_id": self.workflow_id,
            "status": status,
            "target": str(self.target),
            "sandbox_path": str(self.sandbox_dir),
            "workspace_path": str(self.path),
            "manifest_path": str(self.manifest_path),
            "base_commit": self.base_commit,
            "branch": self.branch,
            "created_at": self.created_at,
            "skipped_symlinks": list(self.skipped_symlinks),
            "skipped_env_files": list(self.skipped_env_files),
        }

    @classmethod
    def from_record(cls, record: dict[str, object]) -> Sandbox:
        return cls(
            id=str(record["id"]),
            target=Path(str(record["target"])),
            path=Path(str(record["workspace_path"])),
            sandbox_dir=Path(str(record["sandbox_path"])),
            manifest_path=Path(str(record["manifest_path"])),
            base_commit=str(record.get("base_commit") or ""),
            branch=str(record.get("branch") or _SANDBOX_BRANCH),
            workflow_id=str(record["workflow_id"]) if record.get("workflow_id") else None,
            created_at=str(record.get("created_at") or _utc_now()),
            skipped_symlinks=tuple(str(item) for item in record.get("skipped_symlinks") or ()),
            skipped_env_files=tuple(str(item) for item in record.get("skipped_env_files") or ()),
        )


def _upsert_record(target: Path, record: dict[str, object]) -> None:
    records = load_sandbox_registry(target)
    records = [item for item in records if item.get("id") != record["id"]]
    records.append(record)
    _save_sandbox_registry(target, records)


def find_sandbox(target: str | Path, workflow_id: str) -> Sandbox | None:
    """The most recently registered sandbox for ``workflow_id``, if any."""
    found: Sandbox | None = None
    for record in load_sandbox_registry(target):
        if record.get("workflow_id") == workflow_id:
            try:
                found = Sandbox.from_record(record)
            except (KeyError, TypeError, ValueError):
                continue
    return found


def find_sandbox_record(target: str | Path, workflow_id: str) -> dict[str, object] | None:
    sandbox = find_sandbox(target, workflow_id)
    return sandbox.to_record() if sandbox is not None else None


# Aliases.
load_sandbox = find_sandbox
get_sandbox = find_sandbox
list_sandboxes = load_sandbox_registry


def register_sandbox_workflow(
    sandbox: Sandbox, workflow_id: str, *, status: str | None = None
) -> Sandbox:
    """Bind a sandbox to its workflow id once the engine has minted one."""
    sandbox.workflow_id = workflow_id
    record = sandbox.to_record(status=status or "registered")
    _upsert_record(sandbox.target, record)
    return sandbox


update_sandbox_workflow = register_sandbox_workflow


def _remove_record(target: Path, sandbox_id: str) -> bool:
    records = load_sandbox_registry(target)
    kept = [item for item in records if item.get("id") != sandbox_id]
    if len(kept) == len(records):
        return False
    _save_sandbox_registry(target, kept)
    return True


# ---------------------------------------------------------------------------
# Sandbox creation
# ---------------------------------------------------------------------------


def _run_git(manager: GitWorktreeManager, cwd: Path, *args: str) -> str:
    result = manager._run(cwd, *args)  # shared spawn policy with git.py
    if result.returncode:
        raise GitError(result.stderr.strip() or f"git {' '.join(args)} failed in {cwd}")
    return result.stdout


def _append_exclude_lines(
    workspace: Path, manager: GitWorktreeManager, lines: tuple[str, ...]
) -> None:
    raw = _run_git(manager, workspace, "rev-parse", "--git-path", "info/exclude").strip()
    exclude = Path(raw)
    if not exclude.is_absolute():
        exclude = workspace / exclude
    existing: list[str] = []
    if exclude.exists():
        existing = exclude.read_text(encoding="utf-8", errors="replace").splitlines()
    missing = [line for line in lines if line not in existing]
    if not missing:
        return
    exclude.parent.mkdir(parents=True, exist_ok=True)
    prefix = "\n" if existing and exclude.read_text(encoding="utf-8", errors="replace") else ""
    with exclude.open("a", encoding="utf-8") as handle:
        handle.write(prefix + "".join(f"{line}\n" for line in missing))


def _load_manifest(sandbox: Sandbox) -> dict[str, dict[str, object]]:
    try:
        data = json.loads(sandbox.manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise WorkspaceError(
            f"Cannot read sandbox manifest {sandbox.manifest_path}: {error}"
        ) from error
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, dict):
        raise WorkspaceError(f"Sandbox manifest {sandbox.manifest_path} is malformed.")
    return {str(rel): dict(meta) for rel, meta in files.items() if isinstance(meta, dict)}


def create_sandbox(
    target: str | Path,
    *,
    confirmed: bool = False,
    workflow_id: str | None = None,
    sandbox_id: str | None = None,
    estimate: WorkspaceEstimate | None = None,
    environ: dict[str, str] | None = None,
    home: str | Path | None = None,
    platform: str | None = None,
    scratch_roots: tuple[str | Path, ...] | None = None,
    max_walk_entries: int = DEFAULT_MAX_WALK_ENTRIES,
) -> Sandbox:
    """Copy ``target`` into a fresh git-initialised sandbox and register it.

    Runs the policy gate first (raising the typed policy errors unless the
    tier is allowed or ``confirmed`` covers a confirmation tier).  Excluded
    directories, ``.gitignore`` matches, ``.env*`` files and symlinks never
    enter the sandbox.  On any failure the half-built sandbox container is
    removed and nothing is registered.
    """
    root = _resolved(target)
    if not root.is_dir():
        raise NotADirectoryError(f"Workspace directory does not exist: {root}")
    check_workspace_policy(
        root,
        estimate,
        confirmed=confirmed,
        environ=environ,
        home=home,
        platform=platform,
        scratch_roots=scratch_roots,
    )
    walked = _walk(root, max_entries=max_walk_entries)
    sandbox_id = sandbox_id or uuid4().hex[:16]
    container = root / ".agentops" / "sandboxes" / sandbox_id
    workspace = container / "workspace"
    if container.exists():
        raise WorkspaceError(f"Sandbox already exists: {container}")
    manifest_path = container / MANIFEST_NAME
    container.mkdir(parents=True)
    sandbox = Sandbox(
        id=sandbox_id,
        target=root,
        path=workspace,
        sandbox_dir=container,
        manifest_path=manifest_path,
        base_commit="",
        workflow_id=workflow_id,
        skipped_symlinks=walked.skipped_symlinks,
        skipped_env_files=walked.skipped_env_files,
    )
    try:
        workspace.mkdir(parents=True)
        manifest_files: dict[str, dict[str, object]] = {}
        for entry in walked.files:
            source = root.joinpath(*entry.relpath.split("/"))
            destination = workspace.joinpath(*entry.relpath.split("/"))
            destination.parent.mkdir(parents=True, exist_ok=True)
            digest = _hash_file(source)
            shutil.copyfile(source, destination)
            try:
                shutil.copystat(source, destination)
            except OSError:
                pass
            manifest_files[entry.relpath] = {"sha256": digest, "size": entry.size}
        manager = GitWorktreeManager()
        initialized = manager._run(workspace, "init", "-q", "-b", _SANDBOX_BRANCH)
        if initialized.returncode:
            _run_git(manager, workspace, "init", "-q")
            manager._run(workspace, "branch", "-M", _SANDBOX_BRANCH)
        _run_git(manager, workspace, "config", "user.name", _SANDBOX_USER_NAME)
        _run_git(manager, workspace, "config", "user.email", _SANDBOX_USER_EMAIL)
        _run_git(manager, workspace, "config", "commit.gpgsign", "false")
        _append_exclude_lines(manager=manager, workspace=workspace, lines=("/.agentops/", ".env*"))
        _run_git(manager, workspace, "add", "-A")
        _run_git(
            manager,
            workspace,
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "agentops sandbox: initial snapshot",
        )
        sandbox.base_commit = _run_git(manager, workspace, "rev-parse", "HEAD").strip()
        manifest_path.write_text(
            json.dumps(
                {
                    "sandbox_id": sandbox_id,
                    "target": str(root),
                    "created_at": sandbox.created_at,
                    "base_commit": sandbox.base_commit,
                    "files": manifest_files,
                    "skipped_symlinks": list(walked.skipped_symlinks),
                    "skipped_env_files": list(walked.skipped_env_files),
                    "truncated": walked.truncated,
                },
                indent=2,
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        _upsert_record(root, sandbox.to_record(status="created"))
    except BaseException:
        if container.exists():
            _remove_tree(container)
        try:
            _remove_record(root, sandbox_id)
        except OSError:
            pass
        raise
    return sandbox


# ---------------------------------------------------------------------------
# Copy-back preview / copy-back
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CopyBackEntry:
    path: str
    kind: str  # "added" | "modified" | "deleted"
    size: int | None = None

    def to_dict(self) -> dict[str, object]:
        return {"path": self.path, "kind": self.kind, "size": self.size}


@dataclass(frozen=True)
class CopyBackPreview:
    """Filesystem diff of sandbox vs the copy-in manifest (authoritative
    for copy-back) plus the sandbox git diff text vs the initial commit
    (tracked/committed changes; added untracked files are listed in
    ``entries`` even when absent from the text)."""

    sandbox: Sandbox
    target: Path
    entries: tuple[CopyBackEntry, ...]
    base_commit: str
    diff_text: str = ""
    diff_truncated: bool = False

    @property
    def sandbox_path(self) -> Path:
        return self.sandbox.path

    def to_dict(self) -> dict[str, object]:
        return {
            "target": str(self.target),
            "sandbox_path": str(self.sandbox.path),
            "sandbox_id": self.sandbox.id,
            "workflow_id": self.sandbox.workflow_id,
            "base_commit": self.base_commit,
            "entries": [entry.to_dict() for entry in self.entries],
            "files_changed": [entry.path for entry in self.entries],
            "diff": self.diff_text,
            "diff_truncated": self.diff_truncated,
            "skipped_symlinks": list(self.sandbox.skipped_symlinks),
            "skipped_env_files": list(self.sandbox.skipped_env_files),
        }


@dataclass(frozen=True)
class CopyBackRefusal:
    path: str
    kind: str
    reason: str

    def to_dict(self) -> dict[str, object]:
        return {"path": self.path, "kind": self.kind, "reason": self.reason}


@dataclass(frozen=True)
class CopyBackResult:
    copied: tuple[str, ...] = ()
    deleted: tuple[str, ...] = ()
    refused: tuple[CopyBackRefusal, ...] = ()

    @property
    def refused_paths(self) -> tuple[str, ...]:
        return tuple(item.path for item in self.refused)

    def to_dict(self) -> dict[str, object]:
        return {
            "copied": list(self.copied),
            "copied_files": list(self.copied),
            "deleted": list(self.deleted),
            "refused": [item.to_dict() for item in self.refused],
            "refused_files": list(self.refused_paths),
        }


def _coerce_sandbox(sandbox: Sandbox | dict[str, object]) -> Sandbox:
    if isinstance(sandbox, Sandbox):
        return sandbox
    return Sandbox.from_record(sandbox)


def preview_copy_back(
    sandbox: Sandbox | dict[str, object], *, max_bytes: int = 262144
) -> CopyBackPreview:
    """Changed/added/deleted files in the sandbox vs the copy-in manifest.

    ``.env*`` files (created by an agent inside the sandbox) and excluded
    directories never appear: they are never copied back.
    """
    box = _coerce_sandbox(sandbox)
    manifest = _load_manifest(box)
    walked = _walk(box.path)
    current: dict[str, EstimateEntry] = {entry.relpath: entry for entry in walked.files}
    entries: list[CopyBackEntry] = []
    for relpath in sorted(set(manifest) | set(current)):
        if relpath not in manifest:
            entries.append(CopyBackEntry(relpath, "added", current[relpath].size))
        elif relpath not in current:
            entries.append(CopyBackEntry(relpath, "deleted", None))
        else:
            digest = _hash_file(box.path.joinpath(*relpath.split("/")))
            if digest != manifest[relpath].get("sha256"):
                entries.append(CopyBackEntry(relpath, "modified", current[relpath].size))
    diff_text, diff_truncated = "", False
    if box.base_commit:
        try:
            diff_text, diff_truncated = GitWorktreeManager().diff_against(
                box.path, box.base_commit, None, max_bytes
            )
        except GitError:
            diff_text, diff_truncated = "", False
    return CopyBackPreview(
        sandbox=box,
        target=box.target,
        entries=tuple(entries),
        base_commit=box.base_commit,
        diff_text=diff_text,
        diff_truncated=diff_truncated,
    )


def _target_path_for(target: Path, relpath: str) -> Path:
    parts = [part for part in relpath.replace("\\", "/").split("/") if part not in ("", ".")]
    if ".." in parts:
        raise WorkspaceError(f"Refusing copy-back path outside the target: {relpath}")
    return target.joinpath(*parts) if parts else target


def copy_back(
    sandbox: Sandbox | dict[str, object],
    *,
    confirmed: bool = False,
    max_bytes: int = 262144,
) -> CopyBackResult:
    """Copy sandbox changes into the target, per-file refusing conflicts.

    Requires ``confirmed=True`` (otherwise nothing is copied and
    :class:`CopyBackConfirmationRequired` carries the preview).  A file is
    copied/deleted only when the target side still matches the copy-in
    manifest hash (for additions: when the target path is still absent);
    anything else is reported in ``refused`` and the rest still proceeds.
    Deletions propagate under the same confirmation + unchanged-target
    check.  ``.env*`` paths never participate.
    """
    box = _coerce_sandbox(sandbox)
    preview = preview_copy_back(box, max_bytes=max_bytes)
    if not confirmed:
        raise CopyBackConfirmationRequired(preview)
    manifest = _load_manifest(box)
    copied: list[str] = []
    deleted: list[str] = []
    refused: list[CopyBackRefusal] = []
    for entry in preview.entries:
        relpath = entry.path
        target_path = _target_path_for(box.target, relpath)
        expected = manifest.get(relpath)
        if entry.kind == "deleted":
            if expected is None or not target_path.is_file() or target_path.is_symlink():
                refused.append(
                    CopyBackRefusal(relpath, entry.kind, "target file is missing; deletion refused")
                )
                continue
            if _hash_file(target_path) != expected.get("sha256"):
                refused.append(
                    CopyBackRefusal(
                        relpath, entry.kind, "target file changed since snapshot; deletion refused"
                    )
                )
                continue
            target_path.unlink()
            deleted.append(relpath)
            parent = target_path.parent
            while parent != box.target and parent.is_relative_to(box.target):
                try:
                    parent.rmdir()
                except OSError:
                    break
                parent = parent.parent
            continue
        source_path = _target_path_for(box.path, relpath)
        if not source_path.is_file() or source_path.is_symlink():
            refused.append(
                CopyBackRefusal(relpath, entry.kind, "sandbox file is missing; copy refused")
            )
            continue
        if entry.kind == "added":
            if target_path.exists() or target_path.is_symlink():
                refused.append(
                    CopyBackRefusal(
                        relpath, entry.kind, "target path appeared since snapshot; copy refused"
                    )
                )
                continue
        else:  # modified
            if expected is None or not target_path.is_file() or target_path.is_symlink():
                refused.append(
                    CopyBackRefusal(relpath, entry.kind, "target file is missing; copy refused")
                )
                continue
            if _hash_file(target_path) != expected.get("sha256"):
                refused.append(
                    CopyBackRefusal(
                        relpath, entry.kind, "target file changed since snapshot; copy refused"
                    )
                )
                continue
        target_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = target_path.parent / f".agentops-copyback-{uuid4().hex}.tmp"
        shutil.copyfile(source_path, temporary)
        try:
            shutil.copystat(source_path, temporary)
        except OSError:
            pass
        os.replace(temporary, target_path)
        copied.append(relpath)
    return CopyBackResult(tuple(copied), tuple(deleted), tuple(refused))


copy_back_sandbox = copy_back
preview_sandbox_diff = preview_copy_back


# ---------------------------------------------------------------------------
# Cleanup + recovery sweep
# ---------------------------------------------------------------------------


def _is_registered_container(target: Path, container: Path) -> bool:
    sandboxes_root = (agentops_dir_for(target) / "sandboxes").resolve()
    return _resolved(container).is_relative_to(sandboxes_root)


def cleanup_sandbox(sandbox: Sandbox | dict[str, object]) -> bool:
    """Remove a registered sandbox container and its registry record.

    Refuses (returns False, deleting nothing) any path that is not a
    registered container under ``<target>/.agentops/sandboxes/`` -- sweeps
    and cleanup must never delete unregistered directories.  Idempotent:
    a missing container with a stale record just drops the record.
    """
    box = _coerce_sandbox(sandbox)
    if not _is_registered_container(box.target, box.sandbox_dir):
        return False
    removed = box.sandbox_dir.exists()
    if removed:
        _remove_tree(box.sandbox_dir)
    try:
        _remove_record(box.target, box.id)
    except OSError:
        pass
    return removed


def _terminal_workflow_ids(state: object | None, explicit: set[str] | None) -> set[str] | None:
    if explicit is not None:
        return set(explicit)
    if state is None:
        return None
    terminal: set[str] = set()
    list_workflows = getattr(state, "list_workflows", None)
    if not callable(list_workflows):
        return terminal
    for status in ("passed", "failed", "blocked"):
        # Page through every workflow of the status: list_workflows defaults
        # to a newest-first page of 50, so a single call silently misses the
        # older terminal workflows (and their sandboxes are never swept).
        page_size = 100
        offset = 0
        seen: set[str] = set()
        while True:
            try:
                page = list_workflows(limit=page_size, offset=offset, status=status)
            except TypeError:
                # A minimal state object may expose only list_workflows(status=).
                if offset:
                    break
                try:
                    page = list_workflows(status=status)
                except Exception:
                    page = []
                for workflow in page or ():
                    workflow_id = getattr(workflow, "id", None)
                    if workflow_id:
                        terminal.add(str(workflow_id))
                break
            except Exception:
                break
            if not page:
                break
            page_ids = {
                str(workflow_id)
                for workflow_id in (getattr(workflow, "id", None) for workflow in page)
                if workflow_id
            }
            terminal.update(page_ids)
            if len(page) < page_size or not (page_ids - seen):
                break
            seen.update(page_ids)
            offset += page_size
    return terminal


def sweep_sandboxes(
    target: str | Path,
    *,
    terminal_workflow_ids: object = None,
    active_workflow_ids: object = (),
    state: object | None = None,
) -> list[Path]:
    """Remove registered sandboxes of terminalised workflows (idempotent).

    ``target`` may be the project target or its ``.agentops`` directory.
    Only records whose workflow id is in the terminal set, is not marked
    active, and whose container validates under ``.agentops/sandboxes/``
    are removed; unregistered directories and records without a workflow
    id are always left alone.  When neither ``terminal_workflow_ids`` nor
    a ``state`` (from which terminal workflows are read) is supplied, this
    is a deliberate no-op.
    """
    agentops_dir = agentops_dir_for(target)
    explicit = (
        {str(item) for item in terminal_workflow_ids}  # type: ignore[arg-type]
        if terminal_workflow_ids is not None
        else None
    )
    terminal = _terminal_workflow_ids(state, explicit)
    if terminal is None:
        return []
    active = {str(item) for item in (active_workflow_ids or ())}  # type: ignore[union-attr]
    if state is not None:
        getter = getattr(state, "active_workflow_ids", None)
        if callable(getter):
            try:
                active.update(str(item) for item in getter())
            except Exception:
                pass
    removed: list[Path] = []
    kept: list[dict[str, object]] = []
    changed = False
    for record in load_sandbox_registry(agentops_dir.parent):
        workflow_id = record.get("workflow_id")
        container_raw = record.get("sandbox_path")
        if (
            not workflow_id
            or str(workflow_id) in active
            or str(workflow_id) not in terminal
            or not container_raw
            or not _is_registered_container(agentops_dir.parent, Path(str(container_raw)))
        ):
            kept.append(record)
            continue
        container = Path(str(container_raw))
        if container.exists():
            _remove_tree(container) if container.exists() else None
            removed.append(container)
        changed = True
    if changed:
        _save_sandbox_registry(agentops_dir.parent, kept)
    return removed


sweep_registered_sandboxes = sweep_sandboxes
cleanup_terminal_sandboxes = sweep_sandboxes


def sweep_sandboxes_for_workflows(
    target: str | Path,
    workflow_ids: object,
    *,
    active_workflow_ids: object = (),
) -> list[Path]:
    """Sweep exactly the given (just-terminalised) workflow ids."""
    return sweep_sandboxes(
        target,
        terminal_workflow_ids=set(workflow_ids),  # type: ignore[arg-type]
        active_workflow_ids=active_workflow_ids,
    )


__all__ = [
    "CopyBackConfirmationRequired",
    "CopyBackEntry",
    "CopyBackPreview",
    "CopyBackRefusal",
    "CopyBackResult",
    "DEFAULT_MAX_WALK_ENTRIES",
    "EXCLUDED_DIRECTORY_NAMES",
    "EstimateEntry",
    "HARD_BYTES",
    "HARD_FILES",
    "HardBlockedWorkspaceError",
    "HardRefusedWorkspaceError",
    "MANIFEST_NAME",
    "PolicyDecision",
    "PolicyTier",
    "REGISTRY_NAME",
    "Sandbox",
    "WARN_BYTES",
    "WARN_FILES",
    "WorkspaceConfirmationRequired",
    "WorkspaceError",
    "WorkspaceEstimate",
    "WorkspaceHardBlocked",
    "WorkspaceHardRefused",
    "WorkspaceMode",
    "WorkspacePolicyError",
    "WorkspaceResolution",
    "agentops_dir_for",
    "check_workspace_policy",
    "cleanup_sandbox",
    "cleanup_terminal_sandboxes",
    "copy_back",
    "copy_back_sandbox",
    "create_sandbox",
    "default_scratch_roots",
    "detect_workspace_mode",
    "enforce_workspace_policy",
    "estimate_workspace",
    "evaluate_policy",
    "evaluate_workspace_policy",
    "find_sandbox",
    "find_sandbox_record",
    "gate_workspace",
    "get_sandbox",
    "is_env_file",
    "list_sandboxes",
    "load_sandbox",
    "load_sandbox_registry",
    "preview_copy_back",
    "preview_sandbox_diff",
    "register_sandbox_workflow",
    "remove_tree",
    "resolve_workspace_mode",
    "sandbox_registry_path",
    "sweep_registered_sandboxes",
    "sweep_sandboxes",
    "sweep_sandboxes_for_workflows",
    "update_sandbox_workflow",
]
