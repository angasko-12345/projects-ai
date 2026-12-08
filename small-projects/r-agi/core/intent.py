"""Rule-based intent classification.

Ordered regex rules, keyword sets, arithmetic heuristics and a small fuzzy
matcher. No model, no embeddings: just patterns a human can read and extend.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from enum import Enum
from typing import Final


class Intent(str, Enum):
    """Every intent R-AGI can recognise."""

    COMMAND = "command"
    GREETING = "greeting"
    FAREWELL = "farewell"
    THANKS = "thanks"
    APOLOGY = "apology"
    IDENTITY = "identity"
    CAPABILITIES = "capabilities"
    HOW_ARE_YOU = "how_are_you"
    JOKE = "joke"
    RIDDLE = "riddle"
    MATH = "math"
    PLOT = "plot"
    MEMORY_SAVE = "memory_save"
    MEMORY_RECALL = "memory_recall"
    MEMORY_FORGET = "memory_forget"
    MEMORY_CLEAR = "memory_clear"
    DOCUMENT_SUMMARY = "document_summary"
    DOCUMENT_SEARCH = "document_search"
    DOCUMENT_QUESTION = "document_question"
    KNOWLEDGE = "knowledge"
    TIME = "time"
    DATE = "date"
    DIAGNOSTICS = "diagnostics"
    HELP = "help"
    FOLLOW_UP = "follow_up"
    OPINION = "opinion"
    COMPLIMENT = "compliment"
    INSULT = "insult"
    SMALLTALK = "smalltalk"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class IntentMatch:
    """Classification result with confidence and extracted slots."""

    intent: Intent
    confidence: float
    sentiment: str = "neutral"
    subject: str = ""
    entities: dict[str, str] = field(default_factory=dict)
    matched_rule: str = ""

    def entity(self, key: str, default: str = "") -> str:
        return self.entities.get(key, default)


_SENTENCE_SPACE = re.compile(r"\s+")
_QUESTION_LEAD = re.compile(
    r"^(?:please\s+)?(?:can you\s+|could you\s+)?(?:tell me\s+)?(?:about\s+)?",
    re.IGNORECASE,
)

_FRUSTRATION_WORDS: Final[tuple[str, ...]] = (
    "stuck",
    "broken",
    "doesn't work",
    "does not work",
    "not working",
    "wrong",
    "angry",
    "frustrated",
    "frustrating",
    "annoying",
    "useless",
    "hate",
    "ugh",
    "damn",
    "wtf",
    "pointless",
)
_POSITIVE_WORDS: Final[tuple[str, ...]] = (
    "thanks",
    "thank you",
    "great",
    "love",
    "awesome",
    "nice",
    "perfect",
    "helpful",
    "brilliant",
    "excellent",
)

_FUZZY_GREETINGS = ("hello", "hi", "hey", "good morning", "good evening", "howdy", "greetings")
_FUZZY_FAREWELLS = ("bye", "goodbye", "see you", "see ya", "later", "good night")
_FUZZY_THANKS = ("thanks", "thank you", "thx", "cheers", "appreciate it")


def detect_sentiment(text: str) -> str:
    """Coarse sentiment used only to soften the assistant's sarcasm."""

    lowered = text.lower()
    if any(word in lowered for word in _FRUSTRATION_WORDS):
        return "frustrated"
    if any(word in lowered for word in _POSITIVE_WORDS):
        return "positive"
    return "neutral"


def _fuzzy_ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


