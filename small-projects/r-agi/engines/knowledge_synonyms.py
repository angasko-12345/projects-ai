"""Curated alternate phrasings per topic.

A lexical retriever can only match vocabulary it has seen. These are the second
and third ways a person asks about a curated topic, written per topic and kept in
one reviewable table instead of being scattered through the 200 entry literals.

Rules for this table, so it stays knowledge and not test-fitting:

* A phrase must be a genuine alternate description of *that* topic; two topics
  must never claim the same concept (P3 §5.2: "do not accidentally map different
  concepts to the same result").
* Generic words ("behave", "unpredictable") are allowed only where the topic is
  the only plausible reading.
* Nothing here changes what the entry *says*; it only widens recognition, and a
  paraphrase still has to explain most of the question to be accepted.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - avoids a runtime import cycle
    from engines.knowledge import KnowledgeEntry

#: entry key -> alternate phrasings. Keys must exist in the curated library.
CURATED_SYNONYMS: dict[str, tuple[str, ...]] = {
    # -- science ----------------------------------------------------------
    "photosynthesis": (
        "sunlight",
        "plant food",
        "plants make food",
        "plants turn sunlight into food",
        "turning light into sugar",
        "leaves",
    ),
    "gravity": (
        "falling",
        "objects fall",
        "dropped object",
        "weight",
        "pull",
        "planets orbit",
        "planets in their orbits",
        "orbits",
    ),
    "dna": (
        "instructions",
        "blueprint",
        "building blocks",
        "body plan",
        "genetic code",
    ),
    "evolution": (
        "species change",
        "generations",
        "survival of the fittest",
    ),
    "relativity": (
        "time slows",
        "moving quickly",
        "clocks run slower",
        "spacetime",
    ),
    "quantum-mechanics": (
        "tiny particles",
        "particles behave",
        "unpredictable",
        "probability waves",
    ),
    "entropy": (
        "disorder increases",
        "disorder always increases",
        "heat death",
        "irreversible",
    ),
    "black-hole": (
        "star collapses",
        "massive star collapses",
        "collapsed star",
        "nothing escapes",
    ),
    "speed-of-light": (
        "light travel",
        "how fast light",
        "light moves",
    ),
    "periodic-table": (
        "chemical elements",
        "elements organised",
        "element chart",
    ),
    "climate-change": (
        "earth getting warmer",
        "warmer planet",
        "heating",
        "melting ice",
    ),
    "plate-tectonics": (
        "continents drift",
        "moving plates",
        "continental movement",
    ),
    "immune-system": (
        "fight infections",
        "the body fights infections",
        "body defences",
        "white blood cells",
    ),
    "vaccines": (
        "shots",
        "jabs",
        "immunisation",
        "protect from disease",
    ),
    "antibiotics": (
        "stop working",
        "drug resistance",
        "superbugs",
    ),
    "neuron": (
        "brain cells",
        "nerve signals",
        "send messages",
    ),
    "sleep": (
        "rest at night",
        "need rest",
        "sleeping",
    ),
    "moon-phases": (
        "moon change shape",
        "lunar cycle",
        "crescent moon",
    ),
    "tides": (
        "sea rise and fall",
        "the sea rises and falls",
        "twice a day",
        "high tide",
        "low tide",
    ),
    "solar-system": (
        "planets and the sun",
        "our neighbourhood in space",
        "planets together",
    ),
    "big-bang": (
        "universe begin",
        "start of the universe",
        "origin of everything",
    ),
    # -- computing --------------------------------------------------------
    "algorithm": (
        "step by step instructions",
        "procedure",
        "recipe for a computer",
    ),
    "binary": (
        "two digits",
        "zeros and ones",
        "base two",
    ),
    "recursion": (
        "function that calls itself",
        "self reference",
    ),
    "api": (
        "programs talk to each other",
        "interface between programs",
        "endpoint call",
    ),
    "http": (
        "browser fetch a web page",
        "web request",
        "protocol for the web",
    ),
    "dns": (
        "domain name",
        "name becomes an address",
        "phone book of the internet",
    ),
    "encryption": (
        "keep a message secret",
        "scramble a message",
        "secret code",
    ),
    "hashing": (
        "store your password safely",
        "websites store your password safely",
        "one way function",
        "fingerprint of data",
    ),
    "database": (
        "structured records",
        "store records",
        "tables of data",
    ),
    "git": (
        "track changes to code",
        "version history",
        "code changes",
    ),
    "linux": (
        "free operating system",
        "open operating system",
    ),
    "open-source": (
        "source code shared freely",
        "shared code",
        "community software",
    ),
    "python": (
        "comedy troupe",
        "monty python",
        "programming language",
    ),
    "turing-test": (
        "pass for human",
        "imitation game",
        "machine pretending to be a person",
    ),
    "machine-learning": (
        "machines improve with data",
        "learn from data",
        "trained model",
    ),
    "neural-network": (
        "computer brains",
        "computer brains modelled on biology",
        "modelled on biology",
        "layers of neurons",
    ),
    "agi": (
        "as capable as a person",
        "human level machine",
        "general machine intelligence",
    ),
    "moore-law": (
        "chips get smaller",
        "faster every year",
        "transistor count doubles",
    ),
    "internet": (
        "networks of networks",
        "worldwide network",
        "connected computers",
    ),
    # -- money ------------------------------------------------------------
    "compound-interest": (
        "compound growth",
        "accelerating savings",
        "interest on interest",
    ),
    "inflation": (
        "prices rise",
        "prices rise over time",
        "rising prices",
        "cost of living",
    ),
    "supply-and-demand": (
        "buyers and sellers",
        "prices settle",
        "market price",
    ),
    # -- geography and nature ---------------------------------------------
    "mount-everest": (
        "tallest peak",
        "highest point",
        "above sea level",
    ),
    "nile": (
        "african river",
        "floods every year",
        "river in egypt",
    ),
    "rainforest": (
        "tropical forest",
        "jungle",
        "biggest forest",
    ),
    "water-cycle": (
        "water moves",
        "sea and the sky",
        "rain and evaporation",
    ),
    "lightning": (
        "thunderstorm flash",
        "electric flash",
        "storm light",
    ),
    "earthquakes": (
        "ground shake",
        "shaking ground",
        "tremor",
    ),
}


def apply_synonyms(
    entries: tuple[KnowledgeEntry, ...],
) -> tuple[KnowledgeEntry, ...]:
    """Return ``entries`` with the curated alternate phrasings attached."""

    return tuple(
        replace(entry, synonyms=CURATED_SYNONYMS.get(entry.key, entry.synonyms))
        for entry in entries
    )


def unknown_keys(entries: tuple[KnowledgeEntry, ...]) -> list[str]:
    """Synonym keys that do not name a real topic (must be empty)."""

    known = {entry.key for entry in entries}
    return sorted(set(CURATED_SYNONYMS) - known)


__all__ = ["CURATED_SYNONYMS", "apply_synonyms", "unknown_keys"]
