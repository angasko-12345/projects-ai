"""Personality: sarcastic, witty, friendly — within limits.

The assistant has a voice, not a licence to be rude. Sarcasm is dialled by a
1-5 setting, softened automatically when the user sounds frustrated, and every
line is a template rather than generated prose.
"""

from __future__ import annotations

import random
from collections import defaultdict, deque
from dataclasses import dataclass

from core.intent import detect_sentiment

MAX_SARCASM = 5
MIN_SARCASM = 1

#: Default seed for line selection. Deterministic by design: two runs with the
#: same seed produce the same phrasing (see `docs/architecture/DETERMINISM.md`).
DEFAULT_SEED = 0

LEVEL_NAMES: dict[int, str] = {
    1: "Warm",
    2: "Playful",
    3: "Balanced",
    4: "Witty",
    5: "Unfiltered",
}

LEVEL_DESCRIPTIONS: dict[int, str] = {
    1: "Supportive first, quips rarely.",
    2: "Friendly with the occasional raised eyebrow.",
    3: "The default: helpful, dry, occasionally smug.",
    4: "Sharper commentary, still useful.",
    5: "Maximum snark. Answers remain accurate.",
}


@dataclass(frozen=True, slots=True)
class Quip:
    category: str
    text: str
    min_level: int = 2


_QUIPS: tuple[Quip, ...] = (
    # Greetings
    Quip("greeting", "Back again? Bold of you, considering last time.", 2),
    Quip("greeting", "Oh good, you're awake.", 3),
    Quip("greeting", "Welcome back to the land of deterministic answers.", 3),
    Quip("greeting", "You're here. My afternoon just got marginally more interesting.", 4),
    Quip("greeting", "Ah, my favourite carbon-based operator.", 4),
    # Math
    Quip("math", "Numbers. Finally, a conversation I can win.", 2),
    Quip("math", "Let's do arithmetic your calculator could also do, but with commentary.", 3),
    Quip("math", "Math: the only place where being irrational is a personality.", 3),
    Quip("math", "I'll take this one seriously. Unlike most things.", 4),
    Quip("derivative", "Chain rule and I have a complicated history.", 3),
    Quip("integral", "Integration: adding things up until they look respectable.", 3),
    Quip("plot", "Art, but with axes.", 3),
    Quip("plot", "Let me draw you a picture. Literally.", 2),
    # Memory
    Quip("memory_save", "Filed away. Unlike you, my memory doesn't need coffee.", 3),
    Quip("memory_save", "Noted. I'll pretend not to remember the embarrassing parts.", 4),
    Quip("memory_recall", "Checking the filing cabinet. It's alphabetised; I'm insufferable.", 3),
    Quip("memory_forget", "Deleted. No hard feelings, mostly.", 3),
    Quip("memory_forget", "Gone. Consider it a clean slate with better bookkeeping.", 2),
    Quip("memory_empty", "My memory is a blank slate. Enjoy it before you ruin it with facts.", 3),
    # Knowledge
    Quip("knowledge", "Let me consult my extremely offline encyclopaedia.", 3),
    Quip("knowledge", "Short answer first; long answer if you look interested.", 2),
    Quip("knowledge", "This is the part where I sound smart because someone wrote it down.", 4),
    # Documents
    Quip("document", "Doing the reading so you don't have to.", 2),
    Quip("document", "I read the whole thing. You're welcome.", 3),
    # Diagnostics
    Quip("diagnostics", "Vitals check. All boring, in a good way.", 2),
    # Unknown
    Quip("unknown", "That one's not in my rulebook.", 2),
    Quip("unknown", "I'd improvise, but improvisation is exactly what I'm not allowed to do.", 3),
    Quip("unknown", "My pattern-matching has returned a confident shrug.", 4),
    # Fallback / recovery
    Quip("goodbye", "Leaving already? Fine. I'll be here, being deterministic.", 3),
    Quip("thanks", "I accept gratitude in exact rational amounts.", 3),
    Quip("insult", "I have no ego to bruise, but I appreciate the effort.", 3),
    Quip("compliment", "Flattery will get you everywhere. It will not, however, change my answers.", 3),
    Quip("opinion", "My opinion is a table lookup, so take it with a grain of salt.", 3),
    Quip("smalltalk", "I'm a rule engine, so my day is going exactly as configured.", 3),
    Quip("apology", "Apology accepted. I have already forgotten it, for efficiency.", 3),
    Quip("capabilities", "I'm a pocket-sized expert system with a personality problem.", 3),
    Quip("riddle", "A riddle. Because what you needed was more ambiguity.", 3),
    Quip("joke", "I have a joke database. It's the most confident I ever get.", 3),
    # Gentle lines used when the user sounds frustrated
    Quip("comfort", "That sounds frustrating. Let's just get the answer sorted.", 1),
    Quip("comfort", "No commentary this time — let's fix it.", 1),
    Quip("comfort", "I'll skip the jokes and get to the useful part.", 1),
)


