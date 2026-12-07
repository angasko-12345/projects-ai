"""Closed-class lexicons and domain vocabulary for the semantic parser.

This module is deliberately data-only. The parser composes these categories into
clauses; it never matches whole sentences against canned patterns.
"""

from __future__ import annotations

from difflib import SequenceMatcher

from core.semantics.tokens import Token
from core.semantics.types import Operation, OutputFormat

# -- closed classes ----------------------------------------------------------
DETERMINERS: frozenset[str] = frozenset(
    {"the", "a", "an", "this", "that", "these", "those", "my", "your", "our", "their", "its"}
)
QUESTION_WORDS: frozenset[str] = frozenset(
    {"what", "which", "who", "whom", "whose", "when", "where", "why", "how"}
)
AUXILIARIES: frozenset[str] = frozenset(
    {
        "is",
        "are",
        "was",
        "were",
        "do",
        "does",
        "did",
        "has",
        "have",
        "had",
        "can",
        "could",
        "would",
        "should",
        "will",
        "shall",
        "may",
        "might",
    }
)
PREPOSITIONS: frozenset[str] = frozenset(
    {
        "of",
        "in",
        "on",
        "at",
        "for",
        "from",
        "with",
        "without",
        "between",
        "among",
        "by",
        "about",
        "as",
        "to",
        "than",
        "into",
        "over",
        "under",
        "above",
        "below",
        "around",
        "near",
        "during",
        "after",
        "before",
        "against",
        "across",
        "within",
        "per",
    }
)
CONJUNCTIONS: frozenset[str] = frozenset({"and", "but", "or", "nor", "yet", "so"})
SEQUENCE_MARKERS: frozenset[str] = frozenset(
    {"then", "next", "afterwards", "also", "plus", "finally"}
)
NEGATIONS: frozenset[str] = frozenset(
    {
        "not",
        "no",
        "never",
        "without",
        "except",
        "neither",
        "nor",
        "cannot",
        "can't",
        "dont",
        "don't",
        "doesnt",
        "doesn't",
        "isnt",
        "isn't",
        "arent",
        "aren't",
        "wasnt",
        "wasn't",
        "werent",
        "weren't",
        "wont",
        "won't",
    }
)
FILLERS: frozenset[str] = frozenset(
    {"please", "kindly", "just", "really", "maybe", "so", "well", "and", "um", "uh", "okay", "ok"}
)

REFERENCE_PRONOUNS: frozenset[str] = frozenset(
    {"it", "its", "they", "them", "their", "theirs", "he", "him", "his", "she", "her", "hers"}
)
DEMONSTRATIVES: frozenset[str] = frozenset({"this", "that", "these", "those"})
PLURAL_PRONOUNS: frozenset[str] = frozenset(
    {"they", "them", "their", "theirs", "these", "those"}
)

TEMPORAL_WORDS: frozenset[str] = frozenset(
    {
        "today",
        "tomorrow",
        "yesterday",
        "tonight",
        "now",
        "currently",
        "recently",
        "lately",
        "historically",
        "future",
        "past",
    }
)

# -- actions -----------------------------------------------------------------
VERB_OPERATIONS: dict[str, Operation] = {
    "compare": Operation.COMPARE,
    "contrast": Operation.COMPARE,
    "comparison": Operation.COMPARE,
    "versus": Operation.COMPARE,
    "vs": Operation.COMPARE,
    "list": Operation.LIST,
    "enumerate": Operation.LIST,
    "rank": Operation.RANK,
    "order": Operation.RANK,
    "sort": Operation.RANK,
    "convert": Operation.CONVERT,
    "calculate": Operation.CALCULATE,
    "compute": Operation.CALCULATE,
    "evaluate": Operation.CALCULATE,
    "solve": Operation.CALCULATE,
    "summarise": Operation.SUMMARIZE,
    "summarize": Operation.SUMMARIZE,
    "explain": Operation.EXPLAIN,
    "define": Operation.EXPLAIN,
    "describe": Operation.DESCRIBE,
    "tell": Operation.DESCRIBE,
    "show": Operation.DESCRIBE,
    "give": Operation.DESCRIBE,
    "recall": Operation.RECALL,
    "remember": Operation.RECALL,
    "search": Operation.SEARCH_DOCUMENTS,
    "find": Operation.SEARCH_DOCUMENTS,
    "diagnose": Operation.DIAGNOSTICS,
    "diagnostics": Operation.DIAGNOSTICS,
}

