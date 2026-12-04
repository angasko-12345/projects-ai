"""The council: structured disagreement, never a vote.

Two engines that disagree are not a tie to be broken by counting. A disagreement
is reported with both conclusions, both premise sets and the missing evidence, so
the reader can see why the disagreement exists. The council picks a single answer
only when exactly one admissible, non-refused conclusion exists.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.cognitive.contract import EngineOutcome

__all__ = ["Council", "CouncilVerdict", "Disagreement"]


@dataclass(frozen=True, slots=True)
class Disagreement:
    """One reason the engines do not speak with one voice."""

    kind: str
    detail: str
    sides: tuple[EngineOutcome, ...] = ()


@dataclass(frozen=True, slots=True)
class CouncilVerdict:
    """The council's report: agreements, disagreements and at most one choice."""

    outcomes: tuple[EngineOutcome, ...] = ()
    agreement: tuple[EngineOutcome, ...] = ()
    disagreements: tuple[Disagreement, ...] = ()
    chosen: EngineOutcome | None = None

    @property
    def contested(self) -> bool:
        return bool(self.disagreements)

    @property
    def spoken(self) -> tuple[EngineOutcome, ...]:
        """Engines that produced a conclusion (not a refusal, not an error)."""

        return tuple(
            outcome
            for outcome in self.outcomes
            if outcome.conclusion is not None and not outcome.error
        )

    def describe(self) -> str:
        lines: list[str] = []
        if self.chosen is not None:
            lines.append(f"chosen: {self.chosen.engine}")
        for disagreement in self.disagreements:
            lines.append(f"{disagreement.kind}: {disagreement.detail}")
        return "\n".join(lines) if lines else "no disagreement"


class Council:
    """Convene the outcomes of one request and report what they amount to."""

    def convene(self, outcomes: list[EngineOutcome] | tuple[EngineOutcome, ...]) -> CouncilVerdict:
        collected = tuple(outcomes)
        disagreements: list[Disagreement] = []

        inadmissible = tuple(outcome for outcome in collected if not outcome.admissible)
        for outcome in inadmissible:
            disagreements.append(
                Disagreement(
                    "constraint_violation",
                    f"{outcome.engine} returned a conclusion with no premises or evidence",
                    (outcome,),
                )
            )

        errors = tuple(outcome for outcome in collected if outcome.error)
        for outcome in errors:
            disagreements.append(
                Disagreement(
                    "engine_error", f"{outcome.engine}: {outcome.error}", (outcome,)
                )
            )

        spoken = tuple(
            outcome
            for outcome in collected
            if outcome.conclusion is not None and not outcome.error and outcome.admissible
        )
        groups: dict[str, list[EngineOutcome]] = {}
        for outcome in spoken:
            key = (outcome.conclusion or "").strip().casefold()
            groups.setdefault(key, []).append(outcome)

        if len(groups) > 1:
            sides = tuple(spoken)
            disagreements.append(
                Disagreement(
                    "conflicting_conclusions",
                    f"{len(groups)} engines concluded differently: "
                    + "; ".join(
                        f"{group[0].engine}: {(group[0].conclusion or '')[:80]}"
                        for group in groups.values()
                    ),
                    sides,
                )
            )
        elif len(groups) == 1 and len(next(iter(groups.values()))) > 1:
            agreement = tuple(next(iter(groups.values())))
            return CouncilVerdict(
                outcomes=collected,
                agreement=agreement,
                disagreements=tuple(disagreements),
                chosen=agreement[0],
            )

        unspoken = [outcome for outcome in collected if outcome.refused]
        if spoken and unspoken:
            disagreements.append(
                Disagreement(
                    "missing_evidence",
                    f"{len(unspoken)} engine(s) could not answer: "
                    + ", ".join(outcome.engine for outcome in unspoken),
                    tuple(unspoken),
                )
            )

        # A refusal from an engine the question was not for is normal, so
        # ``missing_evidence`` informs the report without blocking the answer.
        blocking = {
            "conflicting_conclusions",
            "constraint_violation",
            "engine_error",
        }
        contested = any(disagreement.kind in blocking for disagreement in disagreements)
        chosen = spoken[0] if len(spoken) == 1 and not contested else None
        return CouncilVerdict(
            outcomes=collected,
            disagreements=tuple(disagreements),
            chosen=chosen,
        )
