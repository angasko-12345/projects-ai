"""Patch text for one finding, and nothing else.

The Archaeologist is read-only against the repository it examines, so a proposal
is a diff shown to a human, built in memory with :mod:`difflib`. It is never
applied, and it carries no absolute paths.
"""

from __future__ import annotations

import difflib

from features.codeintel.heuristics import Finding
from features.codeintel.symbols import ModuleIndex

__all__ = ["proposal_text", "proposals_for"]


def proposal_text(finding: Finding, module: ModuleIndex) -> str:
    """A unified diff that would remove one symbol, or an explanation why not."""

    if finding.kind != "dead_code_candidate" or not finding.symbols:
        return (
            f"# No automatic patch for a {finding.kind} finding.\n"
            f"# {finding.detail}\n"
            "# A duplicate body or a missing test needs a decision, not a deletion."
        )
    name = finding.symbols[0]
    symbol = module.symbol(name)
    if symbol is None:
        return f"# {name} is not a top-level definition of {module.relative}."
    try:
        source = module.source().splitlines(keepends=True)
    except OSError as error:  # pragma: no cover - defensive
        return f"# Could not read {module.relative}: {error}"
    start = symbol.lineno - 1
    end = symbol.end_lineno
    removed = source[start:end]
    if not removed:  # pragma: no cover - a symbol always has lines
        return f"# {name} has no source lines in {module.relative}."
    diff = difflib.unified_diff(
        source,
        source[:start] + source[end:],
        fromfile=f"a/{module.relative}",
        tofile=f"b/{module.relative}",
        n=2,
    )
    header = (
        f"# Proposed patch for {module.relative}: remove {name} "
        f"(lines {symbol.lineno}-{symbol.end_lineno}).\n"
        "# Not applied. Heuristic finding: confirm nothing dynamic references it.\n"
    )
    return header + "".join(diff)


def proposals_for(
    findings: tuple[Finding, ...], indexes: tuple[ModuleIndex, ...], *, limit: int = 5
) -> tuple[str, ...]:
    """At most ``limit`` proposals, one per finding that has a patch."""

    by_module = {index.relative: index for index in indexes}
    texts: list[str] = []
    for finding in findings:
        if len(texts) >= limit:
            break
        for relative in finding.modules:
            index = by_module.get(relative)
            if index is None:
                continue
            texts.append(proposal_text(finding, index))
            break
    return tuple(texts)
