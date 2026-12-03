"""Deterministic inverted index with BM25 ranking for the curated library.

The index is built once from the entries and is read-only afterwards, so the
same query against the same knowledge state always produces the same ranking.
Field weights make a title match stronger than a body match, exact matches stay
stronger than approximate ones, and every number below is a documented constant
rather than a learned parameter — there are no embeddings anywhere in here.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - import cycle guard
    from engines.knowledge import KnowledgeEntry

#: How much a match in each field is worth. A title match says more about the
#: topic than the same word buried in the body, and a tag is the weakest signal.
FIELD_WEIGHTS: dict[str, float] = {
    "title": 3.0,
    "keywords": 2.0,
    "aliases": 2.0,
    "body": 1.0,
    "tags": 0.5,
}

#: Okapi BM25 constants. Left at the published defaults: term saturation at
#: k1=1.5 and length normalisation at b=0.75.
K1 = 1.5
B = 0.75

#: Lower bound on BM25 idf for small packs. Okapi's formula collapses towards zero
#: when a term appears in every document, which happens by construction in a
#: two-entry pack: the word that distinguishes nothing there is exactly the word
#: the user typed, and pure BM25 then scores it below the match floor. The bound
#: applies only up to SMALL_PACK_LIMIT entries, so the curated corpus keeps plain
#: BM25 (where common words *should* score near zero).
IDF_FLOOR = 1.0
SMALL_PACK_LIMIT = 20

#: Added per token when one of the entry's curated multi-word terms (a keyword or
#: an alternate phrasing) is contained in the query. A specific topic whose
#: curated phrase covers the question should beat a broader topic that merely
#: repeats one word, e.g. "plants turn sunlight into food" over "Plants".
PHRASE_MATCH_WEIGHT = 1.5

#: Added when every query word appears in the entry's title. A title that answers
#: the whole question is a better match than an entry that merely repeats one of
#: the words in its body; measured against the authored suite ("ancient egypt"
#: must not resolve to "Egypt").
TITLE_COVERAGE_BONUS = 6.0

#: A query word shorter than this is never used for prefix matching.
MIN_PREFIX = 3

#: How many prefix-expanded terms one query word may contribute.
MAX_PREFIX_TERMS = 8

_STOPWORDS = {
    "a",
    "about",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "can",
    "could",
    "define",
    "definition",
    "did",
    "do",
    "does",
    "explain",
    "for",
    "from",
    "how",
    "in",
    "is",
    "it",
    "its",
    "me",
    "mean",
    "meaning",
    "of",
    "on",
    "or",
    "please",
    "tell",
    "that",
    "the",
    "their",
    "them",
    "there",
    "these",
    "they",
    "thing",
    "this",
    "to",
    "was",
    "were",
    "what",
    "whats",
    "when",
    "where",
    "which",
    "who",
    "why",
    "with",
    "work",
    "works",
}

#: Words that carry no topic content in a question. They are *indexed* like any
#: other word (so "brain" still matches), but they are excluded from the coverage
#: denominator: a paraphrase like "why does time slow down when you move quickly"
#: must not be rejected because "down" or "you" explain nothing.
LIGHT_WORDS: frozenset[str] = frozenset(
    {
        "always",
        "carry",
        "carries",
        "down",
        "each",
        "every",
        "get",
        "gets",
        "getting",
        "happen",
        "happens",
        "into",
        "keep",
        "keeps",
        "move",
        "moves",
        "only",
        "our",
        "over",
        "quickly",
        "rise",
        "rises",
        "safely",
        "turn",
        "turns",
        "use",
        "uses",
        "using",
        "usually",
        "we",
        "when",
        "you",
        "your",
    }
)

#: Bounded synonym table: common paraphrases the curated packs do not spell out.
#: Every group is one concept, so expansion cannot map two concepts together.
_SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("big", "large", "huge", "enormous"),
    ("small", "little", "tiny"),
    ("fast", "quick", "rapid"),
    ("slow", "sluggish"),
    ("begin", "start"),
    ("end", "finish", "stop"),
    ("buy", "purchase"),
    ("sell", "sale"),
    ("use", "usage", "utilise", "utilize"),
    ("make", "create", "produce"),
    ("build", "construct", "build"),
    ("fix", "repair", "mend"),
    ("job", "work", "employment"),
    ("money", "cash", "currency"),
    ("doctor", "physician"),
    ("illness", "disease", "sickness"),
    ("car", "automobile", "vehicle"),
    ("house", "home", "dwelling"),
    ("child", "kid"),
    ("teacher", "instructor"),
    ("student", "pupil", "learner"),
    ("computer", "pc"),
    ("program", "software", "application"),
    ("bug", "defect", "fault"),
    ("error", "mistake"),
    ("store", "save", "keep"),
    ("remove", "delete", "erase"),
    ("show", "display"),
    ("count", "number", "amount"),
    ("average", "mean"),
    ("rise", "increase", "grow"),
    ("fall", "decrease", "drop"),
    ("hot", "warm"),
    ("cold", "cool", "chilly"),
    ("wet", "damp"),
    ("dry", "arid"),
    ("smart", "clever", "intelligent"),
    ("regulation", "rule"),
    ("war", "conflict"),
    ("wealth", "riches"),
    # "power" and "energy" are different physical quantities, "light" is not
    # "bright", and a law is not an act. Groups are concepts here, so a word that
    # only sometimes means the same thing is left out rather than merged.
    ("sound", "noise"),
    ("food", "nourishment"),
    ("sleep", "rest"),
    ("run", "sprint"),
    ("walk", "stroll"),
    ("look", "see", "view"),
    ("say", "tell", "speak"),
    ("think", "believe"),
    ("roughly", "approximately", "about"),
    ("often", "frequently"),
    ("always", "constantly"),
    ("never", "not"),
    ("giant", "massive", "gigantic"),
    ("ocean", "sea"),
    ("river", "stream"),
    ("mountain", "peak", "summit"),
    ("planet", "world"),
    ("star", "sun"),
    ("disease", "ailment"),
    ("medicine", "drug", "remedy"),

    ("price", "cost"),
    ("profit", "gain", "earnings"),
    ("loss", "deficit"),
    ("vote", "ballot"),
    ("leader", "ruler", "head"),
    ("ancient", "old"),
    ("modern", "recent", "new"),
    ("famous", "renowned"),
    ("danger", "risk", "hazard"),
    ("safe", "secure"),
    ("clean", "pure"),
    ("dirty", "polluted"),
)

#: Roman and arabic numerals that name the same thing, so "world war 2" and
#: "World War II" produce the same token. Only numerals that stand alone are
#: rewritten, and only up to twenty, which covers the curated titles.
_NUMERALS: dict[str, str] = {
    "1": "#1",
    "2": "#2",
    "3": "#3",
    "4": "#4",
    "5": "#5",
    "6": "#6",
    "7": "#7",
    "8": "#8",
    "9": "#9",
    "10": "#10",
    "i": "#1",
    "ii": "#2",
    "iii": "#3",
    "iv": "#4",
    "v": "#5",
    "vi": "#6",
    "vii": "#7",
    "viii": "#8",
    "ix": "#9",
    "x": "#10",
    "xi": "#11",
    "xii": "#12",
    "xiii": "#13",
    "xiv": "#14",
    "xv": "#15",
    "xvi": "#16",
    "xvii": "#17",
    "xviii": "#18",
    "xix": "#19",
    "xx": "#20",
}


def tokenize(text: str) -> list[str]:
    """Split text into stemmed, stop-word-free tokens, in order.

    ``π`` is kept because the curated packs spell the constant out; everything
    else is a letter or digit run. The result is a list rather than a set because
    phrase matching needs the original order.
    """

    words = re.findall(r"[a-z0-9π]+", (text or "").lower())
    tokens: list[str] = []
    for position, word in enumerate(words):
        numeral = _NUMERALS.get(word)
        # A leading "i" is the pronoun, not the first of something.
        if numeral is not None and position > 0:
            tokens.append(numeral)
            continue
        if word in _STOPWORDS or (len(word) < 2 and not word.isdigit()):
            continue
        tokens.append(stem(word))
    return tokens


def stem(word: str) -> str:
    """Bounded, deterministic suffix stripping.

    Only the plural and verb endings that actually appear in English query text
    are removed, in a fixed order, and only when the remaining word is still at
    least three characters. This is deliberately not a full Porter stemmer: it
    must never merge two different concepts just to improve recall.
    """

    if len(word) <= 3 or not word.isalpha():
        return word
    for suffix, replacement in (
        ("ies", "y"),
        ("ied", "y"),
        ("sses", "ss"),
        ("ches", "ch"),
        ("shes", "sh"),
        ("xes", "x"),
        ("ing", ""),
        ("edly", "e"),
        ("ed", ""),
        ("ly", ""),
        ("es", ""),
        ("s", ""),
    ):
        if not word.endswith(suffix):
            continue
        if suffix in ("s", "es") and word.endswith("ss"):
            continue
        candidate = word[: -len(suffix)] + replacement
        if len(candidate) < 3:
            continue
        # "gas" must not become "ga"; "buses" may become "buse".
        if suffix in ("s", "ing", "ed") and len(candidate) < 4 and len(word) < 6:
            continue
        return candidate
    return word


def synonyms(word: str) -> frozenset[str]:
    """Paraphrases of a *stemmed* word, including the word itself."""

    group = _SYNONYMS.get(word)
    if group is None:
        return frozenset((word,))
    return group | {word}


def expand(tokens: list[str]) -> list[str]:
    """Token list plus the paraphrases of each token, order preserved."""

    expanded = list(tokens)
    seen = set(tokens)
    for token in tokens:
        for synonym in sorted(synonyms(token)):
            if synonym not in seen:
                seen.add(synonym)
                expanded.append(synonym)
    return expanded


#: word -> set of paraphrase stems, derived once from the groups above. Keyed by
#: stem because queries are stemmed before lookup.
_SYNONYMS: dict[str, frozenset[str]] = {}
for _group in _SYNONYM_GROUPS:
    _stems = frozenset(stem(item) for item in _group)
    for _item in _stems:
        _SYNONYMS[_item] = _SYNONYMS.get(_item, frozenset()) | _stems
del _group, _stems, _item


@dataclass(slots=True)
class KnowledgeIndex:
    """Inverted index and BM25 ranker over a tuple of knowledge entries."""

    entries: tuple[KnowledgeEntry, ...]
    postings: dict[str, dict[int, dict[str, int]]] = field(default_factory=dict)
    lengths: list[dict[str, int]] = field(default_factory=list)
    averages: dict[str, float] = field(default_factory=dict)
    positions: dict[str, int] = field(default_factory=dict)
    _term_tokens: list[frozenset[str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._build()

    # -- construction -----------------------------------------------------
    def _fields(self, entry: KnowledgeEntry) -> dict[str, str]:
        return {
            "title": entry.title,
            "keywords": " ".join(entry.keywords),
            "aliases": " ".join((*entry.aliases, *entry.synonyms)),
            "body": entry.body,
            "tags": " ".join(entry.tags),
        }

    def _build(self) -> None:
        total = {name: 0 for name in FIELD_WEIGHTS}
        for position, entry in enumerate(self.entries):
            self.positions.setdefault(entry.key, position)
            counts: dict[str, int] = {}
            for name, text in self._fields(entry).items():
                tokens = tokenize(text)
                counts[name] = len(tokens)
                total[name] += len(tokens)
                for token in tokens:
                    fields = self.postings.setdefault(token, {}).setdefault(position, {})
                    fields[name] = fields.get(name, 0) + 1
            self.lengths.append(counts)
            self._term_tokens.append(
                frozenset(tokenize(" ".join(entry.all_terms())))
            )
        size = max(1, len(self.entries))
        self.averages = {name: max(1.0, total[name] / size) for name in FIELD_WEIGHTS}

    # -- ranking ----------------------------------------------------------
    def idf(self, token: str) -> float:
        """BM25 inverse document frequency, floored so small packs stay rankable."""

        documents = len(self.postings.get(token, {}))
        if documents == 0:
            return 0.0
        total = len(self.entries)
        value = math.log(1.0 + (total - documents + 0.5) / (documents + 0.5))
        if total <= SMALL_PACK_LIMIT:
            return max(IDF_FLOOR, value)
        return value

    def _weights(self, token: str) -> dict[int, float]:
        """Contribution of one indexed token to each entry, field-weighted."""

        contributions: dict[int, float] = {}
        idf = self.idf(token)
        if idf <= 0.0:
            return contributions
        for position, fields in self.postings.get(token, {}).items():
            lengths = self.lengths[position]
            score = 0.0
            for name, count in fields.items():
                average = self.averages[name]
                denominator = count + K1 * (1.0 - B + B * lengths[name] / average)
                score += FIELD_WEIGHTS[name] * idf * count * (K1 + 1.0) / denominator
            contributions[position] = score
        return contributions

    def query_tokens(self, query: str) -> list[str]:
        """Tokens used for matching: stopped, stemmed, then synonym-expanded."""

        base = tokenize(query)
        lowered = (query or "").lower()
        # A quoted phrase is searched literally as well as token by token.
        for phrase in re.findall(r'"([^"]+)"', lowered):
            base.extend(tokenize(phrase))
        return expand(base)

    def phrase(self, query: str) -> str | None:
        """The first quoted phrase in the query, normalised, if any."""

        match = re.search(r'"([^"]+)"', (query or "").lower())
        if match:
            return " ".join(tokenize(match.group(1)))
        return None

    def scores(self, query: str) -> dict[int, float]:
        """BM25 score per matching entry position.

        ``query`` must already be normalised (lead-ins removed) by the caller.
        Exact title and key matches are not handled here; the engine adds them.
        """

        query_tokens = self.query_tokens(query)
        if not query_tokens:
            return {}
        # Base tokens (no synonyms, no expansion) drive the title-coverage bonus:
        # a paraphrase matching the title only weakly is not the same as the
        # question naming the title's own words.
        base = tokenize(query)
        base_set = set(base)
        weighted: dict[int, float] = {}
        if base:
            for position, entry in enumerate(self.entries):
                title_tokens = set(tokenize(entry.title)) | {entry.key}
                if title_tokens.issuperset(base):
                    weighted[position] = TITLE_COVERAGE_BONUS
                # Longest curated multi-word term fully present in the question.
                best_phrase = 0
                for term in entry.all_terms():
                    phrase_tokens = tokenize(term)
                    if len(phrase_tokens) < 2 or len(phrase_tokens) <= best_phrase:
                        continue
                    if set(phrase_tokens).issubset(base_set):
                        best_phrase = len(phrase_tokens)
                if best_phrase:
                    weighted[position] = weighted.get(position, 0.0) + (
                        PHRASE_MATCH_WEIGHT * best_phrase
                    )
        for token in query_tokens:
            # Repeated query tokens (once from the query, once from a synonym)
            # must not double count, so keep the strongest contribution.
            contributions = self._weights(token)
            if not contributions and len(token) >= MIN_PREFIX:
                for candidate in self._prefix_candidates(token):
                    for position, value in self._weights(candidate).items():
                        contributions[position] = max(
                            contributions.get(position, 0.0), value
                        )
            for position, value in contributions.items():
                weighted[position] = weighted.get(position, 0.0) + value

        phrase = self.phrase(query)
        if phrase:
            # Tokenised phrase containment: cheap, deterministic, and it cannot
            # match a partial word because every token is separated by a space.
            for position, entry in enumerate(self.entries):
                haystack = " ".join(tokenize(f"{entry.title} {entry.body}"))
                if phrase in haystack:
                    weighted[position] = weighted.get(position, 0.0) + 2.0
        return weighted

    def _prefix_candidates(self, token: str) -> list[str]:
        return sorted(
            candidate
            for candidate in self.postings
            if candidate.startswith(token) and candidate != token
        )[:MAX_PREFIX_TERMS]

    def rank(self, query: str) -> list[tuple[float, KnowledgeEntry]]:
        """All entries with a non-zero score, best first, ties by key."""

        scores = self.scores(query)
        ordered = sorted(
            scores.items(), key=lambda item: (-item[1], self.entries[item[0]].key)
        )
        return [(score, self.entries[position]) for position, score in ordered]

    def search(self, query: str, limit: int = 5) -> list[KnowledgeEntry]:
        """Ranked results for a browse/search box."""

        return [entry for _, entry in self.rank(query)[:limit]]

    def related(self, entry: KnowledgeEntry, limit: int = 3) -> list[KnowledgeEntry]:
        """Entries that share distinctive vocabulary with ``entry``.

        This is a *lexical* neighbour list for browsing only; curated typed
        relationships live in ``engines.knowledge_graph``.
        """

        tokens = tokenize(f"{entry.title} {' '.join(entry.keywords)} {entry.body}")
        scores: dict[str, float] = {}
        idf_by_token = {token: self.idf(token) for token in set(tokens)}
        for position, candidate in enumerate(self.entries):
            if candidate.key == entry.key:
                continue
            shared = self._term_tokens[position] & set(tokens)
            if not shared:
                continue
            scores[candidate.key] = sum(
                idf_by_token.get(token, 0.0) for token in shared
            )
        ordered = sorted(
            (score, key) for key, score in scores.items() if score > 0.0
        )
        ordered.sort(key=lambda item: (-item[0], item[1]))
        by_key = {candidate.key: candidate for candidate in self.entries}
        return [by_key[key] for _, key in ordered[:limit]]

    def unknown_subject(self, query: str) -> str | None:
        """The unknown word a question is *about*, if there is one.

        A question asks about the noun after "of" or "about": "the chemical formula
        of unobtainium", "the history of the Atlantis empire". When that word
        appears in no entry, the question is about something the library has never
        seen, and no amount of surrounding real vocabulary makes it answerable.
        Travel adjectives and verbs elsewhere in the sentence ("fall downwards") are
        deliberately not treated this way; they decorate a known subject.
        """

        words = re.findall(r"[a-z0-9π']+", (query or "").lower())
        for position, word in enumerate(words[:-1]):
            if word not in ("of", "about"):
                continue
            # "the capital of the united kingdom": skip function words before
            # deciding which noun the question is about.
            for following in words[position + 1 :]:
                if following in _STOPWORDS or following in LIGHT_WORDS:
                    continue
                token = stem(following)
                if token and token not in self.postings:
                    return following
                break
        return None

    def coverage(self, entry: KnowledgeEntry, query: str) -> float:
        """Fraction of the query's *content* tokens the entry can explain.

        Light words are dropped from the denominator only; the index still contains
        them, so matching is unaffected.
        """

        tokens = {token for token in tokenize(query) if token not in LIGHT_WORDS}
        if not tokens:
            return 0.0
        position = self.positions.get(entry.key)
        if position is None:
            return 0.0
        available = set(self._term_tokens[position])
        matched = sum(1 for token in tokens if token in available)
        return matched / len(tokens)