COMPARE_MARKERS: frozenset[str] = frozenset(
    {"compare", "contrast", "versus", "vs", "comparison", "difference", "differences"}
)

UNSUPPORTED_VERBS: frozenset[str] = frozenset(
    {
        "predict",
        "forecast",
        "translate",
        "generate",
        "write",
        "code",
        "browse",
        "download",
        "scrape",
        "email",
        "book",
        "order",
        "buy",
        "recommend",
        "stream",
    }
)

# -- entity kinds ------------------------------------------------------------
KIND_WORDS: dict[str, str] = {
    "country": "country",
    "countries": "country",
    "nation": "country",
    "nations": "country",
    "state": "country",
    "states": "country",
    "planet": "planet",
    "planets": "planet",
    "star": "star",
    "stars": "star",
    "mountain": "mountain",
    "mountains": "mountain",
    "peak": "mountain",
    "peaks": "mountain",
    "ocean": "ocean",
    "oceans": "ocean",
    "sea": "ocean",
    "seas": "ocean",
    "river": "river",
    "rivers": "river",
}

KIND_DEFAULT_METRIC: dict[str, str] = {
    "country": "area_km2",
    "planet": "diameter_km",
    "mountain": "height_m",
    "ocean": "area_km2",
    "river": "length_km",
    "star": "diameter_km",
}

# -- domains and attributes --------------------------------------------------
DOMAIN_ATTRIBUTES: dict[str, tuple[str, ...]] = {
    "population": ("population",),
    "economy": ("gdp_billion_usd", "currency"),
    "geography": ("area_km2", "continent"),
    "size": ("area_km2", "diameter_km"),
    "location": ("continent", "country", "range", "mouth"),
    "language": ("language",),
    "currency": ("currency",),
    "capital": ("capital",),
    "distance": ("distance_million_km",),
    "moons": ("moons",),
    "height": ("height_m",),
    "length": ("length_km",),
    "depth": ("depth_m",),
    "diameter": ("diameter_km",),
    "orbit": ("orbital_years",),
}

DOMAIN_TRIGGERS: dict[str, tuple[str, ...]] = {
    "population": (
        "population",
        "populous",
        "people",
        "inhabitants",
        "demographics",
        "demography",
        "demographically",
    ),
    "economy": (
        "economy",
        "economic",
        "economically",
        "gdp",
        "wealth",
        "output",
        "income",
        "financial",
        "financially",
    ),
    "geography": ("geography", "geographic", "geographically", "territory"),
    "size": ("size", "big", "large", "small"),
    "location": ("location", "where", "located", "region", "continent"),
    "language": ("language", "languages", "speak", "spoken"),
    "currency": ("currency", "currencies", "money", "monetary"),
    "capital": ("capital", "capitals", "capital city"),
    "distance": ("distance", "far", "near"),
    "moons": ("moon", "moons", "satellite", "satellites"),
    "height": ("height", "tall", "elevation"),
    "length": ("length", "long"),
    "depth": ("depth", "deep"),
    "diameter": ("diameter", "wide", "width"),
    "orbit": ("orbit", "orbital", "year", "years"),
}

# Single-token attribute triggers used when no domain word is present.
ATTRIBUTE_TRIGGERS: dict[str, str] = {
    "population": "population",
    "populous": "population",
    "inhabitants": "population",
    "capital": "capital",
    "currency": "currency",
    "currencies": "currency",
    "language": "language",
    "languages": "language",
    "continent": "continent",
    "area": "area_km2",
    "size": "area_km2",
    "gdp": "gdp_billion_usd",
    "economy": "gdp_billion_usd",
    "wealth": "gdp_billion_usd",
    "height": "height_m",
    "tall": "height_m",
    "elevation": "height_m",
    "length": "length_km",
    "long": "length_km",
    "depth": "depth_m",
    "deep": "depth_m",
    "distance": "distance_million_km",
    "moons": "moons",
    "moon": "moons",
    "diameter": "diameter_km",
    "width": "diameter_km",
    "orbit": "orbital_years",
}