class IntentClassifier:
    """Deterministic intent classifier."""

    @staticmethod
    def _document_question_query(text: str) -> str:
        """Extract the topic of a question aimed at the whole document library."""

        patterns = (
            r"^(?:what|which) (?:do|does) (?:the |my |these |all )?(?:documents?|files?|library)"
            r" (?:say|tell me|contain)(?: about| on| regarding)?[,:]?\s*(?P<query>.+)$",
            r"^according to (?:the |my |these |all )?(?:documents?|files?|library)[,:]?\s*"
            r"(?P<query>.+)$",
            r"^(?:search|look|scan|dig) (?:across |through |inside )?(?:the |my |all )?"
            r"(?:documents|files|library) (?:for|about)\s*(?P<query>.+)$",
            r"^which (?:document|file) (?:mentions|talks about|covers|says)\s*(?P<query>.+)$",
            r"^(?:in|across) (?:my|the|all) (?:documents|files)[,:]?\s*(?P<query>.+)$",
        )
        for pattern in patterns:
            match = re.match(pattern, text, re.IGNORECASE)
            if not match:
                continue
            query = match.group("query").strip(" \"'?:.,")
            if len(query) >= 2:
                return query
        return ""

    def classify(self, text: str) -> IntentMatch:
        original = (text or "").strip()
        normalised = _SENTENCE_SPACE.sub(" ", original)
        lowered = normalised.lower()
        sentiment = detect_sentiment(normalised)

        if not normalised:
            return IntentMatch(Intent.UNKNOWN, 0.0, sentiment=sentiment)

        if normalised.startswith("/"):
            return IntentMatch(
                Intent.COMMAND,
                1.0,
                sentiment=sentiment,
                subject=normalised,
                entities={"command_line": normalised},
                matched_rule="slash-command",
            )

        match = self._explicit_rules(lowered, normalised, sentiment)
        if match is not None:
            return match

        if _looks_like_math(normalised):
            return IntentMatch(
                Intent.MATH,
                0.86,
                sentiment=sentiment,
                subject=normalised,
                entities={"expression": normalised},
                matched_rule="math-heuristic",
            )

        match = self._fuzzy_short_phrase(lowered, sentiment)
        if match is not None:
            return match

        if _looks_like_question(lowered):
            subject = _strip_lead_ins(normalised)
            return IntentMatch(
                Intent.KNOWLEDGE,
                0.62,
                sentiment=sentiment,
                subject=subject,
                entities={"subject": subject},
                matched_rule="question-shape",
            )

        return IntentMatch(
            Intent.UNKNOWN,
            0.25,
            sentiment=sentiment,
            subject=normalised,
            matched_rule="fallback",
        )

    # -- rule table -------------------------------------------------------
    def _explicit_rules(
        self, lowered: str, original: str, sentiment: str
    ) -> IntentMatch | None:
        # Memory housekeeping comes before generic save/forget.
        if re.search(
            r"^(?:please\s+)?(?:clear|wipe|erase|reset|empty)\s+(?:your\s+|all\s+)?"
            r"(?:memory|memories|remembered facts|everything you know)\b",
            lowered,
        ) or re.search(r"\bforget everything\b|\bclear (?:all )?memories\b", lowered):
            return IntentMatch(Intent.MEMORY_CLEAR, 0.97, sentiment=sentiment,
                               matched_rule="memory-clear")

        save = re.match(
            r"^(?:please\s+)?(?:remember|save|note|store|keep (?:in mind|track of))\b"
            r"\s*(?:that|this|:|-)?\s*(.+)$",
            original,
            re.IGNORECASE,
        )
        if save and save.group(1).strip():
            fact = save.group(1).strip()
            if not re.fullmatch(r"(?:it|this|that)[.!]?", fact.lower()):
                return IntentMatch(
                    Intent.MEMORY_SAVE,
                    0.95,
                    sentiment=sentiment,
                    subject=fact,
                    entities={"fact": fact},
                    matched_rule="remember",
                )

        name = re.match(r"^(?:my name is|call me|i am called)\s+(.+?)[.!]?$", original, re.IGNORECASE)
        if name:
            fact = f"my name is {name.group(1).strip()}"
            return IntentMatch(
                Intent.MEMORY_SAVE,
                0.9,
                sentiment=sentiment,
                subject=fact,
                entities={"fact": fact, "category": "identity"},
                matched_rule="name-introduction",
            )

        recall = re.search(
            r"\b(?:what do you (?:remember|know about me)|what have i told you|"
            r"do you remember|recall|what(?:'s| is) my name|what did i (?:tell|say))\b",
            lowered,
        )
        if recall:
            query = re.sub(
                r"^(?:what do you remember(?: about)?|do you remember|recall|"
                r"what did i (?:tell|say)(?: about)?|what(?:'s| is) my name)\s*",
                "",
                original,
                flags=re.IGNORECASE,
            ).strip(" ?.!")
            if lowered.strip(" ?.!").endswith("my name") or "my name" in lowered:
                query = "name"
            return IntentMatch(
                Intent.MEMORY_RECALL,
                0.93,
                sentiment=sentiment,
                subject=query,
                entities={"query": query},
                matched_rule="recall",
            )

        forget = re.match(
            r"^(?:please\s+)?forget\b\s*(?:about|that|:)?\s*(.*)$", original, re.IGNORECASE
        )
        if forget:
            target = forget.group(1).strip()
            return IntentMatch(
                Intent.MEMORY_FORGET,
                0.92,
                sentiment=sentiment,
                subject=target,
                entities={"query": target},
                matched_rule="forget",
            )

        if re.match(r"^(?:please\s+)?(?:plot|graph|draw|sketch)\b", lowered) or re.search(
            r"^(?:please\s+)?show (?:me )?(?:a |the )?graph\b", lowered
        ):
            return IntentMatch(
                Intent.PLOT,
                0.95,
                sentiment=sentiment,
                subject=original,
                entities={"expression": original},
                matched_rule="plot",
            )

        if re.match(
            r"^(?:please\s+)?(?:solve|simplify|factor|factorise|factorize|expand|"
            r"differentiate|integrate|calculate|compute|evaluate|derive)\b",
            lowered,
        ):
            return IntentMatch(
                Intent.MATH,
                0.94,
                sentiment=sentiment,
                subject=original,
                entities={"expression": original},
                matched_rule="math-verb",
            )

        if re.search(r"\b(derivative|integral)\b", lowered):
            return IntentMatch(
                Intent.MATH,
                0.9,
                sentiment=sentiment,
                subject=original,
                entities={"expression": original},
                matched_rule="math-keyword",
            )

        if re.search(r"\bpercent(?:age)?\b", lowered) or re.search(
            r"\b(?:what|how much) is \d", lowered
        ):
            if re.search(r"\d", lowered) and not _math_noise(original):
                return IntentMatch(
                    Intent.MATH,
                    0.88,
                    sentiment=sentiment,
                    subject=original,
                    entities={"expression": original},
                    matched_rule="percentage",
                )

        doc_question = self._document_question_query(original)
        if doc_question:
            return IntentMatch(
                Intent.DOCUMENT_QUESTION,
                0.9,
                sentiment=sentiment,
                subject=doc_question,
                entities={"query": doc_question},
                matched_rule="document-question",
            )

        doc_summary = re.search(
            r"\b(?:summari[sz]e|summary of|tl;?dr)\b.*\b(?:document|file|pdf|text|page)\b",
            lowered,
        ) or re.search(r"\b(?:summari[sz]e|summary of) (?:this|the|it)\b", lowered)
        if doc_summary:
            return IntentMatch(Intent.DOCUMENT_SUMMARY, 0.9, sentiment=sentiment,
                               matched_rule="document-summary")

        direct_search = re.match(
            r"^(?:please\s+)?(?:search|find|look for|locate)\s+(?:in\s+)?"
            r"(?:the\s+|this\s+|that\s+|my\s+)?(?:document|file|pdf|text|page)\s*"
            r"(?:for|about|:)?\s*(.+)$",
            original,
            re.IGNORECASE,
        )
        if direct_search:
            query = direct_search.group(1).strip(" \"'?:.")
            return IntentMatch(
                Intent.DOCUMENT_SEARCH,
                0.9,
                sentiment=sentiment,
                subject=query,
                entities={"query": query},
                matched_rule="document-search-direct",
            )

        doc_search = re.search(
            r"\b(?:search|find|look for|locate|where(?:'s| is))\b.*"
            r"\b(?:in|within|inside)\b.*\b(?:document|file|pdf|text|page)\b",
            lowered,
        )
        if doc_search:
            query = re.sub(
                r"^.*?\b(?:search|find|look for|locate)\b\s*", "", original, flags=re.IGNORECASE
            )
            query = re.split(
                r"\s+(?:in|within|inside)\s+(?:the\s+)?(?:document|file|pdf|text|page)\b",
                query,
                flags=re.IGNORECASE,
            )[0]
            query = query.strip(' "\'?:')
            return IntentMatch(
                Intent.DOCUMENT_SEARCH,
                0.88,
                sentiment=sentiment,
                subject=query,
                entities={"query": query},
                matched_rule="document-search",
            )

        if re.match(r"^(?:what(?:'s| is) )?the time\b", lowered) or re.search(
            r"\bwhat time is it\b|\bcurrent time\b|\btime please\b", lowered
        ):
            return IntentMatch(Intent.TIME, 0.95, sentiment=sentiment, matched_rule="time")

        if re.match(r"^(?:what(?:'s| is) )?(?:the |today(?:'s| is)? )?date\b", lowered) or re.search(
            r"\bwhat(?:'s| is) (?:today(?:'s)? )?(?:date|day)\b", lowered
        ):
            return IntentMatch(Intent.DATE, 0.94, sentiment=sentiment, matched_rule="date")

        if re.search(
            r"\b(diagnostics?|system status|system health|resource usage|cpu usage|"
            r"ram usage|memory usage|disk usage|disk space|uptime)\b",
            lowered,
        ):
            return IntentMatch(Intent.DIAGNOSTICS, 0.92, sentiment=sentiment,
                               matched_rule="diagnostics")

        joke_ask = re.search(
            r"\b(?:tell me (?:a|something)|say something|got any|know any|make me laugh)\b",
            lowered,
        ) and re.search(r"\b(?:joke|funny|laugh)\b", lowered)
        if (
            joke_ask
            or re.fullmatch(r"(?:a )?joke[.!?]?", lowered)
            or re.search(r"\b(?:another|one more|a different|a new) (?:joke|one)\b", lowered)
        ):
            return IntentMatch(Intent.JOKE, 0.95, sentiment=sentiment, matched_rule="joke")

        if re.search(r"\b(?:riddle|brain teaser|puzzle me)\b", lowered):
            return IntentMatch(Intent.RIDDLE, 0.94, sentiment=sentiment, matched_rule="riddle")

        if re.match(r"^(?:what can you do|what do you do|capabilities|abilities)\b", lowered) or re.search(
            r"\bhow do i use (?:you|this)\b", lowered
        ):
            return IntentMatch(Intent.CAPABILITIES, 0.94, sentiment=sentiment,
                               matched_rule="capabilities")

        if re.match(r"^(?:help|commands|command list)\b", lowered) or "what are your commands" in lowered:
            return IntentMatch(Intent.HELP, 0.93, sentiment=sentiment, matched_rule="help")

        if re.search(
            r"\b(?:who|what) are you\b|\byour name\b|\bare you (?:an? )?(?:ai|artificial|chatgpt|gpt|llm|"
            r"real agi|agi|human|robot|alive|conscious|sentient)\b|"
            r"\bare you real\b|\bwhat does r-?agi mean\b|\bwhat is r-?agi\b",
            lowered,
        ):
            return IntentMatch(Intent.IDENTITY, 0.94, sentiment=sentiment, matched_rule="identity")

        if re.match(r"^(?:hi|hello|hey|yo|howdy|greetings|good (?:morning|afternoon|evening|day))\b", lowered):
            return IntentMatch(Intent.GREETING, 0.96, sentiment=sentiment, matched_rule="greeting")

        if re.match(r"^(?:bye|goodbye|good bye|see you|see ya|farewell|later|good night|night)\b", lowered):
            return IntentMatch(Intent.FAREWELL, 0.95, sentiment=sentiment, matched_rule="farewell")

        if re.match(r"^(?:thanks|thank you|thx|ty|cheers|much appreciated|appreciate it)\b", lowered):
            return IntentMatch(Intent.THANKS, 0.96, sentiment="positive", matched_rule="thanks")

        if re.match(r"^(?:sorry|my bad|apologies|i apologize)\b", lowered):
            return IntentMatch(Intent.APOLOGY, 0.93, sentiment=sentiment, matched_rule="apology")

        if re.search(r"\bhow are you\b|\bhow(?:'s| is) it going\b|\bhow do you feel\b", lowered):
            return IntentMatch(Intent.HOW_ARE_YOU, 0.95, sentiment=sentiment, matched_rule="how-are-you")

        if re.search(
            r"\b(?:you(?:'re| are) (?:great|awesome|amazing|brilliant|the best)|"
            r"good (?:job|work)|nice work|well done|i like you|love you)\b",
            lowered,
        ):
            return IntentMatch(Intent.COMPLIMENT, 0.9, sentiment="positive",
                               matched_rule="compliment")

        if re.search(
            r"\b(?:you(?:'re| are) (?:stupid|dumb|useless|worthless|annoying)|"
            r"you suck|shut up)\b",
            lowered,
        ):
            return IntentMatch(Intent.INSULT, 0.9, sentiment="frustrated", matched_rule="insult")

        if re.search(r"\bwhat do you think\b|\byour opinion\b|\bthoughts on\b", lowered):
            subject = re.sub(
                r"^.*?\b(?:what do you think (?:about|of)|your opinion (?:on|about)|thoughts on)\b\s*",
                "",
                original,
                flags=re.IGNORECASE,
            ).strip(" ?.!")
            return IntentMatch(
                Intent.OPINION,
                0.88,
                sentiment=sentiment,
                subject=subject,
                entities={"subject": subject},
                matched_rule="opinion",
            )

        if re.fullmatch(
            r"(?:more|any more|anything else|any others|one more|more please|"
            r"another please|keep them coming|go on|continue|keep going|"
            r"another(?: one)?|next|and\?|why\?|why|"
            r"tell me more|explain(?: that| this)?|details|elaborate)[.!?]?",
            lowered,
        ):
            return IntentMatch(Intent.FOLLOW_UP, 0.9, sentiment=sentiment,
                               matched_rule="follow-up")

        if re.search(
            r"^(?:i(?:'m| am) (?:tired|happy|sad|bored|excited|anxious|stressed|"
            r"lonely|alone|isolated|overwhelmed|exhausted|frustrated|annoyed|"
            r"confused|okay|fine|"
            r"good|great)|i feel|my day|my week|i had a)\b",
            lowered,
        ) or re.search(
            r"^(?:i(?:'m| am) (?:working|studying|learning|trying|reading|playing)|"
            r"i have (?:a |an )?(?:deadline|exam|test|assignment|project)|"
            r"i can(?:'t| not) (?:focus|concentrate|sleep)|"
            r"i need (?:a break|motivation|some motivation|to focus)|"
            r"i (?:love|like|enjoy|hate|can't stand) "
            r"(?:coffee|tea|music|programming|coding|games?|books?|movies?|films?)|"
            r"should i|what should i do|i don't know what to do|"
            r"i have no idea what to do|"
            r"it(?:'s| is) (?:raining|snowing|sunny|freezing|hot)|"
            r"the weekend|my weekend)\b",
            lowered,
        ):
            return IntentMatch(Intent.SMALLTALK, 0.82, sentiment=sentiment,
                               matched_rule="smalltalk")

        return None

    # -- fallbacks --------------------------------------------------------
    def _fuzzy_short_phrase(self, lowered: str, sentiment: str) -> IntentMatch | None:
        if len(lowered) > 24:
            return None
        candidates: tuple[tuple[tuple[str, ...], Intent], ...] = (
            (_FUZZY_GREETINGS, Intent.GREETING),
            (_FUZZY_FAREWELLS, Intent.FAREWELL),
            (_FUZZY_THANKS, Intent.THANKS),
        )
        best_score = 0.0
        best_intent: Intent | None = None
        for phrases, intent in candidates:
            for phrase in phrases:
                score = _fuzzy_ratio(lowered.strip(" !.?"), phrase)
                if score > best_score:
                    best_score = score
                    best_intent = intent
        if best_intent is not None and best_score >= 0.82:
            return IntentMatch(
                best_intent,
                0.68,
                sentiment=sentiment,
                matched_rule=f"fuzzy:{best_score:.2f}",
            )
        return None


