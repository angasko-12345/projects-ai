"""Deterministic multi-clause decomposition (no model, no recursion).

A turn such as ``compute 2+3*4 and sqrt(16)`` or ``compute 2+2; what is
gravity`` joins two requests that can each stand alone. This module only
* splits* such a turn; executing the clauses is the router's job, and it
does so by calling the existing engines directly -- never by re-entering
the brain or the router, so decomposition cannot recurse.

Split rules (all of them must hold, otherwise there is no decomposition
and the turn falls back to the ordinary single-intent routes):

* separators are ``;`` and the word ``and``, only at bracket depth zero,
  so a matrix such as ``[[1, 2], [3, 4]]`` is never torn apart;
* between 2 and :data:`MAX_CLAUSES` non-empty clauses, each short enough
  for the math engine's own caps;
* no clause may contain a pronoun or demonstrative (``it``, ``that``,
  ``this``, ``them`` ...): a clause that refers across the join cannot
  stand alone, and guessing its antecedent would be fabrication;
* no clause may open with a dependent connective (``then``, ``also``,
  ``plus``): "compute 2+2; then double it" is one chained request, not
  two independent ones, and the semantic pipeline owns chained requests.

The router additionally requires every clause to be independently
answerable (math, fact or curated knowledge) and at least one clause to
be math. Pure knowledge pairs stay with the semantic pipeline, which
already decomposes them; this layer exists for the math clauses that
pipeline's tokeniser used to mangle (``2+3*4`` arrived as ``2 3 4``).
"""

from __future__ import annotations

import re

__all__ = ["MAX_CLAUSES", "split_clauses"]

#: Hard bound on decomposed clauses: more parts than this is a paragraph,
#: not a compound request, and splitting it would be guesswork.
MAX_CLAUSES = 4

#: Words that make a clause depend on its neighbour.
_CROSS_CLAUSE_WORDS = frozenset(
    {
        "it",
        "its",
        "itself",
        "that",
        "this",
        "these",
        "those",
        "them",
        "they",
        "their",
        "theirs",
        "he",
        "she",
        "his",
        "her",
        "hers",
        "him",
    }
)

#: Clause-openers that only make sense after the previous clause.
_DEPENDENT_OPENERS = frozenset({"then", "also", "plus", "and", "or", "but"})

_AND = re.compile(r"\s+and\s+", re.IGNORECASE)
_WORD = re.compile(r"[a-z']+")


def split_clauses(text: str) -> tuple[str, ...] | None:
    """Split ``text`` into independent clauses, or return ``None``.

    ``None`` is the normal outcome for most turns: the caller must then
    leave the turn to the existing single-intent routes unchanged.
    """

    cleaned = (text or "").strip()
    if not cleaned or cleaned.startswith("/"):
        return None
    if len(cleaned) > 1000:
        return None

    pieces: list[str] = []
    current: list[str] = []
    depth = 0
    index = 0
    while index < len(cleaned):
        character = cleaned[index]
        if character in "([{":
            depth += 1
        elif character in ")]}":
            depth -= 1
            if depth < 0:
                return None
        if depth == 0 and character == ";":
            _flush(pieces, current)
            current = []
            index += 1
            continue
        if depth == 0:
            joined = _AND.match(cleaned, index)
            if joined:
                _flush(pieces, current)
                current = []
                index = joined.end()
                continue
        current.append(character)
        index += 1
    if depth != 0:
        return None
    _flush(pieces, current)

    clauses = tuple(piece.strip().rstrip(".?!") for piece in pieces if piece.strip())
    if not (2 <= len(clauses) <= MAX_CLAUSES):
        return None
    if any(not clause for clause in clauses):
        return None
    for clause in clauses:
        words = _WORD.findall(clause.lower())
        if not words:
            return None
        if words[0] in _DEPENDENT_OPENERS:
            return None
        if _CROSS_CLAUSE_WORDS & set(words):
            return None
    return clauses


def _flush(pieces: list[str], current: list[str]) -> None:
    piece = "".join(current).strip()
    if piece:
        pieces.append(piece)
