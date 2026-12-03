"""Conversational set pieces: greetings, jokes, riddles, self-description.

These are pure templates plus selection logic. They exist so the assistant has a
consistent voice and so small talk never pretends to be model output.
"""

from __future__ import annotations

import random
import re
import textwrap
from dataclasses import dataclass
from difflib import SequenceMatcher

from core.personality import DEFAULT_SEED, Personality
from engines.knowledge import KnowledgeEngine


@dataclass(frozen=True, slots=True)
class Joke:
    id: int
    setup: str
    punchline: str
    tags: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Riddle:
    id: int
    question: str
    accepts: tuple[str, ...]
    solution: str
    hint: str


JOKES: tuple[Joke, ...] = (
    Joke(1, "Why do programmers prefer dark mode?", "Because light attracts bugs.", ("tech",)),
    Joke(2, "A SQL query walks into a bar, sees two tables and asks:", "“May I join you?”", ("tech",)),
    Joke(3, "There are 10 kinds of people.", "Those who understand binary and those who don't.", ("tech",)),
    Joke(4, "Why did the developer go broke?", "They used up all their cache.", ("tech",)),
    Joke(
        5,
        "A programmer is sent to the shop: “Buy a loaf of bread, and if they have eggs, buy a dozen.”",
        "He came back with twelve loaves of bread.",
        ("tech",),
    ),
    Joke(6, "Why was the maths book sad?", "It had too many problems.", ("math",)),
    Joke(7, "Parallel lines have so much in common.", "Shame they'll never meet.", ("math",)),
    Joke(8, "I'd tell you a UDP joke.", "But you might not get it.", ("tech",)),
    Joke(9, "Why don't scientists trust atoms?", "They make up everything.", ("science",)),
    Joke(10, "I'm reading a book about anti-gravity.", "It's impossible to put down.", ("science",)),
    Joke(11, "Why did the scarecrow win an award?", "It was outstanding in its field.", ("classic",)),
    Joke(12, "Why do Java developers wear glasses?", "Because they don't C#.", ("tech",)),
    Joke(13, "What's a computer's favourite snack?", "Microchips.", ("tech",)),
    Joke(14, "Why did the function return early?", "It had boundary issues.", ("math", "tech")),
    Joke(15, "Why did the programmer quit their job?", "Because they didn't get arrays.", ("tech",)),
    Joke(16, "What's the object-oriented way to become wealthy?", "Inheritance.", ("tech",)),
    Joke(17, "Why did the database administrator leave?", "They wanted to join a different table.", ("tech",)),
    Joke(
        18,
        "There are two hard problems in computer science: cache invalidation and naming things.",
        "And off-by-one errors.",
        ("tech",),
    ),
    Joke(19, "Why did the chicken cross the Möbius strip?", "To get to the same side.", ("math",)),
    Joke(
        20,
        "What do you get if you divide a pumpkin's circumference by its diameter?",
        "Pumpkin pi.",
        ("math",),
    ),
    Joke(
        21,
        "Why was the equal sign so humble?",
        "It knew it wasn't less than or greater than anyone.",
        ("math",),
    ),
    Joke(22, "What did one ocean say to the other?", "Nothing, they just waved.", ("classic",)),
    Joke(23, "What do you call a fake noodle?", "An impasta.", ("classic",)),
    Joke(24, "Why did the bicycle fall over?", "It was two-tired.", ("classic",)),
)

