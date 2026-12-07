"""Curated, offline knowledge base.

Every entry is written by hand and stored in plain Python. Lookup uses exact
keys, keyword containment, token overlap and a fuzzy ratio — no embeddings and
no network access. The base is intentionally small and honest about it.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from engines.knowledge_graph import Edge, KnowledgeGraph
from engines.knowledge_index import KnowledgeIndex
from engines.knowledge_more import build_entries
from engines.knowledge_synonyms import apply_synonyms

_STOPWORDS = {
    "what",
    "whats",
    "who",
    "when",
    "where",
    "why",
    "which",
    "how",
    "is",
    "are",
    "was",
    "were",
    "the",
    "a",
    "an",
    "of",
    "in",
    "on",
    "at",
    "to",
    "for",
    "and",
    "or",
    "does",
    "do",
    "did",
    "can",
    "could",
    "tell",
    "me",
    "about",
    "explain",
    "define",
    "definition",
    "meaning",
    "mean",
    "work",
    "works",
    "thing",
    "please",
}


#: Where hand-written entries live and when they were last authored. Used as the
#: default provenance for every curated entry.
CURATED_SOURCE = "engines/knowledge.py (curated pack)"
CURATED_ON = "2026-11-05"

#: Measured match floor. A query whose best BM25 score stays below this is not a
#: knowledge question; the guard is what keeps unknown questions refused.
DEFAULT_MIN_SCORE = 2.0

#: How much of a question's content tokens an entry must explain before it counts
#: as an answer. The guard used to be applied to the top-ranked entry only, which
#: refused questions whose top scorer was a broader host that merely repeated one
#: word while a close candidate explained every word ("the sea rise and fall twice
#: a day" ranked Pacific Ocean first, Tides second at full coverage).
COVERAGE_FLOOR = 0.6

#: How strong a rescue candidate has to be, as a fraction of the top score, before
#: its coverage is allowed to speak. A weak entry that happens to contain every
#: word is not evidence.
EXPLAINED_SCORE_SHARE = 0.5

#: How many of the strongest candidates are checked for coverage.
COVERAGE_CANDIDATES = 3

#: How close the top two candidates must score before a curated specificity edge
#: is allowed to reorder them. Expressed as a fraction of the winner's score so it
#: scales with query length instead of being an absolute magic number.
SPECIFICITY_MARGIN = 0.10

#: Compiled default for the tie-break. ``core.services`` overrides it from the
#: ``specificity_tiebreak`` feature flag, which is the rollback switch.
SPECIFICITY_TIEBREAK = True

#: Compiled default for the coverage rescue. It is a separate switch from the
#: tie-break on purpose: the tie-break is a *preference* between two plausible
#: topics, while the rescue is *recall* — refusing a question whose answer covers
#: every word of it. Rolling one back must not roll the other back silently.
COVERAGE_RESCUE = True


@dataclass(frozen=True, slots=True)
class KnowledgeEntry:
    """One curated topic.

    The first five fields are the original shape every Python pack already uses.
    The rest carry provenance and recognition aids, all optional so existing packs
    and user packs stay valid without edits.
    """

    key: str
    title: str
    body: str
    keywords: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    #: Other names this topic is asked about ("sol", "red planet").
    aliases: tuple[str, ...] = ()
    #: Paraphrases that are not names of their own; kept apart from aliases so the
    #: Knowledge Center can show which is which.
    synonyms: tuple[str, ...] = ()
    #: Where the text came from. Curated packs name their file; imports name
    #: their source document and the run that produced them.
    source: str = CURATED_SOURCE
    #: Date of the last authored edit, ISO 8601, or the acquisition date.
    updated: str = CURATED_ON
    #: "curated" (written by hand), "imported" (approved acquisition) or
    #: "unverified" (user pack, not reviewed). Never presented as verified fact.
    verification: str = "curated"

    def all_terms(self) -> tuple[str, ...]:
        # Entries often repeat their title as a keyword. De-duplicating keeps each
        # term's scoring weight honest instead of counting a match twice.
        return tuple(
            dict.fromkeys(
                (
                    self.key,
                    self.title.lower(),
                    *self.keywords,
                    *self.aliases,
                    *self.synonyms,
                )
            )
        )

    def provenance(self) -> str:
        """One line naming where this entry came from, for display and traces."""

        return f"{self.verification} · {self.source} · updated {self.updated}"


@dataclass(frozen=True, slots=True)
class LookupResult:
    """Confidence-aware outcome of resolving one knowledge query."""

    entry: KnowledgeEntry | None
    confidence: float
    alternatives: tuple[KnowledgeEntry, ...] = ()
    query: str = ""
    #: Why a near-tie was resolved by a curated edge, empty when it was not. The
    #: answer path shows this as provenance, so a preference is never silent.
    specificity: str = ""

    @property
    def ambiguous(self) -> bool:
        return self.entry is not None and bool(self.alternatives)


def _entry(
    key: str,
    title: str,
    body: str,
    *keywords: str,
    tags: tuple[str, ...] = (),
    aliases: tuple[str, ...] = (),
    synonyms: tuple[str, ...] = (),
    source: str = CURATED_SOURCE,
    updated: str = CURATED_ON,
    verification: str = "curated",
) -> KnowledgeEntry:
    return KnowledgeEntry(
        key=key,
        title=title,
        body=body,
        keywords=keywords,
        tags=tags,
        aliases=aliases,
        synonyms=synonyms,
        source=source,
        updated=updated,
        verification=verification,
    )


_ENTRIES: tuple[KnowledgeEntry, ...] = (
    # -- Science ----------------------------------------------------------
    _entry(
        "gravity",
        "Gravity",
        "Gravity is the attraction between masses. Newton described it with "
        "F = G·m₁·m₂/r²; Einstein's general relativity explains it as mass and energy "
        "curving spacetime. It keeps planets in orbit and makes dropped things fall at "
        "the same rate in a vacuum.",
        "gravitation",
        "newton",
        "general relativity",
        tags=("science", "physics"),
    ),
    _entry(
        "photosynthesis",
        "Photosynthesis",
        "Photosynthesis converts light energy, carbon dioxide and water into glucose "
        "and oxygen inside chloroplasts. Chlorophyll absorbs light in the blue and red "
        "parts of the spectrum and reflects green, which is why leaves look green.",
        "chlorophyll",
        "plants",
        "light reaction",
        "calvin cycle",
        tags=("science", "biology"),
    ),
    _entry(
        "dna",
        "DNA",
        "DNA (deoxyribonucleic acid) stores genetic instructions as a double helix of "
        "nucleotide pairs: adenine with thymine, cytosine with guanine. The Human "
        "Genome Project published a reference sequence in 2003; humans carry roughly "
        "20,000 protein-coding genes.",
        "deoxyribonucleic acid",
        "genome",
        "genes",
        "genetics",
        tags=("science", "biology"),
    ),
    _entry(
        "evolution",
        "Evolution by natural selection",
        "Evolution is change in the heritable characteristics of populations over "
        "generations. Natural selection is one mechanism: variants that improve "
        "survival and reproduction become more common. Darwin and Wallace described "
        "the mechanism in 1858.",
        "natural selection",
        "darwin",
        "adaptation",
        tags=("science", "biology"),
    ),
    _entry(
        "relativity",
        "Relativity",
        "Special relativity (1905) says the speed of light is constant for all inertial "
        "observers, and time dilates at high relative speeds. General relativity (1915) "
        "adds gravity as spacetime curvature and predicts black holes and gravitational "
        "waves.",
        "einstein",
        "special relativity",
        "general relativity",
        "time dilation",
        tags=("science", "physics"),
    ),
    _entry(
        "quantum-mechanics",
        "Quantum mechanics",
        "Quantum mechanics describes matter at small scales using wave functions and "
        "quantised energy. Measurements yield probabilities rather than definite values, "
        "and the uncertainty principle limits simultaneous knowledge of position and "
        "momentum.",
        "quantum",
        "wave function",
        "uncertainty principle",
        tags=("science", "physics"),
    ),
    _entry(
        "entropy",
        "Entropy",
        "Entropy is a measure of the number of microscopic arrangements consistent with a "
        "macroscopic state. The second law of thermodynamics says entropy in an isolated "
        "system does not decrease, which is why perpetual motion machines don't work.",
        "second law",
        "thermodynamics",
        "disorder",
        tags=("science", "physics"),
    ),
    _entry(
        "black-hole",
        "Black holes",
        "A black hole is a region where gravity is so strong that nothing can escape its "
        "event horizon. Stellar-mass black holes form when massive stars collapse; "
        "supermassive black holes sit at the centres of most large galaxies.",
        "event horizon",
        "singularity",
        "hawking",
        tags=("science", "astronomy"),
    ),
    _entry(
        "speed-of-light",
        "The speed of light",
        "Light travels at 299,792,458 metres per second in a vacuum, exactly, by "
        "definition in the SI system. It is the universal speed limit for information and "
        "causality. Light slows when passing through a medium such as glass or water.",
        "light speed",
        "c",
        "299792458",
        tags=("science", "physics"),
    ),
    _entry(
        "periodic-table",
        "The periodic table",
        "The periodic table arranges elements by atomic number so that repeating "
        "chemical properties line up in columns (groups). Mendeleev published his version "
        "in 1869, leaving gaps for elements discovered later. There are 118 confirmed "
        "elements.",
        "elements",
        "mendeleev",
        "atomic number",
        tags=("science", "chemistry"),
    ),
    _entry(
        "greenhouse-effect",
        "The greenhouse effect",
        "Certain gases absorb outgoing infrared radiation and warm a planet's surface. "
        "Water vapour and carbon dioxide make Earth habitable; extra CO₂ from burning "
        "fossil fuels increases the effect and raises average temperatures.",
        "greenhouse gases",
        "infrared",
        "warming",
        tags=("science", "climate"),
    ),
    _entry(
        "climate-change",
        "Climate change",
        "Global average temperature has risen by roughly 1.1–1.3 °C above pre-industrial "
        "levels, driven mainly by fossil-fuel CO₂ emissions. Consequences include sea-level "
        "rise, more frequent heat extremes and shifting habitats.",
        "global warming",
        "co2",
        "emissions",
        tags=("science", "climate"),
    ),
    _entry(
        "plate-tectonics",
        "Plate tectonics",
        "Earth's lithosphere is broken into plates that move a few centimetres per year "
        "on the semi-fluid asthenosphere. Their collisions build mountains, their "
        "divergence opens rifts, and their slips cause earthquakes.",
        "continental drift",
        "lithosphere",
        "seismic belts",
        tags=("science", "geology"),
    ),
    _entry(
        "immune-system",
        "The immune system",
        "The immune system distinguishes self from non-self using innate defences and "
        "adaptive lymphocytes. B cells produce antibodies; T cells coordinate and kill "
        "infected cells. Memory cells make later responses to the same pathogen faster.",
        "antibodies",
        "lymphocytes",
        "immunity",
        tags=("science", "biology"),
    ),
    _entry(
        "vaccines",
        "Vaccines",
        "Vaccines train the immune system with a harmless form or component of a "
        "pathogen, producing memory cells without disease. They prevent an estimated "
        "3.5–5 million deaths a year, according to the WHO.",
        "vaccination",
        "immunisation",
        "immunization",
        tags=("science", "health"),
    ),
    _entry(
        "antibiotics",
        "Antibiotics",
        "Antibiotics treat bacterial infections by disrupting cell walls, protein "
        "synthesis or DNA replication. They do nothing against viruses. Overuse drives "
        "antibiotic resistance, which is one of the largest public-health threats.",
        "bacteria",
        "resistance",
        "penicillin",
        tags=("science", "health"),
    ),
    _entry(
        "neuron",
        "Neurons",
        "Neurons transmit electrical signals along axons and communicate across synapses "
        "using neurotransmitters. The human brain contains roughly 86 billion neurons, "
        "each forming thousands of connections.",
        "nerve cell",
        "synapse",
        "neurotransmitter",
        tags=("science", "biology"),
    ),
    _entry(
        "sleep",
        "Sleep",
        "Sleep cycles through REM and non-REM stages several times a night. It supports "
        "memory consolidation, immune function and metabolic regulation. Most adults "
        "need seven to nine hours.",
        "rem sleep",
        "circadian",
        "insomnia",
        tags=("science", "health"),
    ),
    _entry(
        "moon-phases",
        "Moon phases",
        "The Moon shows phases because we see different portions of its sunlit half as "
        "it orbits Earth. A full cycle takes about 29.5 days. Earth's shadow causes lunar "
        "eclipses, which are not phases.",
        "lunar phases",
        "new moon",
        "full moon",
        tags=("science", "astronomy"),
    ),
    _entry(
        "tides",
        "Tides",
        "Tides result mainly from the Moon's gravitational pull, with a smaller solar "
        "contribution. Most coasts see two high and two low tides roughly every lunar day. "
        "Spring tides occur at new and full moons.",
        "tidal",
        "spring tide",
        "neap tide",
        tags=("science", "astronomy"),
    ),
    _entry(
        "solar-system",
        "The solar system",
        "Eight planets orbit the Sun: Mercury, Venus, Earth, Mars, Jupiter, Saturn, "
        "Uranus and Neptune, along with dwarf planets, moons, asteroids and comets. It "
        "formed about 4.6 billion years ago.",
        "planets",
        "sun",
        "milky way",
        tags=("science", "astronomy"),
    ),
    _entry(
        "big-bang",
        "The Big Bang",
        "The observable universe expanded from a hot, dense state about 13.8 billion years "
        "ago. The evidence includes cosmic microwave background radiation and the observed "
        "redshift of distant galaxies. It describes expansion, not an explosion in space.",
        "cosmology",
        "expansion",
        "cmb",
        tags=("science", "astronomy"),
    ),
    # -- Computing --------------------------------------------------------
    _entry(
        "algorithm",
        "Algorithms",
        "An algorithm is a finite sequence of unambiguous steps that solves a problem. "
        "Efficiency is described with Big-O notation, which bounds how running time grows "
        "with input size.",
        "big o",
        "complexity",
        "sorting",
        tags=("computing",),
    ),
    _entry(
        "binary",
        "Binary",
        "Binary is base-2 notation using only 0 and 1. Each digit is a power of two, so "
        "binary 1010 equals decimal 10. Computers use binary because digital circuits "
        "distinguish two voltage states reliably.",
        "base 2",
        "bits",
        "bytes",
        tags=("computing",),
    ),
    _entry(
        "recursion",
        "Recursion",
        "A recursive function solves a problem by calling itself on a smaller input, with "
        "a base case that stops the chain. Factorials and tree traversal are classic "
        "examples. Every recursion needs a base case, or it runs until the stack overflows.",
        "recursive",
        "base case",
        "call stack",
        tags=("computing",),
    ),
    _entry(
        "api",
        "APIs",
        "An API (application programming interface) is a defined contract for one program "
        "to use another. It names the operations, inputs and outputs while hiding the "
        "implementation. REST and GraphQL are common styles for web APIs.",
        "application programming interface",
        "rest",
        "endpoint",
        tags=("computing",),
    ),
    _entry(
        "http",
        "HTTP",
        "HTTP is a request-response protocol: a client sends a method and path, and a "
        "server returns a status code and body. HTTPS adds TLS encryption and certificate "
        "authentication. HTTP/2 and HTTP/3 reduce latency.",
        "https",
        "status code",
        "tls",
        "protocol",
        tags=("computing", "networking"),
    ),
    _entry(
        "dns",
        "DNS",
        "DNS translates human-readable domain names into IP addresses through a "
        "hierarchical system of resolvers, root servers and authoritative servers. "
        "Caching keeps lookups fast; TTLs control how long records are reused.",
        "domain name system",
        "resolver",
        "records",
        tags=("computing", "networking"),
    ),
    _entry(
        "encryption",
        "Encryption",
        "Encryption transforms plaintext into ciphertext using a key. Symmetric algorithms "
        "such as AES use one key; asymmetric schemes such as RSA and elliptic-curve "
        "cryptography use a public/private pair. HTTPS uses both in a handshake.",
        "aes",
        "rsa",
        "cryptography",
        "tls",
        tags=("computing", "security"),
    ),
    _entry(
        "hashing",
        "Hashing",
        "A cryptographic hash maps input of any size to a fixed-size digest. It is "
        "one-way and avalanche-sensitive: small input changes alter the output. SHA-256 "
        "is common for integrity; SHA-512/256 or Argon2 for passwords.",
        "hash",
        "sha256",
        "digest",
        tags=("computing", "security"),
    ),
    _entry(
        "database",
        "Databases",
        "A database stores structured data with concurrency and durability guarantees. "
        "Relational systems use tables, rows and SQL; ACID transactions keep changes "
        "consistent. Indexes trade write cost for faster reads.",
        "relational",
        "sql",
        "acid",
        "index",
        tags=("computing", "data"),
    ),
    _entry(
        "sqlite",
        "SQLite",
        "SQLite is an embedded relational database stored in a single file, with no server "
        "process. It supports most SQL, transactions and WAL mode for concurrent readers. "
        "R-AGI stores conversations, memories and documents in SQLite.",
        "embedded database",
        "wal",
        "sql",
        tags=("computing", "data"),
    ),
    _entry(
        "git",
        "Git",
        "Git is a distributed version control system that records snapshots as commits in "
        "a content-addressed graph. Branches are movable pointers; merging combines "
        "histories. Linus Torvalds created it in 2005.",
        "version control",
        "commit",
        "branch",
        "github",
        tags=("computing",),
    ),
    _entry(
        "linux",
        "Linux",
        "Linux is an open-source operating system kernel first released by Linus Torvalds "
        "in 1991. Distributions pair it with tooling and package managers. It dominates "
        "servers, embedded devices and Android.",
        "kernel",
        "unix",
        "distro",
        tags=("computing",),
    ),
    _entry(
        "open-source",
        "Open source",
        "Open-source software publishes source code under a licence that permits use, "
        "study, modification and redistribution. Licences range from permissive (MIT, "
        "Apache-2.0) to copyleft (GPL).",
        "oss",
        "license",
        "free software",
        tags=("computing",),
    ),
    _entry(
        "python",
        "Python",
        "Python is a high-level, dynamically typed programming language created by Guido "
        "van Rossum and first released in 1991. Its readable syntax and large standard "
        "library make it popular for scripting, data work and automation.",
        "programming language",
        "guido",
        "pip",
        tags=("computing",),
    ),
    _entry(
        "rule-based-system",
        "Rule-based systems",
        "A rule-based system applies explicit if-then rules to facts to reach conclusions. "
        "It is inspectable and deterministic, unlike statistical models. R-AGI is built "
        "entirely this way: patterns, tables and algorithms.",
        "expert system",
        "production rules",
        "inference",
        tags=("computing", "ai"),
    ),
    _entry(
        "finite-state-machine",
        "Finite state machines",
        "A finite state machine has a fixed set of states, transitions triggered by input, "
        "and an initial state. It models protocols, parsers and simple control logic. "
        "Deterministic variants produce exactly one transition per state and input.",
        "fsm",
        "state machine",
        "automaton",
        tags=("computing",),
    ),
    _entry(
        "regular-expression",
        "Regular expressions",
        "Regular expressions describe patterns in text using literals, character classes, "
        "quantifiers and anchors. Most engines add backreferences, which exceed formal "
        "regular languages. They are ideal for rule-based intent matching, as used here.",
        "regex",
        "pattern matching",
        "regexp",
        tags=("computing",),
    ),
    _entry(
        "turing-test",
        "The Turing test",
        "Alan Turing proposed in 1950 that a machine could be judged intelligent if a "
        "human interrogator could not reliably distinguish its text replies from a "
        "person's. It tests conversational mimicry, not understanding.",
        "alan turing",
        "imitation game",
        "intelligence test",
        tags=("computing", "ai"),
    ),
    _entry(
        "artificial-intelligence",
        "Artificial intelligence",
        "AI is the field of building systems that perform tasks associated with human "
        "intelligence. Approaches include symbolic rules, search, statistical learning and "
        "neural networks. R-AGI deliberately uses only the symbolic, rule-based branch.",
        "ai",
        "symbolic ai",
        "expert systems",
        tags=("computing", "ai"),
    ),
    _entry(
        "machine-learning",
        "Machine learning",
        "Machine learning fits statistical models to data to make predictions, rather than "
        "encoding rules by hand. Supervised, unsupervised and reinforcement learning are "
        "the main paradigms. R-AGI contains no trained models.",
        "ml",
        "training",
        "model",
        tags=("computing", "ai"),
    ),
    _entry(
        "neural-network",
        "Neural networks",
        "An artificial neural network stacks layers of weighted sums and nonlinear "
        "activations, trained by gradient descent. Deep networks power modern language and "
        "vision systems. R-AGI uses none; its answers are rules and tables.",
        "deep learning",
        "perceptron",
        "backpropagation",
        tags=("computing", "ai"),
    ),
    _entry(
        "agi",
        "AGI",
        "Artificial general intelligence would be a system that matches or exceeds human "
        "ability across a broad range of tasks and transfers knowledge between them. No "
        "such system exists. The name is aspirational; the app is a rule engine.",
        "artificial general intelligence",
        "strong ai",
        "general intelligence",
        tags=("computing", "ai"),
    ),
    _entry(
        "moore-law",
        "Moore's law",
        "In 1965 Gordon Moore observed that transistor counts on chips roughly doubled at "
        "a regular interval. The cadence slowed in the 2010s as physics and cost limits "
        "bit. It was an observation and industry target, not a physical law.",
        "transistors",
        "gordon moore",
        "semiconductors",
        tags=("computing",),
    ),
    _entry(
        "internet",
        "The internet",
        "The internet is a global network of networks using the TCP/IP protocol suite. "
        "ARPANET's first message was sent in 1969; the modern web arrived in 1991. No "
        "single organisation owns it.",
        "tcp/ip",
        "arpanet",
        "network",
        tags=("computing", "networking"),
    ),
    _entry(
        "world-wide-web",
        "The World Wide Web",
        "Tim Berners-Lee proposed the web at CERN in 1989: URLs identify documents, HTTP "
        "transfers them and HTML structures them. It runs on top of the internet rather "
        "than being the same thing.",
        "www",
        "tim berners-lee",
        "html",
        "http",
        tags=("computing",),
    ),
    _entry(
        "von-neumann-architecture",
        "Von Neumann architecture",
        "In this design, a processor fetches instructions and data from the same memory, "
        "executes them and writes results back. The shared bus creates the von Neumann "
        "bottleneck. Nearly all general-purpose computers follow it.",
        "computer architecture",
        "stored program",
        "cpu",
        tags=("computing",),
    ),
    # -- History & society ------------------------------------------------
    _entry(
        "magna-carta",
        "Magna Carta",
        "King John sealed Magna Carta at Runnymede in 1215 under pressure from rebellious "
        "barons. It established that the monarch was subject to law, though most clauses "
        "concerned feudal privileges. It influenced later constitutional documents.",
        "1215",
        "runnymede",
        "king john",
        tags=("history",),
    ),
    _entry(
        "french-revolution",
        "The French Revolution",
        "From 1789 to 1799 France overthrew its monarchy, abolished feudal privilege and "
        "executed Louis XVI. It produced the Declaration of the Rights of Man and the "
        "metric system, and descended into the Terror before Napoleon's rise.",
        "1789",
        "bastille",
        "napoleon",
        tags=("history",),
    ),
    _entry(
        "industrial-revolution",
        "The Industrial Revolution",
        "Starting in Britain around 1760, mechanised textiles, steam power and railways "
        "shifted production from workshops to factories. It raised living standards over "
        "the long run while creating severe early urban conditions.",
        "steam engine",
        "factories",
        "1760",
        tags=("history",),
    ),
    _entry(
        "cold-war",
        "The Cold War",
        "From roughly 1947 to 1991 the United States and the Soviet Union competed "
        "ideologically and militarily without direct large-scale war. It included the arms "
        "race, the space race, proxy conflicts and the Cuban Missile Crisis; it ended with "
        "the USSR's dissolution.",
        "soviet union",
        "nuclear",
        "berlin",
        tags=("history",),
    ),
    _entry(
        "printing-press",
        "The printing press",
        "Johannes Gutenberg's movable-type press, developed around 1440, made books far "
        "cheaper to produce. It accelerated literacy, the Reformation and the spread of "
        "scientific ideas.",
        "gutenberg",
        "movable type",
        "1440",
        tags=("history", "technology"),
    ),
    _entry(
        "renaissance",
        "The Renaissance",
        "A period of European cultural and intellectual revival from roughly the 14th to "
        "the 17th century, rooted in classical texts and humanism. It produced artists such "
        "as Leonardo da Vinci and Michelangelo and advances in anatomy and perspective.",
        "humanism",
        "leonardo",
        "medici",
        tags=("history",),
    ),
    _entry(
        "silk-road",
        "The Silk Road",
        "The Silk Road was a network of trade routes linking China, Central Asia, India and "
        "the Mediterranean, active from antiquity into the medieval period. Goods, "
        "technologies and religions moved along it; silk travelled west, horses and glass "
        "east.",
        "trade routes",
        "silk",
        "central asia",
        tags=("history",),
    ),
    # -- Mathematics & statistics ----------------------------------------
    _entry(
        "pi",
        "Pi (π)",
        "Pi is the ratio of a circle's circumference to its diameter, approximately "
        "3.14159265358979. It is irrational and transcendental, so its decimal expansion "
        "never ends or repeats. Archimedes bounded it using polygons.",
        "π",
        "3.14159",
        "circle",
        tags=("math",),
    ),
    _entry(
        "prime-numbers",
        "Prime numbers",
        "A prime is a whole number greater than 1 with exactly two divisors: 1 and itself. "
        "Euclid proved there are infinitely many. Modern cryptography relies on the "
        "difficulty of factoring large semiprimes.",
        "primes",
        "factorisation",
        "euclid",
        tags=("math",),
    ),
    _entry(
        "fibonacci",
        "The Fibonacci sequence",
        "Each Fibonacci number is the sum of the previous two: 0, 1, 1, 2, 3, 5, 8, … . The "
        "ratio of consecutive terms approaches the golden ratio. It appears in plant "
        "phyllotaxis and in naive rabbit-population models.",
        "fibonacci numbers",
        "golden ratio",
        "rabbits",
        tags=("math",),
    ),
    _entry(
        "golden-ratio",
        "The golden ratio",
        "The golden ratio φ = (1 + √5)/2 ≈ 1.618 is the positive solution of x² = x + 1. "
        "Claimed aesthetic significance is often overstated, but the ratio does appear in "
        "pentagons and continued fractions.",
        "phi",
        "1.618",
        "divine proportion",
        tags=("math",),
    ),
    _entry(
        "probability",
        "Probability",
        "Probability assigns numbers between 0 and 1 to events, with the total for all "
        "outcomes equal to 1. Independent events multiply; mutually exclusive events add. "
        "Frequentist and Bayesian interpretations define it differently.",
        "chance",
        "odds",
        "randomness",
        tags=("math", "statistics"),
    ),
    _entry(
        "bayes-theorem",
        "Bayes' theorem",
        "P(A|B) = P(B|A)·P(A)/P(B) updates a prior belief in light of evidence. It "
        "underpins spam filters, medical-test interpretation and Bayesian statistics. The "
        "base rate matters enormously.",
        "bayes",
        "conditional probability",
        "prior",
        tags=("math", "statistics"),
    ),
    _entry(
        "compound-interest",
        "Compound interest",
        "Interest is added to the principal so that future interest earns interest too. "
        "The balance after n periods is P(1 + r/n)^(nt). At a 7% annual return, money "
        "roughly doubles every ten years.",
        "compounding",
        "interest",
        "apy",
        tags=("math", "finance"),
    ),
    # -- Economics --------------------------------------------------------
    _entry(
        "inflation",
        "Inflation",
        "Inflation is a sustained rise in the general price level, reducing purchasing "
        "power. Central banks usually target around 2% per year and manage demand with "
        "interest rates. Unexpected inflation redistributes wealth between borrowers and "
        "lenders.",
        "cpi",
        "prices",
        "interest rate",
        tags=("economics",),
    ),
    _entry(
        "gdp",
        "GDP",
        "Gross domestic product measures the market value of final goods and services "
        "produced in a country over a period. It counts output, not welfare: unpaid work, "
        "environmental damage and inequality sit outside it.",
        "gross domestic product",
        "economy",
        "output",
        tags=("economics",),
    ),
    _entry(
        "supply-and-demand",
        "Supply and demand",
        "Buyers want less at higher prices; sellers supply more. The equilibrium price "
        "clears the market. Shifts in either curve move price and quantity; taxes and "
        "controls create wedges and shortages.",
        "law of supply",
        "equilibrium",
        "market",
        tags=("economics",),
    ),
    _entry(
        "opportunity-cost",
        "Opportunity cost",
        "The opportunity cost of a choice is the value of the best alternative forgone. "
        "It explains why 'free' activities are not free and why trade-offs underpin all "
        "economic decisions.",
        "trade-offs",
        "economics",
        "cost",
        tags=("economics",),
    ),
    # -- Geography & Earth ------------------------------------------------
    _entry(
        "mount-everest",
        "Mount Everest",
        "Mount Everest is Earth's highest mountain above sea level, at 8,848.86 "
        "metres following the 2020 China–Nepal survey. It sits in the Himalayas on "
        "the Nepal–China border; Edmund Hillary and Tenzing Norgay made the first "
        "confirmed ascent in 1953.",
        "everest",
        "tallest mountain",
        "highest mountain",
        "sagarmatha",
        "chomolungma",
        tags=("geography", "nature"),
    ),
    _entry(
        "nile",
        "The Nile",
        "The Nile is usually called the longest river in the world, at about 6,650 "
        "km. It flows north through northeastern Africa, where the White Nile and "
        "Blue Nile meet at Khartoum, and empties into the Mediterranean. Ancient "
        "Egypt depended on its annual floods.",
        "longest river",
        "river nile",
        "blue nile",
        "white nile",
        tags=("geography", "history"),
    ),
    _entry(
        "amazon",
        "The Amazon",
        "The Amazon is South America's largest river by discharge and drainage area, "
        "about 6,400 km long. Its basin contains the Amazon rainforest, home to "
        "roughly one in ten known species. Deforestation and climate change threaten "
        "the forest and the river system.",
        "amazon river",
        "amazon rainforest",
        "rainforest",
        tags=("geography", "nature"),
    ),
    _entry(
        "sahara",
        "The Sahara",
        "The Sahara is the world's largest hot desert, covering around 9.2 million "
        "km² across North Africa. It is not the largest desert overall: Antarctica is "
        "a polar desert and is larger. The Sahara contains rocky plateaus, dunes, "
        "oases and sparse settlements.",
        "largest hot desert",
        "desert",
        "north africa",
        tags=("geography", "nature"),
    ),
    _entry(
        "pacific-ocean",
        "The Pacific Ocean",
        "The Pacific is the largest and deepest ocean, covering about one-third of "
        "Earth's surface. The Challenger Deep in the Mariana Trench reaches roughly "
        "10,935 metres. The Ring of Fire around its edges hosts most of the world's "
        "active volcanoes and many earthquakes.",
        "largest ocean",
        "deepest ocean",
        "mariana trench",
        "ring of fire",
        "ocean",
        tags=("geography", "nature"),
    ),
    _entry(
        "antarctica",
        "Antarctica",
        "Antarctica is the southernmost continent, centred on the South Pole. About "
        "98% of it is covered by ice, holding roughly 70% of the world's fresh water. "
        "It has no permanent human population; the 1959 Antarctic Treaty reserves it "
        "for peaceful scientific work.",
        "south pole",
        "antarctic",
        "ice sheet",
        tags=("geography", "nature"),
    ),
    _entry(
        "great-barrier-reef",
        "The Great Barrier Reef",
        "The Great Barrier Reef is the world's largest coral reef system, stretching "
        "about 2,300 km off Queensland, Australia. It supports thousands of species "
        "but is threatened by marine heatwaves, coral bleaching and runoff.",
        "coral reef",
        "reef",
        "queensland",
        tags=("geography", "nature", "climate"),
    ),
    _entry(
        "volcano",
        "Volcanoes",
        "A volcano is an opening in a planet's crust through which magma, ash and "
        "gases escape. Most form at tectonic plate boundaries or over hotspots; "
        "eruptions can be gentle lava flows or explosive. Large eruptions can "
        "temporarily cool the climate.",
        "volcanoes",
        "volcanic eruption",
        "lava",
        "magma",
        tags=("geography", "science"),
    ),
    _entry(
        "earthquakes",
        "Earthquakes",
        "An earthquake is the sudden release of stored energy when rock slips along "
        "a fault, sending seismic waves through the ground. Magnitude is "
        "logarithmic; most quakes occur at plate boundaries, though intraplate "
        "quakes happen too. Underwater quakes can trigger tsunamis.",
        "earthquake",
        "seismic",
        "fault line",
        tags=("geography", "science"),
    ),
    _entry(
        "water-cycle",
        "The water cycle",
        "The water cycle is the continuous movement of water through evaporation, "
        "transpiration, condensation, precipitation and runoff. The Sun powers it. "
        "About 97% of Earth's water is in the oceans, and only a small fraction is "
        "readily available fresh water.",
        "hydrologic cycle",
        "evaporation",
        "precipitation",
        "rain",
        tags=("geography", "science"),
    ),
    _entry(
        "lightning",
        "Lightning",
        "Lightning is an electrostatic discharge that equalises charge between "
        "clouds or between a cloud and the ground. A return stroke can heat the "
        "surrounding air to roughly 30,000 K, and the rapid expansion produces "
        "thunder. During a thunderstorm, shelter indoors and avoid open ground.",
        "thunder",
        "thunderstorm",
        "lightning strike",
        tags=("geography", "science"),
    ),
    # -- Countries --------------------------------------------------------
    _entry(
        "france",
        "France",
        "France is a country in Western Europe with its capital at Paris. It is a "
        "founding member of the European Union, a permanent member of the UN "
        "Security Council, and one of the world's largest economies. It is known for "
        "its art, cuisine and revolutionary history.",
        "capital of france",
        "paris",
        "french republic",
        tags=("geography", "countries"),
    ),
    _entry(
        "japan",
        "Japan",
        "Japan is an island country in East Asia with its capital at Tokyo. It is a "
        "constitutional monarchy with a parliamentary government and one of the "
        "world's largest economies. Its thousands of islands stretch from Hokkaido "
        "to Okinawa.",
        "capital of japan",
        "tokyo",
        "japanese",
        tags=("geography", "countries"),
    ),
    _entry(
        "australia",
        "Australia",
        "Australia is both a continent and a country, with its capital at Canberra. "
        "Its largest cities are Sydney and Melbourne. It is a federal parliamentary "
        "democracy and constitutional monarchy, home to many species found nowhere "
        "else.",
        "capital of australia",
        "canberra",
        "sydney",
        "australian",
        tags=("geography", "countries"),
    ),
    _entry(
        "canada",
        "Canada",
        "Canada is a country in northern North America with its capital at Ottawa. "
        "It is the second-largest country by area, a constitutional monarchy and a "
        "federal parliamentary democracy with English and French as official "
        "languages.",
        "capital of canada",
        "ottawa",
        "canadian",
        tags=("geography", "countries"),
    ),
    _entry(
        "brazil",
        "Brazil",
        "Brazil is the largest country in South America, with its capital at "
        "Brasília. It is a federal republic of 26 states and the Federal District, "
        "and home to most of the Amazon rainforest. Portuguese is its official "
        "language.",
        "capital of brazil",
        "brasilia",
        "brazilian",
        tags=("geography", "countries"),
    ),
    _entry(
        "india",
        "India",
        "India is a country in South Asia with its capital at New Delhi. It is the "
        "world's most populous country, a federal parliamentary republic, and has 22 "
        "languages listed in its constitution. Its economy and cultural output are "
        "highly diverse.",
        "capital of india",
        "new delhi",
        "indian",
        tags=("geography", "countries"),
    ),
    _entry(
        "egypt",
        "Egypt",
        "Egypt is a country in North Africa with its capital at Cairo. It is a "
        "republic, and most of its population lives along the Nile. The Suez Canal "
        "links the Mediterranean and Red Seas, and ancient monuments such as the "
        "Giza pyramids draw visitors worldwide.",
        "capital of egypt",
        "cairo",
        "egyptian",
        tags=("geography", "countries"),
    ),
    _entry(
        "united-kingdom",
        "United Kingdom",
        "The United Kingdom is a country in northwestern Europe made up of England, "
        "Scotland, Wales and Northern Ireland. Its capital is London. It is a "
        "constitutional monarchy and parliamentary democracy; it left the European "
        "Union in 2020.",
        "uk",
        "britain",
        "england",
        "london",
        "capital of the uk",
        "capital of england",
        tags=("geography", "countries"),
    ),
    _entry(
        "united-states",
        "United States",
        "The United States is a federal republic in North America with its capital "
        "at Washington, D.C., not New York City. It has 50 states, a president and "
        "Congress, and one of the world's largest economies. Its population is more "
        "than 330 million.",
        "usa",
        "us",
        "united states of america",
        "capital of the usa",
        "capital of the us",
        "capital of the united states",
        "washington dc",
        tags=("geography", "countries"),
    ),
    # -- Science & the body -----------------------------------------------
    _entry(
        "atom",
        "Atoms",
        "An atom is the smallest unit of an element that retains its chemical "
        "properties. It has a nucleus of protons and neutrons, surrounded by "
        "electrons. The number of protons fixes the element's atomic number. Atoms "
        "are mostly empty space.",
        "atomic structure",
        "proton",
        "neutron",
        "electron",
        tags=("science", "physics"),
    ),
    _entry(
        "electricity",
        "Electricity",
        "Electricity is the flow of electric charge, typically electrons in a "
        "conductor. Current is measured in amperes, voltage in volts and resistance "
        "in ohms; Ohm's law relates them as V = IR. Power grids transmit energy at "
        "high voltage to reduce losses.",
        "electric current",
        "voltage",
        "ohm's law",
        "electric",
        tags=("science", "physics"),
    ),
    _entry(
        "magnetism",
        "Magnetism",
        "Magnetism arises from moving electric charges and the intrinsic spin of "
        "particles. Magnets have north and south poles; like poles repel and "
        "opposites attract. Earth's magnetic field deflects much of the solar wind, "
        "and electromagnets power motors and MRI scanners.",
        "magnetic field",
        "electromagnet",
        "magnet",
        tags=("science", "physics"),
    ),
    _entry(
        "sound",
        "Sound",
        "Sound is a mechanical wave of pressure variations that travels through a "
        "medium. Frequency determines pitch, amplitude determines loudness, and "
        "sound cannot travel through a vacuum. In air at 20 °C it moves at roughly "
        "343 m/s.",
        "sound wave",
        "acoustics",
        "frequency",
        tags=("science", "physics"),
    ),
    _entry(
        "light",
        "Light",
        "Light is electromagnetic radiation visible to the human eye between roughly "
        "380 and 750 nanometres. It travels at 299,792,458 m/s in a vacuum and "
        "behaves as both a wave and a stream of photons. Reflection, refraction and "
        "dispersion explain mirrors, lenses and rainbows.",
        "visible light",
        "electromagnetic spectrum",
        "photon",
        tags=("science", "physics"),
    ),
    _entry(
        "cell",
        "Cells",
        "A cell is the basic structural and functional unit of life. Prokaryotic "
        "cells lack a membrane-bound nucleus; eukaryotic cells contain organelles "
        "such as mitochondria and, in plants, chloroplasts. Cells divide to grow and "
        "repair tissues.",
        "cells",
        "cell membrane",
        "eukaryote",
        "prokaryote",
        tags=("science", "biology"),
    ),
    _entry(
        "human-heart",
        "The human heart",
        "The human heart is a four-chambered muscular pump that drives blood through "
        "the pulmonary and systemic circulations. The right side sends blood to the "
        "lungs; the left side pumps oxygenated blood to the body. A typical resting "
        "rate is 60–100 beats per minute.",
        "heart",
        "cardiovascular system",
        "cardiac",
        tags=("science", "health"),
    ),
    _entry(
        "human-brain",
        "The human brain",
        "The human brain is a roughly 1.4 kg organ containing about 86 billion "
        "neurons. Its cortex handles perception, language and planning; the "
        "cerebellum coordinates movement, and the brainstem regulates vital "
        "functions. It remains plastic throughout life.",
        "brain",
        "cerebrum",
        "cortex",
        tags=("science", "biology"),
    ),
    _entry(
        "blood",
        "Blood",
        "Blood is a connective tissue made of plasma and cells: red blood cells "
        "carry oxygen using haemoglobin, white blood cells support immunity, and "
        "platelets help clotting. An adult has roughly five litres. Blood also "
        "distributes nutrients, hormones and heat.",
        "red blood cells",
        "plasma",
        "platelets",
        tags=("science", "health"),
    ),
    _entry(
        "virus",
        "Viruses",
        "A virus is an infectious agent made of genetic material wrapped in protein, "
        "sometimes with a lipid envelope. It can replicate only inside a host cell. "
        "Antibiotics do not treat viral infections; vaccines and some antiviral "
        "drugs do.",
        "viruses",
        "viral infection",
        "pathogen",
        tags=("science", "health"),
    ),
    _entry(
        "ozone-layer",
        "The ozone layer",
        "The ozone layer is a region of the stratosphere rich in ozone (O₃) that "
        "absorbs most harmful UV-B and UV-C radiation. Chlorofluorocarbons depleted "
        "it; the 1987 Montreal Protocol phased them out, and the layer is slowly "
        "recovering.",
        "ozone",
        "ozone hole",
        "cfc",
        "montreal protocol",
        tags=("science", "climate"),
    ),
    # -- History & civics -------------------------------------------------
    _entry(
        "ancient-egypt",
        "Ancient Egypt",
        "Ancient Egypt was a civilisation along the Nile that emerged around 3100 "
        "BCE. Pharaohs ruled a centralised state; pyramids, temples and hieroglyphic "
        "writing are its best-known achievements. The Rosetta Stone later allowed "
        "scholars to decipher hieroglyphs.",
        "egyptian civilization",
        "pyramids",
        "pharaoh",
        "hieroglyphics",
        "rosetta stone",
        tags=("history",),
    ),
    _entry(
        "roman-empire",
        "The Roman Empire",
        "The Roman Empire began in 27 BCE when Augustus became the first emperor, "
        "succeeding the Roman Republic. At its height it ringed the Mediterranean, "
        "spreading Latin, Roman law, roads and aqueducts. The western empire fell in "
        "476 CE; the eastern Byzantine Empire lasted until 1453.",
        "rome",
        "roman",
        "augustus",
        "byzantine empire",
        "roman republic",
        tags=("history",),
    ),
    _entry(
        "ancient-greece",
        "Ancient Greece",
        "Ancient Greece was a collection of competing city-states, including Athens "
        "and Sparta. Athenian democracy emerged around 508 BCE; Greek thinkers "
        "shaped philosophy, history and drama. Alexander the Great's conquests spread "
        "Hellenistic culture across the eastern Mediterranean and beyond.",
        "greek civilization",
        "athens",
        "sparta",
        "hellenistic",
        "greek",
        tags=("history",),
    ),
    _entry(
        "world-war-1",
        "World War I",
        "World War I lasted from 1914 to 1918. The assassination of Archduke Franz "
        "Ferdinand helped trigger it, but deeper causes included alliance systems, "
        "militarism and imperial rivalry. Trench warfare caused immense casualties; "
        "the 1919 Treaty of Versailles imposed terms on Germany.",
        "world war 1",
        "first world war",
        "great war",
        "1914",
        "versailles",
        tags=("history",),
    ),
    _entry(
        "world-war-2",
        "World War II",
        "World War II ran from 1939 to 1945, beginning with Germany's invasion of "
        "Poland. The Allies defeated the Axis powers; the Holocaust murdered about "
        "six million Jews and millions of others. The war ended in Europe in May "
        "1945 and in the Pacific that September after the atomic bombings of "
        "Hiroshima and Nagasaki.",
        "world war 2",
        "second world war",
        "holocaust",
        "1939",
        "axis",
        tags=("history",),
    ),
    _entry(
        "apollo-11",
        "Apollo 11",
        "Apollo 11 landed the first humans on the Moon in July 1969. Neil Armstrong "
        "and Buzz Aldrin descended in the lunar module Eagle while Michael Collins "
        "orbited in Columbia. Armstrong's first step came on 20 July; the crew spent "
        "about 21.5 hours on the surface.",
        "moon landing",
        "apollo",
        "neil armstrong",
        "buzz aldrin",
        "1969",
        tags=("history", "space"),
    ),
    _entry(
        "berlin-wall",
        "The Berlin Wall",
        "The Berlin Wall was built in 1961 by East Germany to stop people fleeing to "
        "West Berlin. It became the defining symbol of the Cold War division of "
        "Europe. Mass protests opened the crossings on 9 November 1989, and Germany "
        "reunited in 1990.",
        "fall of the berlin wall",
        "east germany",
        "west berlin",
        "1989",
        tags=("history",),
    ),
    _entry(
        "maya-civilization",
        "The Maya",
        "The Maya were a Mesoamerican civilisation whose city-states flourished "
        "between roughly 250 and 900 CE, with roots much earlier. They developed "
        "hieroglyphic writing, precise calendars, astronomy and the concept of zero. "
        "Maya communities and languages survive today.",
        "mayan",
        "maya civilization",
        "tikal",
        "mesoamerica",
        tags=("history",),
    ),
    _entry(
        "united-nations",
        "The United Nations",
        "The United Nations was founded in 1945 after World War II and now has 193 "
        "member states. The General Assembly gives each member one vote; the "
        "Security Council has five permanent members with veto power. Its work spans "
        "peacekeeping, human rights, humanitarian aid and development.",
        "un",
        "security council",
        "general assembly",
        tags=("history", "civics"),
    ),
    # -- Computing --------------------------------------------------------
    _entry(
        "cpu",
        "CPUs",
        "A CPU (central processing unit) executes program instructions through a "
        "fetch-decode-execute cycle. Modern chips have multiple cores, caches and "
        "pipelines. Clock speed alone does not determine performance; architecture, "
        "core count and memory speed matter too.",
        "processor",
        "central processing unit",
        "cores",
        tags=("computing",),
    ),
    _entry(
        "operating-system",
        "Operating systems",
        "An operating system manages a computer's hardware, processes, memory, files "
        "and user permissions. Its kernel mediates access to hardware through system "
        "calls. Windows, macOS, Linux and Android are common examples.",
        "os",
        "kernel",
        "windows",
        "macos",
        tags=("computing",),
    ),
    _entry(
        "vpn",
        "VPNs",
        "A VPN (virtual private network) creates an encrypted tunnel between a "
        "device and a VPN provider, hiding traffic from the local network and ISP. "
        "The provider can still observe metadata and often traffic. It is not the "
        "same as anonymity.",
        "virtual private network",
        "vpn tunnel",
        tags=("computing", "security"),
    ),
    _entry(
        "password-security",
        "Password security",
        "Good password practice means long, unique passphrases, a password manager "
        "and two-factor authentication. Reusing passwords lets one breach compromise "
        "many accounts. Servers should store salted hashes with a slow algorithm "
        "such as Argon2 or bcrypt, never plaintext.",
        "password",
        "passphrase",
        "2fa",
        "two-factor authentication",
        "password manager",
        tags=("computing", "security"),
    ),
    _entry(
        "quantum-computing",
        "Quantum computing",
        "Quantum computers use qubits, which can exist in superpositions and become "
        "entangled. Interference lets carefully designed algorithms amplify correct "
        "answers. They promise speedups for specific problems such as factoring and "
        "simulation, not for every task; error correction remains a major challenge.",
        "qubit",
        "quantum computer",
        "quantum",
        tags=("computing",),
    ),
    _entry(
        "blockchain",
        "Blockchain",
        "A blockchain is a distributed ledger of blocks linked by cryptographic "
        "hashes and maintained by a consensus protocol. Changing old records would "
        "require rewriting later blocks across many participants. It is "
        "tamper-evident, not automatically trustworthy; cryptocurrencies are one "
        "application.",
        "distributed ledger",
        "crypto",
        "cryptocurrency",
        tags=("computing", "security"),
    ),
    _entry(
        "large-language-models",
        "Large language models",
        "A large language model is a neural network trained on text to predict the "
        "next token. Fluent output can still be false because the model optimises "
        "plausibility, not verified truth. ChatGPT is one product built on this "
        "approach. R-AGI contains no language model; every answer comes from its "
        "rules, tables and SymPy.",
        "large language model",
        "llm",
        "language model",
        "chatgpt",
        "gpt",
        tags=("computing", "ai"),
    ),
    # -- Mathematics & statistics ----------------------------------------
    _entry(
        "algebra",
        "Algebra",
        "Algebra uses symbols to represent numbers and relationships. It provides "
        "rules for manipulating equations, polynomials and functions, making unknown "
        "quantities tractable. The word comes from al-jabr in al-Khwarizmi's "
        "ninth-century work.",
        "algebraic",
        "equations",
        "variables",
        tags=("math",),
    ),
    _entry(
        "calculus",
        "Calculus",
        "Calculus studies continuous change using limits. Differential calculus "
        "measures rates and slopes; integral calculus measures accumulation and "
        "area. Newton and Leibniz developed it independently in the 17th century, "
        "and the fundamental theorem links the two.",
        "differential calculus",
        "integral calculus",
        "limits",
        tags=("math",),
    ),
    _entry(
        "geometry",
        "Geometry",
        "Geometry studies shapes, sizes, positions and spaces. Euclid organised it "
        "around axioms and proofs; coordinates and transformations extended it, and "
        "non-Euclidean geometries describe curved spaces. It underpins architecture, "
        "graphics, navigation and physics.",
        "geometric",
        "euclid",
        "shapes",
        tags=("math",),
    ),
    _entry(
        "logarithm",
        "Logarithms",
        "A logarithm answers the question 'to what power must the base be raised?' "
        "For example, log₁₀(100) = 2. Logarithms turn multiplication into addition "
        "and describe scales such as pH, decibels and earthquake magnitude; the "
        "natural logarithm uses base e.",
        "logarithmic",
        "natural log",
        "base e",
        tags=("math",),
    ),
    _entry(
        "normal-distribution",
        "The normal distribution",
        "The normal distribution is a symmetric bell-shaped probability distribution "
        "defined by its mean and standard deviation. About 68% of values fall within "
        "one standard deviation, 95% within two and 99.7% within three. The central "
        "limit theorem makes it common in statistics.",
        "bell curve",
        "gaussian distribution",
        "standard deviation",
        tags=("math", "statistics"),
    ),
    _entry(
        "correlation-causation",
        "Correlation and causation",
        "Correlation measures how strongly two variables move together, usually from "
        "-1 to 1. It does not establish causation: a confounder, reverse causation or "
        "coincidence can produce it. Controlled experiments are the strongest way to "
        "test causal claims.",
        "correlation",
        "causation",
        "correlation does not imply causation",
        "confounder",
        tags=("math", "statistics"),
    ),
    # -- Economics --------------------------------------------------------
    _entry(
        "stocks",
        "Stocks",
        "A stock is a share of ownership in a company. Its price reflects "
        "expectations about future profits, interest rates and risk; returns come "
        "from price changes and dividends. Stock prices can fall sharply, so "
        "diversification and time horizon matter.",
        "stock",
        "stock market",
        "shares",
        "equities",
        tags=("economics", "finance"),
    ),
    _entry(
        "index-funds",
        "Index funds",
        "An index fund holds a basket of securities designed to track a market index "
        "such as the S&P 500. Low fees and broad diversification make it a common "
        "passive strategy; it still loses value when the index falls and does not "
        "guarantee returns. Many ETFs are index funds.",
        "index fund",
        "etf",
        "passive investing",
        "s&p 500",
        tags=("economics", "finance"),
    ),
    _entry(
        "central-bank",
        "Central banks",
        "A central bank manages a country's money supply and interest rates, aims to "
        "keep inflation stable and acts as lender of last resort in a crisis. The "
        "Federal Reserve, European Central Bank and Bank of England are examples. "
        "Their independence from governments is debated.",
        "federal reserve",
        "ecb",
        "bank of england",
        "monetary policy",
        tags=("economics", "finance"),
    ),
    # -- Arts & humanities ------------------------------------------------
    _entry(
        "shakespeare",
        "William Shakespeare",
        "William Shakespeare (1564–1616) was an English playwright and poet. He "
        "wrote about 39 plays and 154 sonnets, including Hamlet, Macbeth and Romeo "
        "and Juliet. His works shaped English literature and are still widely "
        "performed.",
        "william shakespeare",
        "hamlet",
        "macbeth",
        "romeo and juliet",
        "globe theatre",
        tags=("arts", "literature"),
    ),
    _entry(
        "leonardo-da-vinci",
        "Leonardo da Vinci",
        "Leonardo da Vinci (1452–1519) was an Italian Renaissance artist and "
        "engineer. He painted the Mona Lisa and The Last Supper and filled notebooks "
        "with studies of anatomy, water and machines. Relatively few of his paintings "
        "survive, but his influence is enormous.",
        "leonardo",
        "da vinci",
        "mona lisa",
        "renaissance man",
        tags=("arts", "history"),
    ),
    _entry(
        "beethoven",
        "Ludwig van Beethoven",
        "Ludwig van Beethoven (1770–1827) was a German composer who bridged the "
        "Classical and Romantic eras. He wrote nine symphonies, including the Ninth "
        "with its 'Ode to Joy', plus concertos, sonatas and chamber music. He "
        "continued composing as his hearing failed.",
        "beethoven",
        "ludwig van beethoven",
        "ninth symphony",
        "ode to joy",
        tags=("arts", "music"),
    ),
    _entry(
        "jazz",
        "Jazz",
        "Jazz developed in African American communities, especially New Orleans, in "
        "the late 19th and early 20th centuries. Improvisation, syncopation and blues "
        "inflection define it; swing, bebop, cool jazz and fusion are major styles. "
        "It became a global influence on popular music.",
        "jazz music",
        "bebop",
        "swing",
        "improvisation",
        tags=("arts", "music"),
    ),
    _entry(
        "stoicism",
        "Stoicism",
        "Stoicism is an ancient Greek and Roman philosophy founded by Zeno around "
        "300 BCE. It teaches virtue as the only true good and distinguishes what we "
        "control from what we do not. Marcus Aurelius, Seneca and Epictetus are its "
        "best-known Roman-era writers.",
        "stoic",
        "marcus aurelius",
        "seneca",
        "epictetus",
        "zeno",
        tags=("arts", "philosophy"),
    ),
    _entry(
        "cognitive-biases",
        "Cognitive biases",
        "Cognitive biases are systematic patterns in judgement that deviate from "
        "ideal reasoning. Confirmation bias favours evidence that supports existing "
        "beliefs; anchoring overweights an initial value; availability overestimates "
        "vivid examples. Awareness helps, but structured procedures and data are "
        "stronger debiasing tools.",
        "cognitive bias",
        "confirmation bias",
        "anchoring",
        "availability heuristic",
        "heuristics",
        tags=("arts", "psychology"),
    ),
    # -- Everyday health --------------------------------------------------
    _entry(
        "coffee",
        "Coffee",
        "Coffee is brewed from roasted Coffea seeds and contains caffeine, which "
        "blocks adenosine receptors and increases alertness. Effects vary widely, and "
        "caffeine late in the day can disrupt sleep. Moderate consumption is generally "
        "considered safe for most adults, but this is general information, not medical "
        "advice.",
        "caffeine",
        "espresso",
        "coffee bean",
        tags=("health", "everyday"),
    ),
    _entry(
        "exercise",
        "Exercise",
        "Exercise is planned physical activity that improves cardiovascular fitness, "
        "strength, mobility and mental health. For adults, the WHO recommends 150–300 "
        "minutes of moderate aerobic activity a week plus muscle-strengthening "
        "sessions. Start at a level you can sustain and seek medical advice for "
        "existing conditions.",
        "workout",
        "fitness",
        "physical activity",
        "gym",
        tags=("health", "everyday"),
    ),
    _entry(
        "nutrition",
        "Nutrition",
        "Nutrition is how the body obtains and uses energy and nutrients. "
        "Carbohydrates, proteins and fats provide energy; vitamins, minerals and "
        "fibre support specific functions. A varied diet is more reliable than any "
        "single 'superfood', and individual needs vary.",
        "diet",
        "healthy eating",
        "nutrients",
        "vitamins",
        tags=("health", "everyday"),
    ),
)


#: The second pack records its own file as provenance, so an answer can say
#: where its text lives without every entry repeating the string.
_MORE_SOURCE = "engines/knowledge_more.py (curated pack)"


def _entry_more(*args: object, **kwargs: object) -> KnowledgeEntry:
    kwargs.setdefault("source", _MORE_SOURCE)
    return _entry(*args, **kwargs)  # type: ignore[arg-type]


# The curated alternate phrasings are attached here rather than at a call site,
# so every engine — the brain's, the evaluators', the docs generator's — sees the
# same library. A pack or a test that builds its own entries is unaffected.
_ENTRIES = apply_synonyms(_ENTRIES + build_entries(_entry_more))

#: The curated library, before any user packs. Public so a caller can merge packs
#: without reaching for a private name.
CURATED_ENTRIES: tuple[KnowledgeEntry, ...] = _ENTRIES

#: Same deterministic seed `core.personality.DEFAULT_SEED` uses. Kept local so
#: this engine does not depend on the personality layer for one integer.
DEFAULT_SEED = 0


@dataclass(slots=True)
class KnowledgeEngine:
    """Scored lookup over the curated entries.

    Ranking comes from the deterministic inverted index in
    ``engines.knowledge_index`` (BM25 over weighted fields). The coverage and
    ambiguity guards below are the ones that keep unknown questions refused.
    """

    entries: tuple[KnowledgeEntry, ...] = field(default=_ENTRIES)
    #: Minimum BM25 score for a query to count as a match. Calibrated against the
    #: authored knowledge suite; see ``docs/plans/P3-STATUS.md``.
    min_score: float = DEFAULT_MIN_SCORE
    # Seeded so "a random fact" is reproducible for a given knowledge state; the
    # variety comes from the sequence of draws, not from system entropy.
    _random: random.Random = field(default_factory=lambda: random.Random(DEFAULT_SEED))
    #: Built once in ``__post_init__``; read-only afterwards.
    index: KnowledgeIndex = field(init=False, repr=False, compare=False)
    #: Exact keys and lowercased titles, resolved before ranking.
    _exact: dict[str, KnowledgeEntry] = field(
        init=False, repr=False, compare=False, default_factory=dict
    )
    #: One message per user pack that was skipped, so a bad file is visible
    #: instead of silently absent.
    pack_problems: tuple[str, ...] = field(default=(), compare=False)
    #: Curated edges. When absent, no specificity preference is made at all: the
    #: retriever never guesses a hierarchy it cannot point at an edge for.
    graph: KnowledgeGraph | None = field(default=None, compare=False, repr=False)
    #: Rollback switch for :data:`SPECIFICITY_MARGIN`; set from the feature flag.
    specificity_tiebreak: bool = field(default=SPECIFICITY_TIEBREAK, compare=False)
    #: When the top-ranked topic does not explain the question, answer a close
    #: candidate that does. Off restores the strict single-candidate guard.
    coverage_rescue: bool = field(default=COVERAGE_RESCUE, compare=False)

    def __post_init__(self) -> None:
        if not self.entries:
            raise ValueError("Knowledge base is empty")
        # Default to the curated graph so the tie-break behaves identically in the
        # app, the tests and the evaluation runner. A key the graph does not know
        # simply never matches, which is what a synthetic test corpus wants.
        if self.graph is None:
            self.graph = KnowledgeGraph()
        self.index = KnowledgeIndex(self.entries)
        for entry in self.entries:
            self._exact.setdefault(entry.key, entry)
            self._exact.setdefault(entry.title.lower(), entry)

    # -- lookup -----------------------------------------------------------
    def lookup(self, query: str) -> KnowledgeEntry | None:
        return self.resolve(query).entry

    def is_exact(self, query: str) -> bool:
        """True when the query *is* a topic's key or title, not just about it.

        Callers use this to prefer another engine for a name it owns: "Germany"
        is a fact entity, and the knowledge entry that merely mentions Germany
        must not answer for it.
        """

        return self.normalise(query) in self._exact

    def resolve(self, query: str, *, threshold: float | None = None) -> LookupResult:
        """Resolve a query, exposing confidence and close alternatives."""

        normalised = self.normalise(query)
        empty = LookupResult(None, 0.0, (), normalised)
        if not normalised:
            return empty
        if not any(len(word) > 1 for word in re.findall(r"[a-z0-9π]+", normalised)):
            return empty
        limit = self.min_score if threshold is None else threshold

        # An exact name is answered as itself before any ranking happens. Adding a
        # bonus to whoever ranked first was wrong: an entry that merely repeats the
        # word in its body could outrank the entry the word *is* ("Germany" lost to
        # "The Berlin Wall"), and the bonus then applied to the wrong entry.
        exact = self._exact.get(normalised)
        if exact is not None:
            return LookupResult(exact, 1.0, (), normalised)

        ranked = self.index.rank(normalised)
        if not ranked:
            return empty
        best_score, best = ranked[0]
        if best_score < limit:
            return empty

        # A question about a word no entry has ever used is not a question about a
        # topic in the library, whatever else in the sentence matches.
        if self.index.unknown_subject(normalised):
            return empty

        second_score = ranked[1][0] if len(ranked) > 1 else 0.0

        # A curated edge may settle this near-tie *before* the coverage guard runs:
        # the guard measures whether the winner explains the question, and when the
        # winner is the broader host the guard is measuring the wrong topic. This
        # is the U1 fix for cases like "how do websites store your password
        # safely", where the right topic ranks second by a few percent.
        #
        # Only relation types with a declared direction may do this (see
        # ``knowledge_graph.GENERAL_ENDPOINT``), and the decision becomes visible
        # provenance rather than a silent reorder.
        specificity = ""
        if self.specificity_tiebreak and len(ranked) > 1:
            gap = best_score - second_score
            close_enough = gap <= best_score * SPECIFICITY_MARGIN
            if best_score > 0 and second_score >= limit and close_enough:
                edge = self._specific_edge(best, ranked[1][1])
                if edge is not None:
                    specificity = (
                        f"ranked over a broader topic: {best.title} "
                        f"({edge.describe()}, curated)"
                    )
                    best, best_score = ranked[1][1], second_score

        # A ranking match still has to explain the question. This is the guard that
        # keeps a body word from turning an unknown question into an answer.
        # It judges the *question*, not the top row: when the winner is a broader
        # topic that repeats one word, a close candidate that explains the whole
        # question is the answer. Without this, an unseen phrasing is refused even
        # though the right entry covers every token it contains.
        coverage = self.index.coverage(best, normalised)
        fuzzy = _best_ratio(best, normalised)
        if coverage < COVERAGE_FLOOR and fuzzy < 0.9:
            explained = (
                self._best_explained(ranked, normalised, limit, best_score)
                if self.coverage_rescue
                else None
            )
            if explained is None:
                return empty
            best, best_score, coverage = explained
            second_score = 0.0

        close = tuple(
            entry
            for score, entry in ranked[1:]
            if score >= limit and score >= best_score * 0.8
        )[:2]
        ambiguous = bool(close) and best_score - second_score <= max(
            1.5, best_score * 0.15
        )
        confidence = min(0.98, 0.55 + best_score / 40.0)
        # A curated specificity decision replaces the ambiguity question: an edge
        # already answered it, so asking the user would be pretending not to know.
        if specificity:
            return LookupResult(best, confidence, (), normalised, specificity)
        if ambiguous:
            confidence = min(confidence, 0.55)
        return LookupResult(
            best,
            confidence,
            close if ambiguous else (),
            normalised,
        )

    def _best_explained(
        self,
        ranked: list[tuple[float, KnowledgeEntry]],
        normalised: str,
        limit: float,
        best_score: float,
    ) -> tuple[KnowledgeEntry, float, float] | None:
        """The strongest candidate that actually explains the question, if any.

        A candidate must clear the match floor, carry at least
        ``EXPLAINED_SCORE_SHARE`` of the top score, and cover at least
        ``COVERAGE_FLOOR`` of the question's content tokens. Ties are settled by
        score and then by key so the choice stays deterministic.
        """

        candidates: list[tuple[float, float, str, KnowledgeEntry]] = []
        for score, entry in ranked[:COVERAGE_CANDIDATES]:
            if score < limit or score < best_score * EXPLAINED_SCORE_SHARE:
                continue
            coverage = self.index.coverage(entry, normalised)
            if coverage < COVERAGE_FLOOR:
                continue
            candidates.append((coverage, score, entry.key, entry))
        if not candidates:
            return None
        candidates.sort(key=lambda item: (-item[0], -item[1], item[2]))
        coverage, score, _key, entry = candidates[0]
        return entry, score, coverage

    def _specific_edge(self, top: KnowledgeEntry, runner_up: KnowledgeEntry) -> Edge | None:
        """The curated edge that makes ``runner_up`` the narrower topic of ``top``.

        Returns ``None`` unless the edge table explicitly says ``top`` is the
        general case, and also when it says the opposite (``top`` is already the
        specific topic, so there is nothing to prefer).
        """

        if self.graph is None:
            return None
        edge = self.graph.general_edge(top.key, runner_up.key)
        if edge is not None:
            return edge
        return None

    def search(self, query: str, limit: int = 5) -> list[KnowledgeEntry]:
        """Ranked entries for the Knowledge Center search box."""

        normalised = self.normalise(query)
        if not normalised:
            return []
        return [
            entry
            for score, entry in self.index.rank(normalised)
            if score >= self.min_score
        ][:limit]

    def related(self, entry: KnowledgeEntry, limit: int = 3) -> list[KnowledgeEntry]:
        """Lexical neighbours of an entry, for browsing (not curated edges)."""

        return self.index.related(entry, limit)

    @staticmethod
    def negated(query: str) -> bool:
        """True when the question is phrased as a negation.

        Detection only: a negated question is still resolved by its own words so
        the answer keeps its evidence, and the caller can decide whether to say
        that the search was negated. "not" alone would also fire on "note", so
        the check is word-bounded.
        """

        return bool(re.search(r"\b(?:not|never|no longer|none of)\b", (query or "").lower()))

    def suggestions(self, query: str, limit: int = 3) -> list[str]:
        """Typo-tolerant title suggestions, best first."""

        normalised = self.normalise(query)
        if not normalised:
            return []
        ranked = [entry for _, entry in self.index.rank(normalised)]
        ratios: list[tuple[float, str, KnowledgeEntry]] = []
        for entry in self.entries:
            if entry in ranked:
                continue
            ratio = SequenceMatcher(None, normalised, entry.title.lower()).ratio()
            ratios.append((ratio, entry.key, entry))
        ratios.sort(key=lambda item: (-item[0], item[1]))
        ordered = ranked[:limit]
        for _, _, entry in ratios:
            if len(ordered) >= limit:
                break
            if SequenceMatcher(None, normalised, entry.title.lower()).ratio() > 0.25:
                ordered.append(entry)
        return [entry.title for entry in ordered]

    def random_fact(self) -> KnowledgeEntry:
        return self._random.choice(self.entries)

    def count(self) -> int:
        return len(self.entries)

    def topics(self) -> list[str]:
        return sorted(entry.title for entry in self.entries)

    # -- text handling ----------------------------------------------------
    @staticmethod
    def normalise(query: str) -> str:
        lowered = (query or "").lower().strip()
        lowered = re.sub(r"[?!.,;:]+$", "", lowered)
        lowered = re.sub(
            r"^(?:please\s+)?(?:can you\s+|could you\s+)?(?:tell me\s+)?(?:about\s+)?",
            "",
            lowered,
        )
        lowered = re.sub(
            r"^(?:what|who|when|where|why|which|how)\s+(?:is|are|was|were|does|do|did)\s+",
            "",
            lowered,
        )
        # "tell me what photosynthesis is" reaches here as "what photosynthesis
        # is" once the lead-in is stripped; flip the inverted clause back.
        lowered = re.sub(r"^(?:what|who|which)\s+(?P<topic>.+?)\s+(?:is|are)$", r"\g<topic>", lowered)
        lowered = re.sub(r"^(?:explain|define|describe)\s+", "", lowered)
        lowered = re.sub(r"^(?:the|a|an)\s+", "", lowered)
        return lowered.strip()


def _best_ratio(entry: KnowledgeEntry, query: str) -> float:
    ratios = [
        SequenceMatcher(None, query, term.lower()).ratio()
        for term in entry.all_terms()
        if len(term) >= 4
    ]
    return max(ratios, default=0.0)


__all__ = [
    "CURATED_ENTRIES",
    "DEFAULT_MIN_SCORE",
    "SPECIFICITY_MARGIN",
    "SPECIFICITY_TIEBREAK",
    "KnowledgeEngine",
    "KnowledgeEntry",
    "LookupResult",
]