# -- heuristics --------------------------------------------------------------
_MATH_HINT = re.compile(
    r"\d\s*[+\-*/^%]|[+\-*/^%]\s*\d|\d\s*!|[a-z]\s*\^\s*\d|"
    r"[a-zA-Z0-9)]\s*(?:<=|>=|<|>)\s*[a-zA-Z0-9(]|"
    r"\b(?:sqrt|cbrt|sin|cos|tan|cot|sec|csc|log|ln|exp|factorial|"
    r"derivative|integral|percent|percentage)\b",
    re.IGNORECASE,
)
_BARE_NUMBER = re.compile(r"^-?\d+(?:\.\d+)?$")
# Operation-first phrasings ("gcd of 12, 18", "mean of 4, 8"). A digit is
# required, so prose such as "the range of products we sell" stays out.
_TYPED_MATH = re.compile(
    r"^\s*(?:please\s+)?(?:find\s+)?(?:the\s+)?"
    r"(?:gcd|hcf|lcm|mean|average|median|mode|variance|standard\s+deviation|stdev|"
    r"determinant|inverse|transpose|rank|eigenvalues?|prime\s+factorization|"
    r"prime\s+factors?|divisors|limit|domain|range|compare)\b.*\d",
    re.IGNORECASE | re.DOTALL,
)
_PRIME_OR_MOD = re.compile(
    r"^\s*(?:is\s+)?-?\d+\s+(?:a\s+)?prime(?: number)?\s*$|"
    r"\b-?\d+\s+(?:mod|modulo)\s+-?\d+\s*$",
    re.IGNORECASE,
)