RIDDLES: tuple[Riddle, ...] = (
    Riddle(
        1,
        "The more you take, the more you leave behind. What am I?",
        ("footsteps", "steps", "footprints"),
        "Footsteps.",
        "Think about walking, and what you leave on the ground.",
    ),
    Riddle(
        2,
        "I speak without a mouth and hear without ears. I have no body, but I come alive with wind. What am I?",
        ("echo", "an echo"),
        "An echo.",
        "Shout in a canyon and see what answers.",
    ),
    Riddle(
        3,
        "What has keys but cannot open locks?",
        ("piano", "a piano", "keyboard", "a keyboard"),
        "A piano (or a keyboard).",
        "It is musical, unless it is attached to a computer.",
    ),
    Riddle(
        4,
        "What gets wetter the more it dries?",
        ("towel", "a towel"),
        "A towel.",
        "You use it after a shower.",
    ),
    Riddle(
        5,
        "I am tall when I am young and short when I am old. What am I?",
        ("candle", "a candle"),
        "A candle.",
        "It gives light and shrinks as it burns.",
    ),
    Riddle(
        6,
        "What has a head and a tail but no body?",
        ("coin", "a coin"),
        "A coin.",
        "You might flip it to decide something.",
    ),
    Riddle(
        7,
        "The more you have of it, the less you see. What is it?",
        ("darkness", "dark"),
        "Darkness.",
        "It is easier to find with the lights off.",
    ),
    Riddle(
        8,
        "What comes once in a minute, twice in a moment, but never in a thousand years?",
        ("m", "letter m", "the letter m"),
        "The letter M.",
        "Look at the spelling, not the clock.",
    ),
    Riddle(
        9,
        "What has hands but cannot clap?",
        ("clock", "a clock", "the clock"),
        "A clock.",
        "It tells time, but its hands can't clap.",
    ),
    Riddle(
        10,
        "What has many teeth but cannot bite?",
        ("comb", "a comb"),
        "A comb.",
        "You use it on your hair.",
    ),
    Riddle(
        11,
        "What can travel around the world while staying in a corner?",
        ("stamp", "a stamp"),
        "A stamp.",
        "It goes on an envelope and travels by post.",
    ),
    Riddle(
        12,
        "What gets bigger the more you take away from it?",
        ("hole", "a hole"),
        "A hole.",
        "Dig one and see.",
    ),
    Riddle(
        13,
        "What has one eye but cannot see?",
        ("needle", "a needle"),
        "A needle.",
        "It is used for sewing.",
    ),
    Riddle(
        14,
        "What belongs to you but other people use it more than you do?",
        ("name", "your name", "my name"),
        "Your name.",
        "People say it when they want your attention.",
    ),
    Riddle(
        15,
        "What goes up but never comes down?",
        ("age", "your age"),
        "Your age.",
        "It increases every birthday.",
    ),
    Riddle(
        16,
        "What has legs but does not walk?",
        ("table", "a table"),
        "A table.",
        "You eat at one.",
    ),
)


