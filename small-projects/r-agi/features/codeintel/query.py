"""Ask the analyst for a proposed patch from the chat, read-only.

The chat has no way to apply anything: this module only *finds* the dead-code
candidate a module was reported with and returns the same patch text the Code page
shows. The reply says so explicitly, and the test asserts the file on disk is
unchanged after asking.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from features.codeintel.proposals import proposal_text
from features.codeintel.service import Analysis

__all__ = [
    "PatchAnswer",
    "PatchRequest",
    "patch_answer",
    "patch_request",
    "resolve_module",
]

_MODULE = r"(?P<module>[A-Za-z0-9_.\-/\\]+)"

#: Only these phrasings are claimed, so an ordinary question is never mistaken for
#: a request for patch text.
_PATCH = re.compile(
    r"\b(?:show|give|print|display)?\s*(?:me\s+)?(?:the\s+)?(?:proposed\s+)?"
    rf"patch\s+(?:would\s+you\s+(?:suggest|propose)\s+)?(?:for|to|of)\s+{_MODULE}",
    re.IGNORECASE,
)
_DEAD_CODE = re.compile(
    rf"\bdead\s+code\s+(?:in|for)\s+{_MODULE}",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class PatchRequest:
    """A module name as the user typed it."""

    module: str


@dataclass(frozen=True, slots=True)
class PatchAnswer:
    """The reply text and what it refers to.

    ``kind`` is ``patch`` (a diff was found), ``none`` (the module has no
    dead-code candidate), ``unknown`` (not an analysed module) or ``ambiguous``.
    """

    text: str
    kind: str
    module: str | None = None


def _clean_module(raw: str) -> str:
    return raw.strip().strip("`'\"").rstrip(".,;:!?") .strip()


def patch_request(text: str) -> PatchRequest | None:
    """The module a patch was requested for, or ``None`` for any other question."""

    message = (text or "").strip()
    if not message:
        return None
    match = _PATCH.search(message) or _DEAD_CODE.search(message)
    if match is None:
        return None
    module = _clean_module(match.group("module"))
    if not module:
        return None
    # A module name has to look like one. Without this, "what is a patch of land"
    # would be read as a request about a module called `land`.
    if "/" not in module and "\\" not in module and "." not in module:
        return None
    return PatchRequest(module=module)


def resolve_module(
    analysis: Analysis, requested: str
) -> tuple[str | None, tuple[str, ...]]:
    """Resolve a typed module name to one analysed file.

    Accepted spellings: the repository-relative path (``core/feedback.py``), the
    package form (``core.feedback``), or a bare file name that is unique
    (``feedback.py``). Anything ambiguous returns the candidates instead of a
    guess.
    """

    modules = analysis.modules()
    wanted = requested.replace("\\", "/").strip()
    if wanted.endswith(".py") and wanted in modules:
        return wanted, ()
    package = wanted
    if not package.endswith(".py") and "." in package:
        candidate = package.replace(".", "/") + ".py"
        if candidate in modules:
            return candidate, ()
    basename = wanted.rsplit("/", 1)[-1]
    if not basename.endswith(".py"):
        basename += ".py"
    matches = tuple(module for module in modules if module.rsplit("/", 1)[-1] == basename)
    if len(matches) == 1:
        return matches[0], ()
    if len(matches) > 1:
        return None, matches
    return None, ()


def _describe_candidates(candidates: tuple[str, ...], limit: int = 6) -> str:
    shown = ", ".join(f"`{module}`" for module in candidates[:limit])
    if len(candidates) > limit:
        shown += f", and {len(candidates) - limit} more"
    return shown


def patch_answer(analysis: Analysis, request: PatchRequest) -> PatchAnswer:
    """The read-only answer for one patch request."""

    module, candidates = resolve_module(analysis, request.module)
    if module is None:
        if candidates:
            return PatchAnswer(
                f"**More than one module matches** `{request.module}`: "
                f"{_describe_candidates(candidates)}. Name the path and I will show "
                "its proposed patch.",
                "ambiguous",
            )
        return PatchAnswer(
            f"I do not analyse `{request.module}`. The analyst only reads `*.py` "
            "files under core, database, engines, evaluation, features, interface, "
            "scripts, tests and tools. Try `show the proposed patch for "
            "core/feedback.py`.",
            "unknown",
        )

    findings = analysis.findings_for(module, kind="dead_code_candidate")
    if not findings:
        return PatchAnswer(
            f"**No proposed patch** for `{module}`: the analyst found no dead-code "
            "candidate in it. Duplicate bodies and missing tests get no patch "
            "either, because those need a decision rather than a deletion.",
            "none",
            module,
        )

    index = next(
        (candidate for candidate in analysis.indexes if candidate.relative == module),
        None,
    )
    if index is None:  # pragma: no cover - findings come from these indexes
        return PatchAnswer(
            f"I found a finding for `{module}` but cannot read its source.", "none", module
        )
    texts = [
        proposal_text(finding, index)
        for finding in findings
        if any(symbol in {s.name for s in index.symbols} for symbol in finding.symbols)
    ]
    if not texts:
        return PatchAnswer(
            f"**No proposed patch** for `{module}`: its dead-code candidate is not a "
            "top-level definition the analyst can cut cleanly.",
            "none",
            module,
        )
    diff = "\n\n".join(texts)
    text = (
        f"**Proposed patch for `{module}`** \u00b7 read-only, never applied.\n\n"
        f"```diff\n{diff}```\n\n"
        "The candidate is a heuristic finding: it names definitions no other module "
        "mentions, so confirm nothing loads them dynamically before deleting "
        "anything. I will not modify the file."
    )
    return PatchAnswer(text, "patch", module)
