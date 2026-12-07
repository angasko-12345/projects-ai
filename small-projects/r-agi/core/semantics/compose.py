"""Deterministic response composition.

The composer turns structured outcomes into markdown. It never invents content:
every table cell, bullet and paragraph comes from an executor outcome. Structure
varies by operation (tables for comparisons, bullets for lists, numbered steps for
maths, prose for topic explanations) so answers do not all share one shape.
"""

from __future__ import annotations

from collections.abc import Sequence

from core.semantics.types import Outcome, Status

_LEADS: dict[Status, str] = {
    Status.UNSUPPORTED: "**Not something I can do.**",
    Status.MISSING_INFO: "**I'm missing something.**",
    Status.AMBIGUOUS: "**That could mean two things.**",
    Status.FAILED: "**That didn't work.**",
}

_HIDDEN_SOURCE_KINDS = {"fact"}


class ResponseComposer:
    """Renders outcomes and clarification prompts."""

    def compose(self, outcomes: Sequence[Outcome]) -> str:
        sections = [self._section(outcome) for outcome in outcomes]
        body = "\n\n".join(section for section in sections if section)
        if not body:
            return "I found nothing in that request I can answer."
        followups = list(
            dict.fromkeys(
                followup for outcome in outcomes for followup in outcome.followups
            )
        )
        if followups and len(outcomes) == 1:
            body += "\n\n_Next: " + " · ".join(followups[:2]) + "_"
        return body

    def clarify(self, detail: str, options: Sequence[str]) -> str:
        lines = ["**I need one detail.**", detail]
        if options:
            lines.append(
                "Candidates: " + ", ".join(f"**{option}**" for option in options) + "."
            )
        return "\n\n".join(lines)

    # -- one outcome -------------------------------------------------------
    def _section(self, outcome: Outcome) -> str:
        if outcome.status is not Status.OK:
            parts = [_LEADS.get(outcome.status, "**Something went wrong.**")]
            parts.extend(f"- {note}" for note in outcome.notes if note)
            return "\n".join(parts)

        parts: list[str] = []
        if outcome.title:
            parts.append(f"**{outcome.title}**")
        if outcome.rows and outcome.columns:
            parts.append(_table(outcome.columns, outcome.rows))
        if outcome.steps:
            parts.append(
                "\n".join(
                    f"{index}. {step}" for index, step in enumerate(outcome.steps, 1)
                )
            )
        if outcome.bullets:
            parts.append("\n".join(f"- {bullet}" for bullet in outcome.bullets))
        if outcome.paragraph:
            parts.append(outcome.paragraph)
        parts.extend(f"_{note}_" for note in outcome.notes if note)

        shown = [
            source
            for source in outcome.sources
            if source.kind not in _HIDDEN_SOURCE_KINDS
        ]
        if shown:
            parts.append(
                "Sources: "
                + "; ".join(
                    f"{source.kind} — {source.name}"
                    + (f" ({source.locator})" if source.locator else "")
                    for source in shown[:3]
                )
            )
        return "\n\n".join(part for part in parts if part)


def _table(columns: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    header = "| " + " | ".join(_cell(column) for column in columns) + " |"
    divider = "| " + " | ".join("---" for _ in columns) + " |"
    body = [
        "| " + " | ".join(_cell(value) for value in row) + " |" for row in rows
    ]
    return "\n".join([header, divider, *body])


def _cell(value: str) -> str:
    return str(value).replace("|", "\\|")


__all__ = ["ResponseComposer"]