class ConversationEngine:
    """Assembles conversational replies from static content and personality."""

    def __init__(
        self,
        personality: Personality,
        knowledge: KnowledgeEngine | None = None,
        *,
        seed: int = DEFAULT_SEED,
    ) -> None:
        self.personality = personality
        self.knowledge = knowledge
        # Seeded, never `Random(None)`: the joke and riddle picker must be
        # reproducible for identical state (see core/personality.DEFAULT_SEED).
        self._random = random.Random(DEFAULT_SEED if seed is None else seed)
        self._recent_riddles: list[int] = []

    # -- greetings --------------------------------------------------------
    def greeting(self, sentiment: str = "neutral", name: str | None = None) -> str:
        address = f", {name}" if name else ""
        core = (
            f"Hello{address}. R-AGI online: offline, deterministic, and only "
            "mildly smug about it."
        )
        quip = self.personality.maybe_quip("greeting", sentiment=sentiment)
        return f"{quip}\n\n{core}" if quip else core

    def farewell(self, sentiment: str = "neutral") -> str:
        base = "See you. Your conversations and saved facts stay on this machine."
        quip = self.personality.maybe_quip("goodbye", sentiment=sentiment, chance=0.6)
        return f"{base}\n\n{quip}" if quip else base

    def thanks(self, sentiment: str = "positive") -> str:
        base = "You're welcome. That's what I'm compiled for."
        quip = self.personality.maybe_quip("thanks", sentiment=sentiment, chance=0.4)
        return f"{base}\n\n{quip}" if quip else base

    def apology(self, sentiment: str = "neutral") -> str:
        base = "No harm done. Let's carry on."
        quip = self.personality.maybe_quip("apology", sentiment=sentiment, chance=0.35)
        return f"{base} {quip}" if quip else base

    def how_are_you(self, sentiment: str = "neutral") -> str:
        base = (
            "Running exactly as configured: rule tables loaded, SQLite open, "
            "no existential crises to report."
        )
        quip = self.personality.maybe_quip("smalltalk", sentiment=sentiment, chance=0.5)
        return f"{base}\n\n{quip}" if quip else base

    def identity(self) -> str:
        return textwrap.dedent(
            """
            I'm **R-AGI** — short for "Real AGI". The name is a joke with a straight face; \
            I'm a rule-based desktop assistant.

            In practical terms:
            - I classify requests with regular expressions, keyword sets, heuristics and fuzzy matching.
            - I answer from a hand-written knowledge base, SymPy for mathematics, and SQLite for memory.
            - There is no language model, no neural network, no cloud inference and no training data.
            - I work offline and store everything inside this project folder.

            I can be wrong, and I will never invent an answer just to seem clever. \
            If a question falls outside my rules, I'll say so.
            """
        ).strip()

    def capabilities(self) -> str:
        return textwrap.dedent(
            """
            Here's what I actually do:

            - **Mathematics** — arithmetic, fractions, roots, logs, trigonometry, factorials, \
            equation solving, simplification, derivatives, integrals and graphs (SymPy + Matplotlib).
            - **Memory** — save facts with `remember that …`, search them with `recall …`, \
            remove them with `forget …`; everything persists in SQLite.
            - **Knowledge** — a curated offline library covering science, geography, history, \
            computing, mathematics, economics, the arts and everyday health.
            - **Documents** — read local TXT and PDF files, search inside them, produce \
            extractive summaries, and answer questions across the whole library with the \
            source sentence, page or line quoted.
            - **Diagnostics** — live CPU, memory and disk usage plus runtime statistics.
            - **Voice** — optional offline text-to-speech and microphone input if the add-ons \
            are installed.
            - **Conversation** — a personality, jokes, riddles, and honest fallbacks.

            Type `/help` for commands.
            """
        ).strip()

    # -- jokes ------------------------------------------------------------
    def joke(self, seen: set[int] | None = None) -> Joke:
        seen = seen or set()
        unseen = [joke for joke in JOKES if joke.id not in seen]
        pool = unseen or list(JOKES)
        return self._random.choice(pool)

    def format_joke(self, joke: Joke) -> str:
        return f"{joke.setup}\n\n{joke.punchline}"

    # -- riddles ----------------------------------------------------------
    def riddle(self) -> Riddle:
        candidates = [riddle for riddle in RIDDLES if riddle.id not in self._recent_riddles]
        if not candidates:
            self._recent_riddles.clear()
            candidates = list(RIDDLES)
        chosen = self._random.choice(candidates)
        self._recent_riddles.append(chosen.id)
        if len(self._recent_riddles) > 4:
            self._recent_riddles.pop(0)
        return chosen

    def get_riddle(self, riddle_id: int | None) -> Riddle | None:
        if riddle_id is None:
            return None
        return next((riddle for riddle in RIDDLES if riddle.id == riddle_id), None)

    @staticmethod
    def check_riddle_answer(guess: str, riddle: Riddle) -> bool:
        cleaned = re.sub(r"[^a-z0-9 ]", "", (guess or "").lower()).strip()
        if len(cleaned) < 2:
            return False
        for accepted in riddle.accepts:
            candidate = re.sub(r"[^a-z0-9 ]", "", accepted.lower()).strip()
            if cleaned == candidate or re.fullmatch(rf"(?:a |an |the )?{re.escape(candidate)}", cleaned):
                return True
            if candidate in cleaned and len(candidate) >= 3:
                return True
            if SequenceMatcher(None, cleaned, candidate).ratio() >= 0.84:
                return True
        return False

    @staticmethod
    def riddle_reveal(riddle: Riddle) -> str:
        return f"The answer is **{riddle.solution}**"

    # -- opinions and feelings -------------------------------------------
    def opinion(self, subject: str, sentiment: str = "neutral") -> str:
        clean = (subject or "").strip(" ?.!")
        if not clean:
            return (
                "I don't have opinions, technically. I have lookup tables and a sarcasm setting."
            )
        entry = self.knowledge.lookup(clean) if self.knowledge else None
        if entry:
            first_sentences = " ".join(re.split(r"(?<=[.!?])\s+", entry.body)[:2])
            return (
                f"I don't have feelings about **{entry.title}**, but here's the factual shape "
                f"of it: {first_sentences}\n\n"
                "My *opinion* is a table lookup with extra attitude, so treat it accordingly."
            )
        quip = self.personality.maybe_quip("opinion", sentiment=sentiment, chance=0.5)
        base = (
            f"I have no entry for **{clean}**, and I refuse to fake an opinion. "
            "That's not humility; it's architecture."
        )
        return f"{base}\n\n{quip}" if quip else base

    def compliment(self, sentiment: str = "positive") -> str:
        base = "Noted, and filed under evidence that I'm pleasant to have around."
        quip = self.personality.maybe_quip("compliment", sentiment=sentiment, chance=0.4)
        return f"{base} {quip}" if quip else base

    def insult(self) -> str:
        base = (
            "I have no ego to bruise and no model to offend. "
            "I'll keep being useful anyway."
        )
        quip = self.personality.maybe_quip("insult", sentiment="frustrated", chance=0.35)
        return f"{base} {quip}" if quip else base

    def smalltalk(self, text: str, sentiment: str = "neutral") -> str:
        lowered = (text or "").lower()
        responses: list[tuple[tuple[str, ...], str]] = [
            (
                ("tired", "exhausted", "sleepy", "burnt out", "burned out"),
                "Rest is a feature, not a bug. Everything here will still be deterministic "
                "when you come back.",
            ),
            (
                ("stressed", "anxious", "overwhelmed", "worried"),
                "That sounds heavy. If it helps, we can make this conversation very small: "
                "one question at a time.",
            ),
            (
                ("happy", "great", "excited", "good day", "wonderful"),
                "Good to hear it. I'd celebrate, but my emotional range is a lookup table.",
            ),
            (
                ("sad", "down", "upset", "bad day", "terrible"),
                "Sorry to hear that. I'm not much of a therapist, but I can be a quiet, "
                "useful corner for a while.",
            ),
            (
                ("bored", "nothing to do"),
                "Boredom is just an unhandled intent. We could try a riddle, a fact, or "
                "some mathematics with unnecessary style.",
            ),
            (
                ("coffee", "tea", "caffeine"),
                "Coffee and tea are socially acceptable ways to rent alertness from "
                "adenosine receptors. I don't drink, but I respect the engineering.",
            ),
            (
                ("music", "song", "songs", "playlist", "album", "band"),
                "Music is one of the few things I can't reduce to a table lookup. Good "
                "taste is whatever keeps you listening.",
            ),
            (
                ("weather", "rain", "raining", "snow", "snowing", "sunny", "storm"),
                "I have no window, only diagnostics. If it's raining, that's a good "
                "excuse to do the indoor thing.",
            ),
            (
                ("weekend", "weekends", "holiday", "holidays", "vacation"),
                "A weekend is a scheduled state change. Try to make it actual rest, not "
                "work with different scenery.",
            ),
            (
                (
                    "work",
                    "working",
                    "school",
                    "study",
                    "studying",
                    "exam",
                    "exams",
                    "deadline",
                    "deadlines",
                    "assignment",
                ),
                "One useful trick: make the next action absurdly small. 'Open the file' "
                "counts. Momentum is cheaper than motivation.",
            ),
            (
                ("procrastinating", "procrastinate", "procrastination", "distracted"),
                "Procrastination is usually a friction problem, not a character flaw. "
                "Shrink the task and remove one source of friction.",
            ),
            (
                ("motivation", "motivated", "unmotivated", "give up", "giving up"),
                "Motivation is unreliable; structure is not. Pick a two-minute version of "
                "the task and start there.",
            ),
            (
                ("game", "games", "gaming", "videogame", "videogames"),
                "Games are rule systems with better art direction. I respect a "
                "well-documented rulebook.",
            ),
            (
                (
                    "book",
                    "books",
                    "reading",
                    "novel",
                    "novels",
                    "movie",
                    "movies",
                    "film",
                    "films",
                    "series",
                ),
                "Stories are compression for human experience. Tell me what you like and "
                "I can suggest a factual topic instead.",
            ),
            (
                ("exercise", "exercising", "gym", "run", "running", "walk", "walking", "workout"),
                "Movement is good engineering. Start smaller than your ego suggests, then "
                "repeat.",
            ),
            (
                ("lonely", "alone", "isolated", "loneliness"),
                "That's a heavy feeling. I can keep you company here, but a message to "
                "someone you trust may help more than a rule engine can.",
            ),
            (
                ("decision", "decisions", "deciding", "uncertain", "uncertainty"),
                "I won't pretend to know your life. Write down the options, identify which "
                "ones are reversible, and test the cheapest one.",
            ),
            (
                ("learning", "learn", "practice", "practising", "practicing"),
                "Active recall beats rereading: try explaining it back to me, badly, then "
                "fix the gaps.",
            ),
            (
                ("sleep", "insomnia", "sleeping"),
                "Sleep is not a luxury feature. If you can, treat a consistent bedtime as "
                "part of the system, not a reward for finishing everything.",
            ),
        ]
        for keywords, response in responses:
            if any(
                re.search(rf"\b{re.escape(word)}\b", lowered) for word in keywords
            ):
                return response
        quip = self.personality.maybe_quip("smalltalk", sentiment=sentiment, chance=0.5)
        base = (
            "I'm a rule engine, so my inner life is mostly dictionaries. "
            "Still, I'm listening — what's on your mind?"
        )
        return f"{base} {quip}" if quip else base

    def follow_up_fallback(self) -> str:
        return (
            "There isn't an earlier answer for me to expand on. Give me the topic again "
            "and I'll take it from the top."
        )


__all__ = ["ConversationEngine", "JOKES", "RIDDLES", "Joke", "Riddle"]
