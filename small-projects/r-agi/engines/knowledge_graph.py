"""Curated typed relationships between knowledge topics.

Edges are written by hand, one line each, and every endpoint must be a real
topic key: a relationship is never inferred from shared vocabulary, because two
articles using the same words is not evidence that the concepts are connected.
(The lexical neighbour list in `engines.knowledge_index` is a browsing aid and is
labelled as such.)

Traversal is bounded and deterministic: breadth first, a fixed maximum depth, one
visit per topic, and an explicit ordering so the same query always returns the
same path.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

#: The six relationship types P3 allows. `broader`/`narrower` are inverse pairs;
#: the rest are directed.
RELATION_TYPES: tuple[str, ...] = (
    "related",
    "broader",
    "narrower",
    "causes",
    "part_of",
    "used_for",
)

#: The inverse of each directed type, used when a link is walked backwards.
INVERSE: dict[str, str] = {
    "related": "related",
    "broader": "narrower",
    "narrower": "broader",
    "causes": "caused_by",
    "part_of": "has_part",
    "used_for": "uses",
}

#: Which endpoint of an edge is the **general case**, per relation type.
#:
#: This table is the only authority that lets the retriever prefer one topic as
#: "more specific" than another (``engines.knowledge``), so it is written by hand
#: and asserted by test rather than inferred from an edge's presence. Three
#: relations are deliberately ``None``:
#:
#: * ``related`` is symmetric - "A related B" says nothing about coverage.
#: * ``causes`` is causal - an effect is not a narrower topic than its cause.
#: * ``used_for`` is instrumental - "hashing used_for password security" does not
#:   make either one the general case of the other.
#:
#: ``broader``/``narrower`` are the same claim written from opposite ends, and
#: ``part_of`` names the whole as the general case (``photosynthesis part_of
#: plant`` means plant covers photosynthesis).
GENERAL_ENDPOINT: dict[str, str | None] = {
    "broader": "source",
    "narrower": "target",
    "part_of": "target",
    "related": None,
    "causes": None,
    "used_for": None,
}

#: Deepest path the traversal will follow from a starting topic.
MAX_DEPTH = 3


@dataclass(frozen=True, slots=True)
class Edge:
    """One curated relationship: ``source --relation--> target``."""

    source: str
    relation: str
    target: str
    note: str = ""

    def __post_init__(self) -> None:
        if self.relation not in RELATION_TYPES:
            raise ValueError(f"unknown relation {self.relation!r}")

    def describe(self) -> str:
        return f"{self.source} {self.relation} {self.target}"

    def specificity(self) -> tuple[str, str] | None:
        """``(general, specific)`` when this edge type carries that claim.

        Returns ``None`` for relation types whose direction is not a coverage
        claim, which is what keeps the retriever from inventing hierarchies out
        of ``related`` or ``used_for`` edges.
        """

        side = GENERAL_ENDPOINT.get(self.relation)
        if side is None:
            return None
        if side == "source":
            return (self.source, self.target)
        return (self.target, self.source)


def _edge(source: str, relation: str, target: str, note: str = "") -> Edge:
    return Edge(source=source, relation=relation, target=target, note=note)


#: Hand-written edges. Each one is a claim the curated articles actually support;
#: `validate` refuses an endpoint that is not a topic key.
_EDGES: tuple[Edge, ...] = (
    # -- structure --------------------------------------------------------
    _edge("atom", "part_of", "molecule"),
    _edge("molecule", "part_of", "cell"),
    _edge("cell", "part_of", "plant"),
    _edge("cell", "part_of", "human-heart"),
    _edge("neuron", "part_of", "human-brain"),
    _edge("dna", "part_of", "cell"),
    _edge("hydrogen", "part_of", "periodic-table"),
    _edge("carbon", "part_of", "periodic-table"),
    _edge("oxygen", "part_of", "periodic-table"),
    # -- astronomy --------------------------------------------------------
    _edge("star", "broader", "sun"),
    _edge("sun", "part_of", "solar-system"),
    _edge("mars", "part_of", "solar-system"),
    _edge("jupiter", "part_of", "solar-system"),
    _edge("saturn", "part_of", "solar-system"),
    _edge("solar-system", "part_of", "galaxy"),
    _edge("galaxy", "related", "telescope"),
    _edge("black-hole", "related", "gravity"),
    _edge("black-hole", "related", "relativity"),
    _edge("relativity", "related", "quantum-mechanics"),
    _edge("speed-of-light", "related", "light"),
    _edge("gravity", "causes", "tides"),
    _edge("moon-phases", "related", "tides"),
    _edge("big-bang", "related", "galaxy"),
    # -- physics and chemistry -------------------------------------------
    _edge("electricity", "related", "magnetism"),
    _edge("lightning", "related", "electricity"),
    _edge("sound", "related", "light"),
    _edge("entropy", "related", "quantum-mechanics"),
    _edge("acid-base", "part_of", "chemical-reaction"),
    _edge("chemical-reaction", "related", "molecule"),
    _edge("water-cycle", "related", "water"),
    _edge("ozone-layer", "related", "arctic"),
    _edge("carbon-dioxide", "causes", "greenhouse-effect"),
    _edge("greenhouse-effect", "causes", "climate-change"),
    _edge("industrial-revolution", "causes", "greenhouse-effect"),
    _edge("renewable-energy", "related", "climate-change"),
    _edge("nuclear-power", "related", "atom"),
    _edge("plate-tectonics", "causes", "earthquakes"),
    _edge("plate-tectonics", "causes", "volcano"),
    _edge("rock-cycle", "related", "volcano"),
    _edge("rock-cycle", "related", "carbon"),
    # -- life -------------------------------------------------------------
    _edge("photosynthesis", "part_of", "plant"),
    _edge("photosynthesis", "related", "oxygen"),
    _edge("dna", "related", "evolution"),
    _edge("evolution", "related", "ecology"),
    _edge("mammal", "part_of", "animal"),
    _edge("bird", "part_of", "animal"),
    _edge("insect", "part_of", "animal"),
    _edge("animal", "part_of", "ecology"),
    _edge("plant", "part_of", "ecology"),
    _edge("fungi", "part_of", "ecology"),
    _edge("bacteria", "part_of", "ecology"),
    _edge("immune-system", "related", "vaccines"),
    _edge("vaccines", "used_for", "immune-system"),
    _edge("antibiotics", "used_for", "bacteria"),
    _edge("virus", "related", "immune-system"),
    _edge("rainforest", "related", "climate-change"),
    _edge("arctic", "related", "climate-change"),
    _edge("antarctica", "related", "arctic"),
    _edge("japan", "related", "earthquakes"),
    # -- computing --------------------------------------------------------
    _edge("recursion", "part_of", "algorithm"),
    _edge("binary", "related", "cpu"),
    _edge("cpu", "part_of", "von-neumann-architecture"),
    _edge("semiconductor", "used_for", "cpu"),
    _edge("moore-law", "related", "semiconductor"),
    _edge("linux", "part_of", "operating-system"),
    _edge("linux", "related", "open-source"),
    _edge("git", "related", "open-source"),
    _edge("sqlite", "part_of", "database"),
    _edge("dns", "part_of", "internet"),
    _edge("http", "part_of", "internet"),
    _edge("world-wide-web", "part_of", "internet"),
    _edge("internet", "related", "cloud-computing"),
    _edge("encryption", "used_for", "cybersecurity"),
    _edge("encryption", "used_for", "http"),
    _edge("hashing", "used_for", "password-security"),
    # The same relationship, stated the way the retriever needs it: hashing is a
    # narrower subject than password security, which covers the whole field. This
    # adds a direction to an edge that already existed, not a new claim, and it is
    # the only `narrower` row in the table.
    _edge("hashing", "narrower", "password-security"),
    _edge("password-security", "part_of", "cybersecurity"),
    _edge("vpn", "used_for", "cybersecurity"),
    _edge("blockchain", "used_for", "cryptocurrency"),
    _edge("rule-based-system", "part_of", "artificial-intelligence"),
    _edge("machine-learning", "part_of", "artificial-intelligence"),
    _edge("neural-network", "part_of", "machine-learning"),
    _edge("large-language-models", "part_of", "artificial-intelligence"),
    _edge("large-language-models", "related", "neural-network"),
    _edge("agi", "part_of", "artificial-intelligence"),
    _edge("turing-test", "related", "artificial-intelligence"),
    _edge("robotics", "related", "artificial-intelligence"),
    _edge("finite-state-machine", "related", "rule-based-system"),
    _edge("regular-expression", "related", "finite-state-machine"),
    _edge("quantum-computing", "related", "quantum-mechanics"),
    _edge("cloud-computing", "related", "semiconductor"),
    # -- mathematics ------------------------------------------------------
    _edge("mean-median-mode", "part_of", "statistics"),
    _edge("normal-distribution", "part_of", "statistics"),
    _edge("bayes-theorem", "part_of", "probability"),
    _edge("statistics", "related", "probability"),
    _edge("matrix", "part_of", "linear-algebra"),
    _edge("linear-algebra", "part_of", "algebra"),
    _edge("calculus", "related", "linear-algebra"),
    _edge("geometry", "related", "pi"),
    _edge("fibonacci", "related", "golden-ratio"),
    _edge("prime-numbers", "related", "fibonacci"),
    _edge("game-theory", "related", "probability"),
    # -- money ------------------------------------------------------------
    _edge("supply-and-demand", "causes", "inflation"),
    _edge("central-bank", "causes", "inflation"),
    _edge("inflation", "related", "recession"),
    _edge("recession", "causes", "unemployment"),
    _edge("stocks", "related", "index-funds"),
    _edge("compound-interest", "related", "index-funds"),
    _edge("opportunity-cost", "related", "supply-and-demand"),
    _edge("capitalism", "related", "supply-and-demand"),
    _edge("gdp", "related", "recession"),
    # -- history ----------------------------------------------------------
    _edge("world-war-1", "causes", "world-war-2"),
    _edge("world-war-2", "causes", "cold-war"),
    _edge("holocaust", "part_of", "world-war-2"),
    _edge("berlin-wall", "part_of", "cold-war"),
    _edge("space-race", "part_of", "cold-war"),
    _edge("apollo-11", "part_of", "space-race"),
    _edge("united-states", "related", "space-race"),
    _edge("france", "related", "french-revolution"),
    _edge("egypt", "related", "ancient-egypt"),
    _edge("united-kingdom", "related", "magna-carta"),
    _edge("american-revolution", "causes", "united-states"),
    _edge("american-civil-war", "part_of", "united-states"),
    _edge("american-civil-war", "related", "civil-rights-movement"),
    _edge("civil-rights-movement", "part_of", "united-states"),
    _edge("ancient-greece", "related", "democracy"),
    _edge("democracy", "related", "capitalism"),
    _edge("democracy", "related", "magna-carta"),
    _edge("democracy", "related", "united-nations"),
    _edge("ancient-china", "related", "silk-road"),
    _edge("mesopotamia", "related", "ancient-egypt"),
    _edge("maya-civilization", "related", "mesopotamia"),
    _edge("printing-press", "causes", "renaissance"),
    _edge("renaissance", "related", "leonardo-da-vinci"),
    _edge("christianity", "related", "roman-empire"),
    _edge("islam", "related", "ottoman-empire"),
    _edge("india", "related", "hinduism"),
    _edge("buddhism", "related", "meditation"),
    _edge("hinduism", "related", "buddhism"),
    _edge("christianity", "related", "islam"),
    _edge("stoicism", "related", "existentialism"),
    # -- geography --------------------------------------------------------
    _edge("mount-everest", "part_of", "himalayas"),
    _edge("nile", "part_of", "egypt"),
    _edge("amazon", "part_of", "brazil"),
    _edge("great-barrier-reef", "part_of", "australia"),
    _edge("sahara", "related", "arctic"),
    _edge("himalayas", "related", "india"),
    # -- culture and mind -------------------------------------------------
    _edge("beethoven", "related", "mozart"),
    _edge("shakespeare", "related", "poetry"),
    _edge("van-gogh", "related", "michelangelo"),
    _edge("jazz", "related", "beethoven"),
    _edge("neuron", "related", "sleep"),
    _edge("sleep", "related", "human-brain"),
    _edge("sleep", "related", "mental-health"),
    _edge("human-brain", "related", "cognitive-biases"),
    _edge("anxiety", "part_of", "mental-health"),
    _edge("meditation", "used_for", "anxiety"),
    _edge("exercise", "used_for", "mental-health"),
    _edge("nutrition", "related", "exercise"),
    _edge("hydration", "related", "water"),
    _edge("coffee", "related", "tea"),
    _edge("blood", "related", "human-heart"),
    _edge("human-heart", "related", "exercise"),
)


@dataclass(frozen=True, slots=True)
class Link:
    """One relationship as seen from a particular topic."""

    relation: str
    key: str
    note: str = ""
    #: True when the edge was written the other way round and walked backwards.
    inverse: bool = False


@dataclass(slots=True)
class KnowledgeGraph:
    """Curated edges with validation and bounded, deterministic traversal."""

    edges: tuple[Edge, ...] = _EDGES
    #: Adjacency, built once in ``__post_init__``.
    _by_source: dict[str, list[Edge]] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )
    _by_target: dict[str, list[Edge]] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        self._by_source = {}
        self._by_target = {}
        for edge in self.edges:
            self._by_source.setdefault(edge.source, []).append(edge)
            self._by_target.setdefault(edge.target, []).append(edge)
            # Anything that is the subject of an edge is a topic in the graph.
            self._by_source.setdefault(edge.target, [])

    # -- integrity --------------------------------------------------------
    def keys(self) -> set[str]:
        return set(self._by_source)

    def validate(self, known: Iterable[str]) -> list[str]:
        """Problems with the edge table, given the topics that exist.

        An endpoint that is not a topic key, a self-loop, a duplicate edge and an
        untyped relation are all refused; an empty list means the table is sound.
        """

        problems: list[str] = []
        known_set = set(known)
        seen: set[tuple[str, str, str]] = set()
        for edge in self.edges:
            if edge.relation not in RELATION_TYPES:
                problems.append(f"{edge.describe()}: unknown relation")
            for end in (edge.source, edge.target):
                if end not in known_set:
                    problems.append(f"{edge.describe()}: {end!r} is not a topic key")
            if edge.source == edge.target:
                problems.append(f"{edge.describe()}: self-loop")
            signature = (edge.source, edge.relation, edge.target)
            if signature in seen:
                problems.append(f"{edge.describe()}: duplicate edge")
            seen.add(signature)
        return problems

    # -- queries ----------------------------------------------------------
    def count(self) -> int:
        return len(self.edges)

    def count_by_relation(self) -> dict[str, int]:
        counts = {relation: 0 for relation in RELATION_TYPES}
        for edge in self.edges:
            counts[edge.relation] += 1
        return counts

    def links(self, key: str, relation: str | None = None) -> list[Link]:
        """Every relationship touching ``key``, in a stable order."""

        found: list[Link] = []
        for edge in self._by_source.get(key, ()):
            if relation is None or edge.relation == relation:
                found.append(Link(edge.relation, edge.target, edge.note))
        for edge in self._by_target.get(key, ()):
            if edge.target != key:
                continue
            inverse = INVERSE[edge.relation]
            if relation is None or inverse == relation:
                found.append(Link(inverse, edge.source, edge.note, inverse=True))
        found.sort(key=lambda link: (link.relation, link.key))
        return found

    def traverse(
        self,
        key: str,
        *,
        relation: str | None = None,
        depth: int = 2,
        limit: int = 24,
    ) -> list[tuple[int, str, str]]:
        """Bounded breadth-first walk: ``(depth, relation, key)`` per hop.

        Cycles are safe because each topic is visited once, and ``depth`` is
        clamped to ``MAX_DEPTH`` so a query can never walk the whole library.
        """

        if key not in self._by_source:
            return []
        limit_depth = max(1, min(depth, MAX_DEPTH))
        visited = {key}
        queue: list[tuple[str, int]] = [(key, 0)]
        results: list[tuple[int, str, str]] = []
        while queue and len(results) < limit:
            current, distance = queue.pop(0)
            if distance >= limit_depth:
                continue
            for link in self.links(current, relation):
                if link.key in visited:
                    continue
                visited.add(link.key)
                results.append((distance + 1, link.relation, link.key))
                queue.append((link.key, distance + 1))
                if len(results) >= limit:
                    break
        return results

    def related(self, key: str) -> list[str]:
        """Directly linked topics, curated only."""

        return [link.key for link in self.links(key, "related")]

    # -- specificity ------------------------------------------------------
    def general_edge(self, general_key: str, specific_key: str) -> Edge | None:
        """The curated edge proving ``general_key`` covers ``specific_key``.

        Only relation types with a declared direction qualify (see
        :data:`GENERAL_ENDPOINT`). The edge table order is fixed, so the first
        match is deterministic.
        """

        if general_key == specific_key:
            return None
        for edge in self.edges:
            pair = edge.specificity()
            if pair is not None and pair == (general_key, specific_key):
                return edge
        return None

    def is_general_of(self, general_key: str, specific_key: str) -> bool:
        """True when the curated table states ``general_key`` covers ``specific_key``."""

        return self.general_edge(general_key, specific_key) is not None


def knowledge_graph(entries: Iterable[object] | None = None) -> KnowledgeGraph:
    """A graph, optionally validated against the given entries' keys."""

    graph = KnowledgeGraph()
    if entries is not None:
        problems = graph.validate(entry.key for entry in entries)  # type: ignore[attr-defined]
        if problems:
            raise ValueError("knowledge graph is invalid: " + "; ".join(problems))
    return graph


__all__ = [
    "Edge",
    "GENERAL_ENDPOINT",
    "KnowledgeGraph",
    "Link",
    "MAX_DEPTH",
    "RELATION_TYPES",
    "knowledge_graph",
]
