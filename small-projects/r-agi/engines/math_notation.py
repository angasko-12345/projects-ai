"""The front door to the symbolic engine: notation, tokens and typed requests.

SymPy still does the mathematics (exact rationals, inequality solving, systems,
matrices, calculus). What it never had was a way to read *mathematical
language*: the old path stripped a few prefixes with regular expressions and
rejected anything outside ``+ - * / ^ ! =``, so ``2x + 1 > 2`` was refused with
" I only understand numbers, variables, brackets and the operators ...".

This module replaces that front door with three separate jobs:

* :func:`normalize` turns ordinary written maths into one canonical spelling
  (Unicode operators, absolute value bars, roots, superscripts, spoken words).
* :func:`tokenize` produces a token stream, which is what the request classifier
  and the bracket check work on, instead of pattern-matching raw prose.
* :func:`parse_request` classifies the *task* (evaluate, solve, differentiate,
  limit, gcd, ...) and extracts the pieces each task needs: expression, target
  symbol, substitutions, integration bounds, a limit point, or a system of
  equations.

Nothing here evaluates anything. It cannot: it has no namespace and calls no
parser. The result is a typed :class:`MathRequest` that
:class:`engines.mathematics.MathEngine` interprets.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

__all__ = [
    "MathNotationError",
    "MathRequest",
    "Token",
    "normalize",
    "parse_request",
    "split_top_level",
    "tokenize",
]


class MathNotationError(ValueError):
    """The text cannot be turned into a mathematical request."""


# -- tokens -----------------------------------------------------------------
_NUMBER = re.compile(r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_TWO_CHAR = ("<=", ">=", "!=", "==", "**", "->", "..")
_OPERATORS = set("+-*/^%<>!=,;()[]{}|")
_RELATIONS = {"<", ">", "<=", ">=", "!=", "==", "="}


@dataclass(frozen=True, slots=True)
class Token:
    """One lexical unit. ``kind`` is number, identifier, relation, operator or bracket."""

    kind: str
    text: str

    def __str__(self) -> str:  # pragma: no cover - debugging aid
        return self.text


def tokenize(text: str) -> tuple[Token, ...]:
    """Split a normalized expression, or raise :class:`MathNotationError`."""

    tokens: list[Token] = []
    index = 0
    while index < len(text):
        character = text[index]
        if character.isspace():
            index += 1
            continue
        number = _NUMBER.match(text, index)
        if number:
            tokens.append(Token("number", number.group(0)))
            index = number.end()
            continue
        identifier = _IDENT.match(text, index)
        if identifier:
            tokens.append(Token("identifier", identifier.group(0)))
            index = identifier.end()
            continue
        pair = text[index : index + 2]
        if pair in _TWO_CHAR:
            kind = "relation" if pair in _RELATIONS else "operator"
            tokens.append(Token(kind, pair))
            index += 2
            continue
        if character not in _OPERATORS:
            raise MathNotationError(
                f"I can't read `{character}` as part of a mathematical expression."
            )
        if character in "<>=":
            kind = "relation"
        elif character in "()[]{}|":
            kind = "bracket"
        else:
            kind = "operator"
        tokens.append(Token(kind, character))
        index += 1
    if not tokens:
        raise MathNotationError("There's no expression to read.")
    return tuple(tokens)


def _check_brackets(tokens: tuple[Token, ...]) -> None:
    pairs = {")": "(", "]": "[", "}": "{"}
    stack: list[str] = []
    for token in tokens:
        if token.text in "([{":
            stack.append(token.text)
        elif token.text in ")]}":
            if not stack or stack.pop() != pairs[token.text]:
                raise MathNotationError("The brackets in that expression don't match.")
    if stack:
        raise MathNotationError("The brackets in that expression don't match.")
    # An absolute-value bar must be balanced too.
    if sum(1 for token in tokens if token.text == "|") % 2:
        raise MathNotationError("That expression has an unmatched `|`.")


# -- normalization ----------------------------------------------------------
_SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")

_UNICODE = (
    ("≤", "<="),
    ("≥", ">="),
    ("≠", "!="),
    ("−", "-"),
    ("–", "-"),
    ("—", "-"),
    ("×", "*"),
    ("·", "*"),
    ("⋅", "*"),
    ("÷", "/"),
    ("π", "pi"),
    ("∞", "oo"),
    ("√", "sqrt"),
    ("％", "%"),
)


def _superscripts(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        digits = match.group(1).translate(_SUPERSCRIPTS)
        return f"^({digits})"

    return re.sub(r"([⁰¹²³⁴⁵⁶⁷⁸⁹]+)", replace, text)


def _absolute_values(text: str) -> str:
    # Two passes handle the common ``|x| + |y|`` form without a full grammar.
    for _ in range(2):
        changed = re.sub(r"\|([^|]+)\|", r"Abs(\1)", text)
        if changed == text:
            break
        text = changed
    return text


def _roots(text: str) -> str:
    text = re.sub(r"√\s*\(", "sqrt(", text)
    return re.sub(r"√\s*([A-Za-z0-9.]+)", r"sqrt(\1)", text)


_SPOKEN = (
    (re.compile(r"\bto\s+the\s+power\s+of\b", re.IGNORECASE), "^"),
    (re.compile(r"\bmultiplied\s+by\b", re.IGNORECASE), "*"),
    (re.compile(r"\bdivided\s+by\b", re.IGNORECASE), "/"),
    (re.compile(r"\bsquared\b", re.IGNORECASE), "^2"),
    (re.compile(r"\bcubed\b", re.IGNORECASE), "^3"),
    (re.compile(r"\bplus\b", re.IGNORECASE), "+"),
    (re.compile(r"\bminus\b", re.IGNORECASE), "-"),
    (re.compile(r"\btimes\b", re.IGNORECASE), "*"),
    (re.compile(r"\bmodulo\b", re.IGNORECASE), " mod "),
)

_PERCENT_OF = re.compile(
    r"(-?\d+(?:\.\d+)?)\s*(?:%|percent(?:age)?)\s*(?:of|off)\s*(-?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)

_DEGREES = re.compile(r"(-?\d+(?:\.\d+)?)\s*°")


def normalize(text: str) -> str:
    """Canonical spelling of written mathematics. Never evaluates."""

    cleaned = (text or "").strip().rstrip("?.")
    for source, target in _UNICODE:
        cleaned = cleaned.replace(source, target)
    cleaned = _superscripts(cleaned)
    cleaned = _roots(cleaned)
    cleaned = _absolute_values(cleaned)
    cleaned = _DEGREES.sub(r"(\1*pi/180)", cleaned)
    for pattern, replacement in _SPOKEN:
        cleaned = pattern.sub(replacement, cleaned)
    cleaned = cleaned.replace("[ ", "[").replace(" ]", "]")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


# -- top-level splitting ----------------------------------------------------
def split_top_level(text: str, separators: str = ",;") -> list[str]:
    """Split on separators that are not inside brackets."""

    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for character in text:
        if character in "([{":
            depth += 1
        elif character in ")]}":
            depth -= 1
        if depth == 0 and character in separators:
            piece = "".join(current).strip()
            if piece:
                parts.append(piece)
            current = []
            continue
        current.append(character)
    piece = "".join(current).strip()
    if piece:
        parts.append(piece)
    return parts


# -- request classification -------------------------------------------------
@dataclass(frozen=True, slots=True)
class MathRequest:
    """A classified mathematical task, ready for the engine."""

    operation: str
    raw: str = ""
    expression: str = ""
    symbol: str = ""
    substitutions: tuple[tuple[str, str], ...] = ()
    equations: tuple[str, ...] = ()
    point: str = ""
    lower: str = ""
    upper: str = ""
    values: tuple[str, ...] = ()
    digits: int = 0
    note: str = ""
    extras: dict[str, str] = field(default_factory=dict)


_LEADING = re.compile(
    r"^(?:please\s+)?(?:(?:can|could)\s+you\s+(?:please\s+)?|"
    r"(?:what(?:'s| is)|whats|how much is|how many is)\s+|"
    r"(?:the\s+)?(?:value|result|answer)\s+(?:of\s+)?)?",
    re.IGNORECASE,
)

_PREFIXES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^(?:calculate|compute|evaluate|work\s+out)\s+(?:the\s+)?", re.I), "evaluate"),
    (re.compile(r"^(?:simplify)\s+", re.I), "simplify"),
    (re.compile(r"^(?:factor(?:ise|ize)?)\s+", re.I), "factor"),
    (re.compile(r"^(?:expand)\s+", re.I), "expand"),
    (re.compile(r"^(?:solve|resolve)\s+", re.I), "solve"),
    (re.compile(r"^(?:find\s+)?(?:the\s+)?(?:derivative|differential)\s+(?:of\s+)?", re.I), "derivative"),
    (re.compile(r"^(?:differentiate|derive)\s+", re.I), "derivative"),
    (re.compile(r"^(?:find\s+)?(?:the\s+)?(?:integral|antiderivative)\s+(?:of\s+)?", re.I), "integral"),
    (re.compile(r"^(?:integrate)\s+", re.I), "integral"),
    (re.compile(r"^(?:find\s+)?(?:the\s+)?(?:limit)\s+(?:of\s+)?", re.I), "limit"),
    (re.compile(r"^(?:find\s+)?(?:the\s+)?domain\s+(?:of\s+)?", re.I), "domain"),
    (re.compile(r"^(?:find\s+)?(?:the\s+)?range\s+(?:of\s+)?", re.I), "range"),
    (re.compile(r"^(?:find\s+)?(?:the\s+)?determinant\s+(?:of\s+)?", re.I), "determinant"),
    (re.compile(r"^(?:find\s+)?(?:the\s+)?inverse\s+(?:of\s+)?", re.I), "inverse"),
    (re.compile(r"^(?:find\s+)?(?:the\s+)?(?:eigenvalues?)\s+(?:of\s+)?", re.I), "eigenvalues"),
    (re.compile(r"^(?:find\s+)?(?:the\s+)?transpose\s+(?:of\s+)?", re.I), "transpose"),
    (re.compile(r"^(?:find\s+)?(?:the\s+)?rank\s+(?:of\s+)?", re.I), "rank"),
    (re.compile(r"^(?:find\s+)?(?:the\s+)?(?:prime\s+factorization|prime\s+factors)\s+(?:of\s+)?", re.I), "factorint"),
    (re.compile(r"^(?:find\s+)?(?:the\s+)?(?:greatest\s+common\s+(?:divisor|factor)|gcd|hcf)\s+(?:of\s+)?", re.I), "gcd"),
    (re.compile(r"^(?:find\s+)?(?:the\s+)?(?:least\s+common\s+multiple|lcm)\s+(?:of\s+)?", re.I), "lcm"),
    (re.compile(r"^(?:find\s+)?(?:the\s+)?divisors\s+(?:of\s+)?", re.I), "divisors"),
    (re.compile(r"^(?:the\s+)?(?:mean|average)\s+(?:of\s+)?", re.I), "mean"),
    (re.compile(r"^(?:the\s+)?median\s+(?:of\s+)?", re.I), "median"),
    (re.compile(r"^(?:the\s+)?mode\s+(?:of\s+)?", re.I), "mode"),
    (re.compile(r"^(?:the\s+)?variance\s+(?:of\s+)?", re.I), "variance"),
    (re.compile(r"^(?:the\s+)?(?:standard\s+deviation|stdev)\s+(?:of\s+)?", re.I), "stdev"),
    (re.compile(r"^(?:approximate|decimal\s+value\s+of|numeric\s+value\s+of)\s+", re.I), "approximate"),
    (re.compile(r"^(?:compare)\s+", re.I), "compare"),
    (re.compile(r"^(?:plot|graph|draw|sketch)\s+(?:the\s+)?(?:graph\s+of\s+)?", re.I), "plot"),
    (re.compile(r"^d\s*/\s*d([a-zA-Z])\s*(?:of\s+)?", re.I), "derivative"),
    (re.compile(r"^([a-zA-Z])'\(?([a-zA-Z])\)?$", re.I), "derivative"),
)

_SOLVE_FOR = re.compile(r"\bsolve\s+(?:for|with\s+respect\s+to)\s+([a-zA-Z])\b", re.I)
_WRT = re.compile(r"\b(?:with\s+respect\s+to|w\.?r\.?t\.?)\s+([a-zA-Z])\b", re.I)
_SUBSTITUTION = re.compile(
    r"\b(?:at|where|with|given|substitute|into)\s+([a-zA-Z])\s*=\s*(-?\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?)",
    re.I,
)
_INTEGRAL_BOUNDS = re.compile(
    r"\b(?:from|between)\s*(-?\d+(?:\.\d+)?)\s*(?:to|and)\s*(-?\d+(?:\.\d+)?)\b", re.I
)
_INTEGRAL_BOUNDS_BRACKET = re.compile(r"\[\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\]\s*$")
_LIMIT_AS = re.compile(
    r"^(.*?)\s+as\s+([a-zA-Z])\s*(?:->|tends?\s+to)\s*([^\s,]+)\s*$", re.I
)
_LIMIT_SHORT = re.compile(
    r"^([a-zA-Z])\s*(?:->|tends?\s+to)\s*([^\s,]+)\s+(.+)$", re.I
)
_VAR_IF = re.compile(
    r"^(?:(?:what\s+is|find)\s+(?:the\s+)?(?:value\s+of\s+)?)"
    r"([a-zA-Z])\s+(?:if|when)\s+(.+)$",
    re.IGNORECASE,
)
_DIGITS = re.compile(r"\b(?:to\s+)?(\d{1,3})\s*(?:digits|decimal\s+places?|places)\b", re.I)
_IS_PRIME = re.compile(r"^(?:is\s+)?(-?\d+)\s+(?:a\s+)?prime(?:\s+number)?$", re.I)
_MOD = re.compile(r"^(-?\d+)\s*(?:mod|%)\s*(-?\d+)$", re.I)
_NUMBER_LIST = re.compile(r"^[\s\d.,+\-*/^()eE]+$")


def parse_request(text: str) -> MathRequest:
    """Classify one written request into a :class:`MathRequest`."""

    raw = (text or "").strip()
    if not raw:
        raise MathNotationError("There's nothing to calculate.")
    cleaned = normalize(raw)
    lowered = cleaned.lower()
    note_parts: list[str] = []
    substitutions: list[tuple[str, str]] = []
    operation = "evaluate"
    digits = 0
    symbol = ""
    point = ""
    lower = ""
    upper = ""
    values: tuple[str, ...] = ()

    # Percent-of is a phrase, not just symbols; convert it before tokenizing.
    percent = _PERCENT_OF.search(cleaned)
    if percent:
        percentage, value = percent.group(1), percent.group(2)
        cleaned = _PERCENT_OF.sub(f"(({percentage})/100)*({value})", cleaned, count=1)
        note_parts.append(f"Converted {percentage}% of {value} to a fraction multiplication.")
        lowered = cleaned.lower()

    # "what is x if 3x = 12" / "find x when x + 9 = 4": the variable named
    # before `if`/`when` is the symbol to solve for and the rest is the
    # equation. Without this the word `if` reached the SymPy parser and the
    # whole request was refused as an unrecognised identifier.
    var_if = _VAR_IF.match(cleaned)
    if var_if and _has_relation(var_if.group(2)):
        operation = "solve"
        symbol = var_if.group(1)
        cleaned = var_if.group(2).strip()

    # Language that carries a bound or a point is removed before prefix matching.
    if re.match(r"^(?:find\s+)?(?:the\s+)?limit\b", lowered) or lowered.startswith("lim "):
        operation = "limit"
        cleaned = re.sub(
            r"^(?:find\s+)?(?:the\s+)?(?:limit|lim)\s+(?:of\s+)?", "", cleaned, count=1, flags=re.I
        )
        found = _LIMIT_AS.match(cleaned)
        if found:
            cleaned, symbol, point = found.group(1).strip(), found.group(2), found.group(3)
        else:
            found = _LIMIT_SHORT.match(cleaned)
            if found:
                symbol, point, cleaned = found.group(1), found.group(2), found.group(3)

    # Integration bounds are extracted before the operation prefix is stripped so
    # "integrate x^2 from 0 to 1" keeps its interval.
    bounds = _INTEGRAL_BOUNDS.search(cleaned)
    if bounds and re.search(r"\b(?:integral|integrate|antiderivative)\b", lowered):
        lower, upper = bounds.group(1), bounds.group(2)
        cleaned = (cleaned[: bounds.start()] + " " + cleaned[bounds.end() :]).strip()
        note_parts.append(f"Definite integral from {lower} to {upper}.")

    if operation == "evaluate":
        for pattern, name in _PREFIXES:
            match = pattern.match(cleaned)
            if not match:
                continue
            operation = name
            if name == "derivative" and pattern.pattern.startswith("^d"):
                symbol = match.group(1)
            cleaned = cleaned[match.end() :].strip()
            break

    # Bare operation words that the prefix table does not own.
    if operation == "evaluate":
        if re.match(r"^(?:is\s+)?-?\d+\s+(?:a\s+)?prime(?:\s+number)?$", cleaned, re.I):
            operation = "isprime"
        elif re.match(r"^-?\d+\s*(?:mod|%)\s*-?\d+$", cleaned, re.I):
            operation = "mod"
        elif re.match(r"^(?:which\s+is\s+(?:larger|bigger|greater)|compare)\b", cleaned, re.I):
            operation = "compare"

    if operation == "evaluate" and cleaned.lower().startswith("lim "):
        operation = "limit"

    # A list of relations is a system: comma/semicolon-separated pieces, or
    # pieces joined by a top-level `and` that share at least two variables
    # (`solve x + y = 3 and x - y = 1`). The `and` form is gated on two-plus
    # variables so that two independent one-variable questions joined by
    # `and` ("solve 2x + 1 = 5 and 3x = 9") are left for the compositional
    # splitter in the router instead of being fused into one (possibly
    # inconsistent) system.
    if operation in {"solve", "evaluate"}:
        equations = _system_equations(cleaned)
        if equations:
            return MathRequest(
                operation="solve_system",
                raw=raw,
                equations=equations,
                note=" ".join(note_parts),
            )

    # Substitutions: "at x = 3", "where y=2".
    for match in _SUBSTITUTION.finditer(cleaned):
        name, value = match.group(1), match.group(2)
        substitutions.append((name, value))
    if substitutions:
        cleaned = _SUBSTITUTION.sub(" ", cleaned)
        if operation == "evaluate":
            operation = "substitute"

    # Target symbol: "solve for x", "with respect to t", "dx", "d/dx".
    if not symbol:
        found = _SOLVE_FOR.search(cleaned) or _WRT.search(cleaned)
        if found:
            symbol = found.group(1)
            cleaned = cleaned[: found.start()] + cleaned[found.end() :]
    if not symbol and operation == "solve":
        # "solve 2x + 3 = 7 for x": the prefix table already took "solve".
        found = re.search(r"\bfor\s+([a-zA-Z])\b", cleaned)
        if found:
            symbol = found.group(1)
            cleaned = cleaned[: found.start()] + cleaned[found.end() :]
    if not symbol:
        trailing = re.search(r"\bd([a-zA-Z])\s*$", cleaned)
        if trailing:
            symbol = trailing.group(1)
            cleaned = cleaned[: trailing.start()].strip()
    if not symbol and operation in {"derivative", "integral", "limit"}:
        names = re.findall(r"\b([a-zA-Z])\b", cleaned)
        if names:
            symbol = "x" if "x" in names else names[0]

    # Digits for approximate.
    digit_match = _DIGITS.search(cleaned)
    if digit_match:
        digits = max(1, min(50, int(digit_match.group(1))))
        cleaned = _DIGITS.sub(" ", cleaned)

    # Numbers for statistics and number theory.
    if operation in {
        "mean",
        "median",
        "mode",
        "variance",
        "stdev",
        "gcd",
        "lcm",
        "divisors",
        "factorint",
        "isprime",
        "mod",
    }:
        # `17 mod 5` and `is 97 prime` keep their operation words in the text,
        # so their operands come from the same pattern that recognised them.
        if operation == "mod":
            match = _MOD.match(cleaned.strip())
            if not match:
                raise MathNotationError("Write a remainder as `17 mod 5`.")
            return MathRequest(
                operation="mod", raw=raw, values=(match.group(1), match.group(2)),
                note=" ".join(note_parts),
            )
        if operation == "isprime":
            match = _IS_PRIME.match(cleaned.strip())
            if not match:
                raise MathNotationError("Write it as `is 97 prime`.")
            return MathRequest(
                operation="isprime", raw=raw, values=(match.group(1),), note=" ".join(note_parts)
            )

        values = _extract_values(cleaned)
        if operation in {"mean", "median", "mode", "variance", "stdev"} and not values:
            raise MathNotationError(
                "List the numbers, for example `mean of 4, 8, 15, 16, 23, 42`."
            )
        return MathRequest(
            operation=operation, raw=raw, values=values, digits=digits,
            note=" ".join(note_parts),
        )

    # Matrix operations keep their literal intact.
    if operation in {"determinant", "inverse", "eigenvalues", "transpose", "rank"}:
        cleaned = cleaned.strip().rstrip(".")
        return MathRequest(
            operation=operation, raw=raw, expression=cleaned, note=" ".join(note_parts)
        )

    if operation == "compare":
        left, right = _split_comparison(cleaned)
        return MathRequest(
            operation="compare",
            raw=raw,
            values=(left, right),
            note=" ".join(note_parts),
        )

    cleaned = _LEADING.sub("", cleaned).strip(" :,")
    # A condition with a missing side must be refused, not completed by
    # guesswork: `solve 2x =` used to lose its `=` to the strip below and
    # come back as `solve 2x = 0`.
    if re.search(r"(?:<=|>=|!=|==|=|<|>)\s*$", cleaned) or re.match(
        r"^(?:<=|>=|!=|==|=|<|>)", cleaned
    ):
        raise MathNotationError(
            "That condition is missing one side — give both sides, "
            "for example `solve 2x = 12`."
        )
    cleaned = cleaned.strip(" :,=")
    if cleaned.lower().startswith(("solve ", "simplify ", "factor ", "expand ")):
        # A second pass for phrasings such as "can you solve 2x = 4".
        for pattern, name in _PREFIXES:
            match = pattern.match(cleaned)
            if match:
                operation = name
                cleaned = cleaned[match.end() :].strip()
                break

    if not cleaned:
        raise MathNotationError("I couldn't find a mathematical expression in that request.")

    tokens = tokenize(cleaned)
    _check_brackets(tokens)

    # A relation with no explicit task is a solve/compare request.
    if _has_relation(cleaned) and operation == "evaluate":
        operation = "solve"
        note_parts.append(
            "This is a condition, not a single value; the answer describes its solution set."
        )

    if operation == "integral" and not lower:
        bracket_bounds = _INTEGRAL_BOUNDS_BRACKET.search(cleaned)
        if bracket_bounds:
            lower, upper = bracket_bounds.group(1), bracket_bounds.group(2)
            cleaned = cleaned[: bracket_bounds.start()].strip()

    return MathRequest(
        operation=operation,
        raw=raw,
        expression=cleaned,
        symbol=symbol,
        substitutions=tuple(substitutions),
        point=point,
        lower=lower,
        upper=upper,
        values=values,
        digits=digits,
        note=" ".join(note_parts),
    )


def _split_top_level_and(text: str) -> list[str]:
    """Split on top-level `` and `` (never inside brackets)."""

    pieces: list[str] = []
    depth = 0
    current: list[str] = []
    index = 0
    joined = re.compile(r"\s+and\s+", re.IGNORECASE)
    while index < len(text):
        character = text[index]
        if character in "([{":
            depth += 1
        elif character in ")]}":
            depth -= 1
        if depth == 0:
            match = joined.match(text, index)
            if match:
                piece = "".join(current).strip()
                if piece:
                    pieces.append(piece)
                current = []
                index = match.end()
                continue
        current.append(character)
        index += 1
    piece = "".join(current).strip()
    if piece:
        pieces.append(piece)
    return pieces


def _system_equations(text: str) -> tuple[str, ...] | None:
    """Equations of a system written in one request, or ``None``.

    Comma/semicolon pieces must *all* be relations (a trailing number after
    a comma is not silently dropped). ``and`` pieces additionally need at
    least two distinct single-letter variables between them.
    """

    pieces = split_top_level(text, ",;\n")
    if len(pieces) > 1 and all(_has_relation(piece) for piece in pieces):
        return tuple(pieces)
    pieces = _split_top_level_and(text)
    if len(pieces) > 1 and all(_has_relation(piece) for piece in pieces):
        variables: set[str] = set()
        for piece in pieces:
            try:
                tokens = tokenize(piece)
            except MathNotationError:
                return None
            variables |= {
                token.text
                for token in tokens
                if token.kind == "identifier" and len(token.text) == 1
            }
        if len(variables) >= 2:
            return tuple(pieces)
    return None


def _has_relation(text: str) -> bool:
    try:
        tokens = tokenize(text)
    except MathNotationError:
        return False
    return any(token.kind == "relation" for token in tokens)


_VALUE_FILLER = frozenset(
    {"the", "numbers", "number", "data", "values", "value", "list", "of", "and"}
)


def _extract_values(text: str) -> tuple[str, ...]:
    """Split a list of numbers, refusing anything that is not one.

    Dropping an unreadable term would answer a different question: `mean of x, 2`
    must not quietly become `mean of 2`.
    """

    body = re.sub(r"^[-+]\s*", "", text.strip())
    parts = re.split(r"[\s,;]+|\band\b", body)
    values = []
    for part in parts:
        part = part.strip().strip("()")
        if not part:
            continue
        if part.lower() in _VALUE_FILLER:
            continue
        if not _NUMBER_LIST.match(part):
            raise MathNotationError(f"`{part}` isn't a number I can use in a list.")
        values.append(part)
    return tuple(values)


def _split_comparison(text: str) -> tuple[str, str]:
    for separator in (" and ", " or ", " vs ", " versus ", " with "):
        if separator in text.lower():
            index = text.lower().index(separator)
            return text[:index].strip(" ,"), text[index + len(separator) :].strip(" ,")
    raise MathNotationError("Give two expressions to compare, for example `compare 2^10 and 1000`.")