PHRASE_ATTRIBUTES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("population", "size"), "population"),
    (("capital", "city"), "capital"),
    (("gdp",), "gdp_billion_usd"),
    (("year", "length"), "orbital_years"),
    (("moon", "count"), "moons"),
    (("square", "kilometres"), "area_km2"),
    (("square", "kilometers"), "area_km2"),
)

# -- comparison vocabulary ---------------------------------------------------
SUPERLATIVES: dict[str, tuple[str, str]] = {
    "largest": ("auto", "max"),
    "biggest": ("auto", "max"),
    "smallest": ("auto", "min"),
    "highest": ("height_m", "max"),
    "tallest": ("height_m", "max"),
    "longest": ("length_km", "max"),
    "shortest": ("length_km", "min"),
    "deepest": ("depth_m", "max"),
    "shallowest": ("depth_m", "min"),
    "closest": ("distance_million_km", "min"),
    "farthest": ("distance_million_km", "max"),
    "furthest": ("distance_million_km", "max"),
    "richest": ("gdp_billion_usd", "max"),
    "poorest": ("gdp_billion_usd", "min"),
    "wealthiest": ("gdp_billion_usd", "max"),
    "most": ("auto", "max"),
    "least": ("auto", "min"),
    "fewest": ("auto", "min"),
}

COMPARATIVES: dict[str, tuple[str, str]] = {
    "larger": ("auto", "max"),
    "bigger": ("auto", "max"),
    "smaller": ("auto", "min"),
    "higher": ("height_m", "max"),
    "taller": ("height_m", "max"),
    "longer": ("length_km", "max"),
    "deeper": ("depth_m", "max"),
    "closer": ("distance_million_km", "min"),
    "farther": ("distance_million_km", "max"),
    "further": ("distance_million_km", "max"),
    "richer": ("gdp_billion_usd", "max"),
    "poorer": ("gdp_billion_usd", "min"),
    "wealthier": ("gdp_billion_usd", "max"),
    "more": ("auto", "max"),
    "less": ("auto", "min"),
    "fewer": ("auto", "min"),
    "older": ("auto", "max"),
    "younger": ("auto", "min"),
}

PHRASE_METRICS: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (("more", "populous"), "population", "max"),
    (("less", "populous"), "population", "min"),
    (("most", "populous"), "population", "max"),
    (("least", "populous"), "population", "min"),
    (("more", "moons"), "moons", "max"),
    (("most", "moons"), "moons", "max"),
    (("larger", "population"), "population", "max"),
    (("smaller", "population"), "population", "min"),
)

# -- expression hints --------------------------------------------------------
OUTPUT_PHRASES: tuple[tuple[tuple[str, ...], OutputFormat], ...] = (
    (("as", "a", "table"), OutputFormat.TABLE),
    (("in", "a", "table"), OutputFormat.TABLE),
    (("side", "by", "side"), OutputFormat.TABLE),
    (("as", "a", "list"), OutputFormat.LIST),
    (("in", "a", "list"), OutputFormat.LIST),
    (("bullet", "points"), OutputFormat.LIST),
    (("step", "by", "step"), OutputFormat.STEPS),
    (("show", "your", "work"), OutputFormat.STEPS),
    (("in", "short"), OutputFormat.SUMMARY),
    (("one", "sentence"), OutputFormat.SUMMARY),
)

SUMMARY_WORDS: frozenset[str] = frozenset({"briefly", "tl;dr", "summary", "summarize", "summarise"})
STEP_WORDS: frozenset[str] = frozenset({"steps", "step"})
LIST_WORDS: frozenset[str] = frozenset({"list", "bullets"})