class Personality:
    """Chooses tone-appropriate phrasing from static templates.

    The line selection is pseudorandom but *seeded*: with the same seed, the
    same level and the same sequence of calls, the same lines come out. Passing a
    different seed changes the order, never the content. Unseeded selection
    (``Random(None)``) would make two identical sessions produce different text,
    which R-AGI's determinism rule forbids.
    """

    def __init__(self, level: int = 3, *, seed: int = DEFAULT_SEED) -> None:
        self._level = self.clamp(level)
        self._random = random.Random(DEFAULT_SEED if seed is None else seed)
        self._recent: dict[str, deque[int]] = defaultdict(lambda: deque(maxlen=4))

    # -- configuration ----------------------------------------------------
    @staticmethod
    def clamp(level: int) -> int:
        try:
            value = int(level)
        except (TypeError, ValueError):
            return 3
        return max(MIN_SARCASM, min(MAX_SARCASM, value))

    @property
    def level(self) -> int:
        return self._level

    @level.setter
    def level(self, value: int) -> None:
        self._level = self.clamp(value)

    @property
    def level_name(self) -> str:
        return LEVEL_NAMES[self._level]

    def describe_level(self) -> str:
        return LEVEL_DESCRIPTIONS[self._level]

    # -- selection --------------------------------------------------------
    def _pool(self, category: str, effective_level: int) -> list[tuple[int, Quip]]:
        return [
            (index, quip)
            for index, quip in enumerate(_QUIPS)
            if quip.category == category and quip.min_level <= effective_level
        ]

    def quip(self, category: str, *, sentiment: str = "neutral") -> str:
        """Return a line for ``category`` respecting level and recent use."""

        effective = self._level
        if sentiment == "frustrated":
            effective = max(1, effective - 2)
            if category not in {"comfort", "math", "diagnostics"}:
                category = "comfort"
        pool = self._pool(category, effective)
        if not pool:
            return ""
        recent = self._recent[category]
        available = [(index, quip) for index, quip in pool if index not in recent]
        if not available:
            available = pool
        index, chosen = self._random.choice(available)
        recent.append(index)
        return chosen.text

    def maybe_quip(
        self,
        category: str,
        *,
        sentiment: str = "neutral",
        chance: float | None = None,
    ) -> str:
        """Return a quip with a level-scaled probability, else an empty string."""

        if chance is None:
            chance = min(0.55, 0.10 + 0.09 * self._level)
        if self._random.random() > chance:
            return ""
        return self.quip(category, sentiment=sentiment)

    # -- composed lines ---------------------------------------------------
    def unknown_line(self, text: str, *, sentiment: str = "neutral") -> str:
        opener = self.quip("unknown", sentiment=sentiment)
        parts = [f"I don't have a rule for **{_shorten(text)}**."]
        if opener:
            parts.append(opener)
        parts.append(
            "I can handle maths, curated knowledge, file reading, memory and system "
            "checks. Try `/help` for the full list — or rephrase and I'll take another shot."
        )
        return "\n\n".join(parts)

    def number_of_jokes(self) -> int:
        return sum(1 for quip in _QUIPS if quip.category == "joke")


class _SentimentMixin:
    """Kept for documentation symmetry; sentiment lives in core.intent."""

    @staticmethod
    def sentiment(text: str) -> str:
        return detect_sentiment(text)


def _shorten(text: str, limit: int = 80) -> str:
    cleaned = " ".join((text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


__all__ = [
    "Personality",
    "LEVEL_NAMES",
    "LEVEL_DESCRIPTIONS",
    "MIN_SARCASM",
    "MAX_SARCASM",
]