# Words that belong to a maths request even though they are letters. Anything
# else with two or more letters means the input is prose, not arithmetic.
_MATH_WORDS: tuple[str, ...] = (
    "sqrt",
    "cbrt",
    "sin",
    "cos",
    "tan",
    "cot",
    "sec",
    "csc",
    "asin",
    "acos",
    "atan",
    "sinh",
    "cosh",
    "tanh",
    "log",
    "ln",
    "exp",
    "abs",
    "floor",
    "ceil",
    "round",
    "factorial",
    "gamma",
    "pi",
    "percent",
    "percentage",
    "plus",
    "minus",
    "times",
    "divided",
    "squared",
    "cubed",
    "power",
    "derivative",
    "integral",
    "integrate",
    "differentiate",
)
_MATH_FILLER: frozenset[str] = frozenset(
    {
        "of",
        "the",
        "a",
        "an",
        "is",
        "are",
        "equals",
        "equal",
        "to",
        "by",
        "and",
        "please",
        "value",
        "result",
        "much",
        "many",
        "work",
        "out",
    }
)
_MATH_LEAD = re.compile(
    r"^(?:please\s+)?(?:(?:what|whats|how\s+much)\s+(?:is|are|does|do)\s+|"
    r"(?:can\s+you\s+)?(?:calculate|compute|evaluate|work\s+out|solve)\s+)?",
    re.IGNORECASE,
)


