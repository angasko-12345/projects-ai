"""Response formatting between the engines and the chat surface.

Keeping formatting here means the brain decides *what* the answer is, this
module decides *how it reads*, and the interface only renders widgets.
"""

from __future__ import annotations

from datetime import datetime
from collections.abc import Sequence

from core.personality import Personality
from database.database import DocumentRecord, MemoryFact
from engines.knowledge import KnowledgeEntry
from engines.mathematics import MathResult
from features.diagnostics import Snapshot
from features.documents import Passage

_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)

_MONTHS_SHORT = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)

_WEEKDAYS = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)


def local_datetime(value: str | datetime | None) -> datetime | None:
    """Parse a stored UTC timestamp into local time."""

    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(value)
        except (TypeError, ValueError):
            return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone()
    return parsed


def format_clock(value: str | datetime | None) -> str:
    parsed = local_datetime(value)
    return parsed.strftime("%H:%M") if parsed else ""


def format_date(value: str | datetime | None) -> str:
    parsed = local_datetime(value)
    if not parsed:
        return ""
    return f"{parsed.day} {_MONTHS_SHORT[parsed.month - 1]} {parsed.year}"


class ResponseEngine:
    """Turns structured engine output into chat-ready text."""

    def __init__(self, personality: Personality) -> None:
        self.personality = personality

    # -- mathematics ------------------------------------------------------
    def math_text(self, result: MathResult, *, sentiment: str = "neutral") -> str:
        lines = ["**Answer**", "", f"```\n{result.answer}\n```"]

        if result.steps:
            lines.extend(["", "**Steps**", ""])
            for index, step in enumerate(result.steps, start=1):
                detail = f" — {step.detail}" if step.detail else ""
                lines.append(f"{index}. **{step.title}**{detail}")

        note = (result.note or "").strip()
        if note:
            lines.extend(["", f"*{note}*"])

        category = result.kind if result.kind in {"derivative", "integral"} else "math"
        quip = self.personality.maybe_quip(category, sentiment=sentiment, chance=0.25)
        if quip:
            lines.extend(["", quip])

        return "\n".join(lines)

    def plot_text(self, result: MathResult) -> str:
        lines = ["**Graph**", "", result.answer]
        if result.steps:
            lines.extend(["", "**Details**", ""])
            for step in result.steps:
                lines.append(f"- **{step.title}** — {step.detail}")
        if result.note:
            lines.extend(["", f"*{result.note}*"])
        lines.extend(["", "Click the image to open the full-size PNG on disk."])
        return "\n".join(lines)

    # -- knowledge --------------------------------------------------------
    def knowledge_text(self, entry: KnowledgeEntry) -> str:
        tags = " · ".join(entry.tags) if entry.tags else "curated"
        if entry.verification != "curated":
            # An imported topic is not curated fact, and saying so is part of the
            # provenance contract (P3 §5.6).
            return (
                f"**{entry.title}**\n\n{entry.body}\n\n"
                f"_{entry.verification} · {entry.source} · updated {entry.updated}. "
                "Imported, not independently checked._"
            )
        return (
            f"**{entry.title}**\n\n{entry.body}\n\n"
            f"_Offline knowledge base · {tags}. Curated by hand, so it is limited._"
        )

    def knowledge_related(self, entry: KnowledgeEntry, related: Sequence[KnowledgeEntry]) -> str:
        base = self.knowledge_text(entry)
        if related:
            titles = ", ".join(item.title for item in related if item.key != entry.key)
            if titles:
                base += f"\n\n**Related topics:** {titles}"
        return base

    # -- memory -----------------------------------------------------------
    def memory_saved(
        self,
        fact: MemoryFact,
        *,
        created: bool,
        sentiment: str = "neutral",
    ) -> str:
        if created:
            headline = f"Saved as memory **#{fact.id}**: {fact.fact}"
        else:
            headline = f"That was already in memory as **#{fact.id}**: {fact.fact}"

        quip = self.personality.maybe_quip("memory_save", sentiment=sentiment, chance=0.4)
        lines = [headline]
        if quip:
            lines.extend(["", quip])
        lines.extend(
            [
                "",
                "Saved facts live in SQLite on this machine. Remove this one any time with "
                f"`forget {fact.id}`.",
            ]
        )
        return "\n".join(lines)

    def memory_list(
        self,
        facts: Sequence[MemoryFact],
        *,
        query: str = "",
        sentiment: str = "neutral",
    ) -> str:
        if not facts:
            if query:
                return (
                    f"I have nothing saved that matches **{query}**. "
                    "Add something with `remember that …`."
                )
            return (
                "My memory is empty right now. Tell me something worth keeping with "
                "`remember that …`."
            )

        if query:
            heading = f"**Memories matching “{query}”**"
        else:
            heading = "**Everything I remember**"

        lines = [heading, ""]
        for fact in facts:
            saved = format_date(fact.created_at)
            category = f" · {fact.category}" if fact.category and fact.category != "general" else ""
            lines.append(f"{fact.id}. {fact.fact} _(saved {saved}{category})_")

        quip = self.personality.maybe_quip("memory_recall", sentiment=sentiment, chance=0.2)
        if quip:
            lines.extend(["", quip])
        lines.extend(["", "Ask for a specific one, or say `forget 3` to remove item 3."])
        return "\n".join(lines)

    def memory_forgotten(self, facts: Sequence[MemoryFact], *, sentiment: str = "neutral") -> str:
        if not facts:
            return (
                "I couldn't find a matching memory. Use `recall` to list what I have, "
                "then reference its number."
            )
        lines = ["**Forgotten**", ""]
        for fact in facts:
            lines.append(f"- {fact.fact} _(was #{fact.id})_")
        quip = self.personality.maybe_quip("memory_forget", sentiment=sentiment, chance=0.3)
        if quip:
            lines.extend(["", quip])
        return "\n".join(lines)

    def memory_cleared(self, count: int, *, sentiment: str = "neutral") -> str:
        if count == 0:
            return "There was nothing saved to clear."
        quip = self.personality.maybe_quip("memory_empty", sentiment=sentiment, chance=0.3)
        base = f"Cleared **{count}** saved {'fact' if count == 1 else 'facts'}."
        return f"{base}\n\n{quip}" if quip else base

    # -- diagnostics ------------------------------------------------------
    def diagnostics_text(self, snapshot: Snapshot) -> str:
        lines = ["**System vitals**", ""]
        for metric in (snapshot.cpu, snapshot.memory, snapshot.disk):
            detail = f" · {metric.detail}" if metric.detail else ""
            lines.append(f"- **{metric.label}** — {metric.value}{detail}")

        if snapshot.runtime_rows:
            lines.extend(["", "**Runtime**", ""])
            for label, value in snapshot.runtime_rows:
                if label in {"Started (UTC)", "Threads"}:
                    continue
                lines.append(f"- {label}: {value}")

        lines.extend(
            [
                "",
                f"_Sampled at {snapshot.captured_at}. Open the Diagnostics page for the live view._",
            ]
        )
        return "\n".join(lines)

    # -- documents --------------------------------------------------------
    def document_summary(
        self,
        document: DocumentRecord,
        summary: str,
        keywords: Sequence[str],
        *,
        sentiment: str = "neutral",
    ) -> str:
        lines = [f"**Summary — {document.name}**", "", summary]
        if keywords:
            lines.extend(["", "**Keywords:** " + " · ".join(keywords)])
        pages = f"{document.pages} {'page' if document.pages == 1 else 'pages'} · " if document.pages else ""
        lines.extend(
            [
                "",
                f"_{pages}{document.words:,} words · {document.kind.upper()} · local file_",
            ]
        )
        quip = self.personality.maybe_quip("document", sentiment=sentiment, chance=0.25)
        if quip:
            lines.extend(["", quip])
        lines.extend(["", "Ask me to `search the document for …` if you need a specific passage."])
        return "\n".join(lines)

    def document_search(
        self,
        document: DocumentRecord,
        query: str,
        matches: Sequence,
        *,
        sentiment: str = "neutral",
    ) -> str:
        if not matches:
            return (
                f"I couldn't find **{query}** in *{document.name}*. "
                "Try a shorter phrase or a different spelling."
            )
        lines = [
            f"**{len(matches)} match{'es' if len(matches) != 1 else ''} for “{query}” in {document.name}**",
            "",
        ]
        for index, match in enumerate(matches, start=1):
            snippet = str(match.snippet).strip()
            lines.append(f"{index}. _line {match.line}_ — {snippet}")
        quip = self.personality.maybe_quip("document", sentiment=sentiment, chance=0.15)
        if quip:
            lines.extend(["", quip])
        return "\n".join(lines)

    def document_answer(
        self,
        query: str,
        passages: Sequence[Passage],
        *,
        documents: int,
        sentiment: str = "neutral",
    ) -> str:
        lines = [
            f"**From your documents — “{query}”**",
            "",
        ]
        for index, passage in enumerate(passages, start=1):
            lines.append(f"{index}. {passage.text}")
        lines.extend(["", "**Sources**"])
        for index, passage in enumerate(passages, start=1):
            lines.append(f"{index}. {passage.citation}")
        lines.extend(
            [
                "",
                f"_Ranked locally across {documents} imported "
                f"{'document' if documents == 1 else 'documents'}; "
                "every line above is quoted from the source file._",
            ]
        )
        quip = self.personality.maybe_quip("document", sentiment=sentiment, chance=0.15)
        if quip:
            lines.extend(["", quip])
        return "\n".join(lines)

    def document_answer_missing(self, query: str, *, documents: int) -> str:
        return (
            f"**Nothing in your documents about “{query}”**\n\n"
            f"I scored every sentence in {documents} imported "
            f"{'document' if documents == 1 else 'documents'} and found no real "
            "match. Try a shorter phrase, or check that the file you mean is "
            "imported on the Documents page."
        )

    def document_qa_disabled(self, *, documents: int) -> str:
        return (
            "**Multi-document Q&A is switched off.**\n\n"
            f"{documents} imported {'file is' if documents == 1 else 'files are'} "
            "available, but citation answers are disabled in **Settings → Documents**. "
            "Turn the toggle on to ask questions across all of them."
        )

    # -- fallback ---------------------------------------------------------
    def fallback(
        self,
        text: str,
        *,
        suggestions: Sequence[str] = (),
        sentiment: str = "neutral",
    ) -> str:
        base = self.personality.unknown_line(text, sentiment=sentiment)
        if suggestions:
            base += (
                "\n\nClosest topics I do cover: "
                + ", ".join(f"**{item}**" for item in suggestions)
                + "."
            )
        return base

    def riddle_hint(self, hint: str, *, attempts: int) -> str:
        prefix = "Another try" if attempts else "Hint"
        return f"**{prefix}**\n\n{hint}\n\nStill stuck? Ask for the answer."

    def riddle_correct(self, solution: str) -> str:
        return f"That's it — **{solution.rstrip('.')}**. Correct on the first logic, as expected."

    def riddle_wrong(self, hint: str, *, attempts: int) -> str:
        if attempts >= 2:
            return (
                "Not quite. I'll save you the suspense: the trick is simpler than it looks.\n\n"
                f"**Hint** — {hint}"
            )
        return f"Not quite.\n\n**Hint** — {hint}"


__all__ = [
    "ResponseEngine",
    "local_datetime",
    "format_clock",
    "format_date",
]
