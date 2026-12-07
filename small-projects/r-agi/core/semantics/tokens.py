"""Tokenizer for the semantic layer.

Words, numbers and punctuation are separated; nothing is stemmed or tagged here.
The parser works from token categories supplied by :mod:`core.semantics.lexicon`,
which keeps syntax decisions out of the tokenizer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Numbers keep their decimal point; words keep apostrophes and hyphens but stop
# at sentence punctuation, so "Germany." tokenises as "germany" + ".".
_INTERNAL = re.compile(
    r"\d+(?:[.,]\d+)*|[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ0-9'’-]*"
)
_SYMBOL = re.compile(r"[^\sA-Za-zÀ-ÖØ-öø-ÿ0-9]")

WORD = "word"
NUMBER = "number"
PUNCT = "punct"


@dataclass(frozen=True, slots=True)
class Token:
    """One surface token."""

    text: str
    lower: str
    kind: str
    index: int

    @property
    def is_word(self) -> bool:
        return self.kind == WORD

    @property
    def is_number(self) -> bool:
        return self.kind == NUMBER


def tokenize(text: str) -> list[Token]:
    """Split text into tokens, normalising curly apostrophes and case."""

    tokens: list[Token] = []
    source = text or ""
    position = 0
    while position < len(source):
        character = source[position]
        if character.isspace():
            position += 1
            continue
        match = _INTERNAL.match(source, position)
        if match:
            raw = match.group(0)
            position = match.end()
            lowered = raw.lower().replace("’", "'")
            kind = NUMBER if raw[0].isdigit() else WORD
            tokens.append(Token(raw, lowered, kind, len(tokens)))
            continue
        symbol = _SYMBOL.match(source, position)
        if symbol:
            raw = symbol.group(0)
            position = symbol.end()
            tokens.append(Token(raw, raw, PUNCT, len(tokens)))
            continue
        position += 1
    return tokens


def words(tokens: list[Token]) -> list[str]:
    """Lowercased word tokens only."""

    return [token.lower for token in tokens if token.is_word]


def join(tokens: list[Token]) -> str:
    """Reconstruct readable text from tokens."""

    pieces: list[str] = []
    for token in tokens:
        if token.kind == PUNCT and token.lower in {",", ";", ".", "?", "!", ":"}:
            pieces.append(token.text)
        else:
            pieces.append(token.text)
    text = " ".join(pieces)
    text = re.sub(r"\s+([,;.!?:])", r"\1", text)
    return text.strip()


__all__ = ["NUMBER", "PUNCT", "WORD", "Token", "join", "tokenize", "words"]