CONVERSATION_WORDS: frozenset[str] = frozenset(
    {"conversation", "chat", "discussion", "talked", "discussed", "said", "history"}
)
DOCUMENT_WORDS: frozenset[str] = frozenset(
    {"document", "documents", "file", "files", "pdf", "pdfs", "paper", "text"}
)

CORRECTION_CUES: tuple[str, ...] = (
    "i meant",
    "i said",
    "rather",
    "actually",
    "sorry",
    "no,",
    "not that",
)

SCOPE_PREPOSITIONS: frozenset[str] = frozenset({"in", "on", "across", "within"})

# Words that never name an entity by themselves.
NON_ENTITY_WORDS: frozenset[str] = (
    DETERMINERS
    | QUESTION_WORDS
    | AUXILIARIES
    | PREPOSITIONS
    | CONJUNCTIONS
    | SEQUENCE_MARKERS
    | FILLERS
    | NEGATIONS
    | REFERENCE_PRONOUNS
    | DEMONSTRATIVES
)


def phrase_at(tokens: list[Token], index: int, phrase: tuple[str, ...]) -> bool:
    """True when ``phrase`` starts exactly at ``index``."""

    if index + len(phrase) > len(tokens):
        return False
    return all(tokens[index + offset].lower == word for offset, word in enumerate(phrase))


def kind_for(word: str) -> str | None:
    """Map a singular or plural kind noun to its canonical kind."""

    return KIND_WORDS.get(word)


def operation_for(word: str) -> Operation | None:
    """Map an action word to an operation."""

    return VERB_OPERATIONS.get(word)


def fuzzy_verb(word: str) -> str | None:
    """Resolve one misspelled action word against the verb vocabulary.

    Deterministic and conservative: a close match must also be clearly better
    than the runner-up, so ``compair`` resolves while ``compere`` does not.
    """

    if len(word) < 4:
        return None
    best = ""
    best_ratio = 0.0
    second = 0.0
    for candidate in VERB_OPERATIONS:
        ratio = SequenceMatcher(None, word, candidate).ratio()
        if ratio > best_ratio:
            second = best_ratio
            best_ratio = ratio
            best = candidate
        elif ratio > second:
            second = ratio
    if best and best_ratio >= 0.84 and best_ratio - second >= 0.1:
        return best
    return None


def attribute_for(word: str) -> str | None:
    """Map one word to a stored attribute key."""

    return ATTRIBUTE_TRIGGERS.get(word)


def domain_attributes(domain: str) -> tuple[str, ...]:
    return DOMAIN_ATTRIBUTES.get(domain, ())


def is_compare_marker(word: str) -> bool:
    return word in COMPARE_MARKERS


__all__ = [
    "ATTRIBUTE_TRIGGERS",
    "AUXILIARIES",
    "COMPARATIVES",
    "COMPARE_MARKERS",
    "CONJUNCTIONS",
    "CONVERSATION_WORDS",
    "CORRECTION_CUES",
    "DEMONSTRATIVES",
    "DETERMINERS",
    "DOCUMENT_WORDS",
    "DOMAIN_ATTRIBUTES",
    "DOMAIN_TRIGGERS",
    "FILLERS",
    "KIND_DEFAULT_METRIC",
    "KIND_WORDS",
    "LIST_WORDS",
    "NEGATIONS",
    "NON_ENTITY_WORDS",
    "OUTPUT_PHRASES",
    "PHRASE_ATTRIBUTES",
    "PHRASE_METRICS",
    "PLURAL_PRONOUNS",
    "PREPOSITIONS",
    "QUESTION_WORDS",
    "REFERENCE_PRONOUNS",
    "SCOPE_PREPOSITIONS",
    "SEQUENCE_MARKERS",
    "STEP_WORDS",
    "SUMMARY_WORDS",
    "SUPERLATIVES",
    "TEMPORAL_WORDS",
    "UNSUPPORTED_VERBS",
    "VERB_OPERATIONS",
    "attribute_for",
    "domain_attributes",
    "fuzzy_verb",
    "is_compare_marker",
    "kind_for",
    "operation_for",
    "phrase_at",
]
