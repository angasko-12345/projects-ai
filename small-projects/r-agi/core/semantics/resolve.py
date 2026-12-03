"""Entity and concept resolution for the semantic layer.

The index is built once from the same curated data the rest of the app uses:
structured fact entities, knowledge entries and imported document names. Lookups
are longest-match over normalised tokens, so multi-word names such as
``United Kingdom`` or ``Mount Everest`` resolve without a phrase list.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from collections.abc import Iterable

from engines.facts import FactEngine
from engines.knowledge import KnowledgeEngine

_PUNCT = re.compile(r"[^a-z0-9' ]+")
_POSSESSIVE = re.compile(r"'s$")


def normalise_token(token: str) -> str:
    """Lowercase, strip punctuation and possessives."""

    clean = token.lower().replace("’", "'")
    clean = _PUNCT.sub(" ", clean)
    clean = _POSSESSIVE.sub("", clean.strip())
    return clean.strip()


@dataclass(frozen=True, slots=True)
class Term:
    """One resolvable surface form."""

    text: str
    kind: str  # "fact" | "knowledge" | "document"
    key: str
    source_kind: str = ""  # fact entity kind
    tokens: int = 1


class EntityIndex:
    """Longest-match resolver over curated names and terms."""

    def __init__(
        self,
        facts: FactEngine,
        knowledge: KnowledgeEngine,
        documents: Iterable[str] = (),
    ) -> None:
        self._terms: dict[tuple[str, ...], Term] = {}
        self._single: dict[str, Term] = {}
        self._documents = tuple(documents)
        for entity in facts.entities:
            for term in (entity.name, *entity.aliases):
                self._add(term, "fact", entity.name, entity.kind)
        for entry in knowledge.entries:
            for term in (entry.title, entry.key, *entry.keywords):
                self._add(term, "knowledge", entry.title, "")
        for name in self._documents:
            self._add(name, "document", name, "")

    # -- building ---------------------------------------------------------
    def _add(self, term: str, kind: str, key: str, source_kind: str) -> None:
        words = tuple(
            part for part in (normalise_token(piece) for piece in term.split()) if part
        )
        if not words or len(words) > 4:
            return
        existing = self._terms.get(words)
        # Structured facts win over concepts when a name is shared.
        if existing is not None and existing.kind == "fact":
            return
        resolved = Term(
            text=term,
            kind=kind,
            key=key,
            source_kind=source_kind,
            tokens=len(words),
        )
        self._terms[words] = resolved
        if len(words) == 1:
            self._single[words[0]] = resolved

    # -- lookup -----------------------------------------------------------
    def match(self, tokens: list[str], start: int, *, limit: int = 4) -> tuple[Term, int]:
        """Longest match starting at ``start``; returns (term, consumed) or raises."""

        best: tuple[Term, int] | None = None
        for size in range(min(limit, len(tokens) - start), 0, -1):
            candidate = tuple(normalise_token(tokens[start + offset]) for offset in range(size))
            if any(not part for part in candidate):
                continue
            term = self._terms.get(candidate)
            if term is not None:
                best = (term, size)
                break
        if best is None:
            raise KeyError(tokens[start] if start < len(tokens) else "")
        return best

    def find(self, text: str) -> Term | None:
        """Resolve a whole string, preferring the longest full match."""

        parts = [normalise_token(piece) for piece in (text or "").split()]
        parts = [part for part in parts if part]
        for size in range(len(parts), 0, -1):
            for offset in range(0, len(parts) - size + 1):
                term = self._terms.get(tuple(parts[offset : offset + size]))
                if term is not None:
                    return term
        return None

    def find_all(self, text: str) -> list[Term]:
        """Every non-overlapping term in a text, left to right."""

        parts = [normalise_token(piece) for piece in (text or "").split()]
        parts = [part for part in parts if part]
        found: list[Term] = []
        index = 0
        while index < len(parts):
            matched = None
            for size in range(min(4, len(parts) - index), 0, -1):
                term = self._terms.get(tuple(parts[index : index + size]))
                if term is not None:
                    matched = (term, size)
                    break
            if matched is None:
                index += 1
                continue
            term, size = matched
            found.append(term)
            index += size
        return found

    # -- helpers ----------------------------------------------------------
    def fuzzy(self, word: str) -> Term | None:
        """Resolve one misspelled name when exactly one candidate is close."""

        if len(word) < 4:
            return None
        best: Term | None = None
        best_ratio = 0.0
        second = 0.0
        for candidate, term in self._single.items():
            if abs(len(candidate) - len(word)) > 2:
                continue
            # A longer word that merely carries a known name plus extra trailing
            # letters is a different name, not a misspelling: "Atlantica" is not
            # "Atlantic", "Frances" is not "France", "Germanys" is not
            # "Germany". Binding those produced a confident comparison against
            # the wrong entity (P2 holdout semh.020), which is exactly the
            # fabrication the contract forbids. Genuine typos keep working
            # because they do not extend the name ("Germny", "Fance").
            if len(word) > len(candidate) and word.startswith(candidate):
                continue
            ratio = SequenceMatcher(None, word, candidate).ratio()
            if ratio > best_ratio:
                second = best_ratio
                best_ratio = ratio
                best = term
            elif ratio > second:
                second = ratio
        if best is not None and best_ratio >= 0.86 and best_ratio - second >= 0.08:
            return best
        return None

    def has(self, word: str) -> bool:
        return (normalise_token(word),) in self._terms

    def of_kind(self, kind: str) -> list[str]:
        names = {
            term.key
            for term in self._terms.values()
            if term.kind == "fact" and term.source_kind == kind
        }
        return sorted(names)

    def concepts(self) -> list[str]:
        return sorted({term.key for term in self._terms.values() if term.kind == "knowledge"})

    def document_names(self) -> tuple[str, ...]:
        return self._documents


__all__ = ["EntityIndex", "Term", "normalise_token"]
