"""The coordinator: plan, run bounded, verify, compose with provenance.

It selects only the engines that declare the capability a request asks for, never
all of them, and it runs at most ``max_engines`` of them. Composition is boring on
purpose: one admissible conclusion is the answer, two that agree are one answer
with two citations, and two that disagree are both answers with both evidence
sets. There is no third path where the coordinator invents a compromise.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.cognitive.contract import EngineDescriptor, EngineOutcome
from core.cognitive.council import Council, CouncilVerdict
from core.cognitive.registry import EngineRegistry

__all__ = [
    "Coordinator",
    "CoordinationRequest",
    "CoordinationResult",
    "FactEngineAdapter",
    "ReasoningAdapter",
    "RelationshipAdapter",
    "build_registry",
]


@dataclass(frozen=True, slots=True)
class CoordinationRequest:
    """One question, and the capabilities it needs."""

    text: str
    capabilities: tuple[str, ...] = ("answer",)
    mode: str = "answer"


@dataclass(frozen=True, slots=True)
class CoordinationResult:
    """The composed answer plus everything used to reach it."""

    text: str
    engines: tuple[str, ...] = ()
    verdict: CouncilVerdict | None = None
    composition: str = "none"
    truncated: bool = False

    @property
    def contested(self) -> bool:
        return bool(self.verdict and self.verdict.contested)


def _hop_label(hop) -> str:
    """One curated hop as ``subject relation object``, whatever shape it has."""

    edge = getattr(hop, "edge", None) or hop
    source = getattr(edge, "source", getattr(edge, "subject", ""))
    relation = getattr(edge, "relation", "")
    target = getattr(edge, "target", getattr(edge, "object", ""))
    return f"{source} {relation} {target}".strip()


class _Adapter:
    """Shared plumbing: a descriptor and a safe call."""

    descriptor: EngineDescriptor

    def describe(self) -> EngineDescriptor:
        return self.descriptor

    def handle(self, text: str, mode: str = "answer") -> EngineOutcome:  # pragma: no cover
        raise NotImplementedError


class FactEngineAdapter(_Adapter):
    """The curated fact table, behind the cognitive contract."""

    def __init__(self, facts) -> None:
        self.facts = facts
        self.descriptor = EngineDescriptor(
            id="facts",
            version="1.0.0",
            capabilities=("answer", "lookup"),
            accepts="question text",
            returns="answer text or None",
            limits={"entities": len(facts.entities)},
            modes=("answer", "verify"),
            errors=("no_match",),
        )

    def handle(self, text: str, mode: str = "answer") -> EngineOutcome:
        try:
            answer = self.facts.answer(text)
        except Exception as error:  # pragma: no cover - defensive
            return EngineOutcome("facts", error=f"{type(error).__name__}: {error}")
        if answer is None:
            return EngineOutcome("facts", refused=True, reason="not a fact question")
        return EngineOutcome(
            "facts",
            conclusion=answer,
            confidence=1.0,
            evidence=("engines/facts.py",),
        )


class RelationshipAdapter(_Adapter):
    """The curated edge table, behind the cognitive contract."""

    def __init__(self, relations) -> None:
        self.relations = relations
        self.descriptor = EngineDescriptor(
            id="relations",
            version="1.0.0",
            capabilities=("answer", "relationship"),
            accepts="question text naming two curated topics",
            returns="answer text with curated edges",
            limits={"depth": 2},
            modes=("answer",),
            errors=("no_edge",),
        )

    def handle(self, text: str, mode: str = "answer") -> EngineOutcome:
        try:
            answer = self.relations.answer(text)
        except Exception as error:  # pragma: no cover - defensive
            return EngineOutcome("relations", error=f"{type(error).__name__}: {error}")
        if answer is None:
            return EngineOutcome("relations", refused=True, reason="not a relationship question")
        if getattr(answer, "kind", "") != "answers":
            return EngineOutcome(
                "relations",
                refused=True,
                reason=getattr(answer, "kind", "no edge"),
            )
        evidence = tuple(
            _hop_label(hop) for hop in tuple(getattr(answer, "hops", ()) or ())
        )
        return EngineOutcome(
            "relations",
            conclusion=answer.text,
            confidence=1.0,
            premises=(),
            evidence=evidence or ("engines/knowledge_graph.py",),
        )


class ReasoningAdapter(_Adapter):
    """The derivation engine, behind the cognitive contract."""

    def __init__(self, reasoning) -> None:
        self.reasoning = reasoning
        self.descriptor = EngineDescriptor(
            id="reasoning",
            version="1.0.0",
            capabilities=("answer", "derivation"),
            accepts="yes/no and chain questions",
            returns="derived answer with premises",
            limits={"depth": 3, "premises": 8},
            modes=("answer", "verify"),
            errors=("no_premises", "unknown_entity"),
        )

    def handle(self, text: str, mode: str = "answer") -> EngineOutcome:
        try:
            answer = self.reasoning.answer(text)
        except Exception as error:  # pragma: no cover - defensive
            return EngineOutcome("reasoning", error=f"{type(error).__name__}: {error}")
        if answer is None:
            return EngineOutcome("reasoning", refused=True, reason="not a derivation question")
        if answer.kind != "derived":
            return EngineOutcome(
                "reasoning", refused=True, reason=answer.kind.replace("_", " ")
            )
        return EngineOutcome(
            "reasoning",
            conclusion=answer.text,
            confidence=0.9,
            premises=answer.premises,
            evidence=tuple(derivation.rule for derivation in answer.derivations),
        )


def build_registry(facts, relations, reasoning) -> EngineRegistry:
    """Register every engine this build actually has."""

    registry = EngineRegistry()
    for engine in (
        FactEngineAdapter(facts),
        RelationshipAdapter(relations),
        ReasoningAdapter(reasoning),
    ):
        registry.register(engine)
    return registry


class Coordinator:
    """Choose, run and compose engines for one request."""

    def __init__(
        self,
        registry: EngineRegistry,
        council: Council | None = None,
        *,
        max_engines: int = 4,
    ) -> None:
        self.registry = registry
        self.council = council or Council()
        self.max_engines = max(1, int(max_engines))

    # -- planning --------------------------------------------------------
    def plan(self, request: CoordinationRequest) -> tuple[EngineDescriptor, ...]:
        """Only engines that declare a requested capability, in id order."""

        picked: dict[str, EngineDescriptor] = {}
        for capability in request.capabilities:
            for descriptor in self.registry.with_capability(capability):
                if request.mode in descriptor.modes:
                    picked.setdefault(descriptor.id, descriptor)
                if len(picked) >= self.max_engines:
                    return tuple(picked[key] for key in sorted(picked))
        return tuple(picked[key] for key in sorted(picked))

    # -- running ---------------------------------------------------------
    def run(self, request: CoordinationRequest) -> CoordinationResult:
        planned = self.plan(request)
        outcomes: list[EngineOutcome] = []
        for descriptor in planned:
            engine = self.registry.engine(descriptor.id)
            if engine is None:  # pragma: no cover - the registry built it
                continue
            try:
                outcomes.append(engine.handle(request.text, request.mode))
            except Exception as error:  # pragma: no cover - defensive
                outcomes.append(
                    EngineOutcome(
                        descriptor.id, error=f"{type(error).__name__}: {error}"
                    )
                )
        verdict = self.council.convene(outcomes)
        text, composition = self._compose(verdict)
        return CoordinationResult(
            text=text,
            engines=tuple(descriptor.id for descriptor in planned),
            verdict=verdict,
            composition=composition,
            truncated=len(verdict.outcomes) < len(planned),
        )

    # -- composition -----------------------------------------------------
    def _compose(self, verdict: CouncilVerdict) -> tuple[str, str]:
        if verdict.chosen is not None and verdict.chosen.conclusion is not None:
            agreement = len(verdict.agreement) > 1
            return verdict.chosen.conclusion, "agreement" if agreement else "single"
        spoken = verdict.spoken
        if not spoken:
            return "", "none"
        if len({(outcome.conclusion or "").strip().casefold() for outcome in spoken}) == 1:
            return spoken[0].conclusion or "", "single"
        lines = [
            "**Two engines disagree, so both answers are shown.**",
            "",
        ]
        for outcome in spoken:
            lines.append(f"- **{outcome.engine}:** {outcome.conclusion}")
            for item in outcome.evidence:
                lines.append(f"  - evidence: {item}")
            for item in outcome.premises:
                lines.append(f"  - premise: {item}")
        lines.append("")
        lines.append(
            "_Neither is preferred: the models disagree about the same question, "
            "and the premises above are how you tell which one to trust._"
        )
        return "\n".join(lines), "contested"