def _math_noise(text: str) -> bool:
    """True when a would-be calculation is really a word such as `5G` or `COVID-19`."""

    if re.search(r"\d\s*[A-Z]", text or ""):
        return True
    stripped = _MATH_LEAD.sub("", (text or "").strip().lower())
    for word in _MATH_WORDS:
        stripped = re.sub(rf"\b{re.escape(word)}\b", " ", stripped)
    return any(
        token not in _MATH_FILLER for token in re.findall(r"[a-z]{2,}", stripped)
    )


_EQUATION = re.compile(r"^[a-z0-9\s()+\-*/^.,]+=[a-z0-9\s()+\-*/^.,]+$", re.IGNORECASE)
_VAR_IF = re.compile(
    r"\b(?:what\s+is|find)\s+(?:the\s+)?(?:value\s+of\s+)?[a-zA-Z]\s+(?:if|when)\b",
    re.IGNORECASE,
)
_QUESTION_START = re.compile(
    r"^(?:what|who|when|where|why|which|how|is|are|does|do|did|can|could|"
    r"tell me|explain|define)\b",
    re.IGNORECASE,
)


def _looks_like_math(text: str) -> bool:
    lowered = text.lower().strip(" ?.!")
    if _BARE_NUMBER.match(lowered):
        return True
    if "=" in text and _EQUATION.match(text.strip()):
        return True
    # "what is x if 3x = 12": a named variable, an `if`/`when`, then an
    # equation. The word `if` makes `_math_noise` reject the heuristic below,
    # so this shape is recognised explicitly.
    if "=" in text and _VAR_IF.search(text):
        return True
    # A bare system with no verb, e.g. "2x + y = 4, x - y = 1": only
    # mathematical characters, a digit, an `=`, and every word either a
    # single-letter variable or a known maths word (the `_math_noise`
    # check). Prose such as "the answer = 42 things" still fails it.
    if (
        "=" in text
        and re.search(r"\d", text)
        and re.fullmatch(r"[A-Za-z0-9\s()+\-*/^.,;<>=!%]+", text.strip().rstrip("?"))
        and not _math_noise(text)
    ):
        return True
    if _TYPED_MATH.match(text) or _PRIME_OR_MOD.match(text):
        return True
    if _MATH_HINT.search(text):
        # Symbols alone are not enough: `COVID-19`, `10-year bond` and `5G` all
        # contain digits and operators but are names, not arithmetic.
        return not _math_noise(text)
    if re.match(r"^(?:calculate|compute|evaluate|solve|simplify|factor|expand)\b", lowered):
        return True
    return False


def _looks_like_question(lowered: str) -> bool:
    return bool(_QUESTION_START.match(lowered)) or lowered.endswith("?")


def _strip_lead_ins(text: str) -> str:
    subject = _QUESTION_LEAD.sub("", text.strip())
    subject = re.sub(
        r"^(?:what|who|when|where|why|which|how|is|are|does|do|did|can|could)\b\s*",
        "",
        subject,
        flags=re.IGNORECASE,
    )
    subject = re.sub(r"^(?:the|a|an|is|are)\s+", "", subject, flags=re.IGNORECASE)
    return subject.strip(" ?.!")


__all__ = [
    "Intent",
    "IntentMatch",
    "IntentClassifier",
    "detect_sentiment",
]
