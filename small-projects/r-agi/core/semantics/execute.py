"""Deterministic execution of resolved semantic requests.

Each operation has exactly one handler. Handlers read from the existing engines,
never invent values, and return a structured :class:`Outcome` whose status says
whether the answer is complete, needs information, is unsupported or failed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from core.semantics import capabilities, lexicon
from core.semantics.types import (
    Operation,
    Outcome,
    Polarity,
    Request,
    ResolvedFrame,
    SourceRef,
    Status,
)
from engines.facts import (
    ATTRIBUTE_LABELS,
    FactEngine,
    attribute_label,
    convert_units,
    format_attribute,
    format_value,
    known_units,
)
from engines.knowledge import KnowledgeEngine
from engines.mathematics import MathEngine, MathError
from features.documents import DocumentReader
from core.memory import MemoryManager

_MAX_LISTED = 12


@dataclass(slots=True)
class SemanticServices:
    """Engine handles the semantic executor is allowed to use."""

    facts: FactEngine
    knowledge: KnowledgeEngine
    documents: DocumentReader
    memory: MemoryManager
    math: MathEngine
    diagnostics_snapshot: Callable[[], Any] | None = None
    active_document: Callable[[Any], Any] | None = None
    document_records: Callable[[], list[Any]] | None = None
    conversation_summary: Callable[[Any], str] | None = None


def _comparable(value: object) -> float:
    """Sort key that keeps non-numeric values at the bottom."""

    return float(value) if isinstance(value, (int, float)) else float("-inf")


class SemanticExecutor:
    """Runs resolved requests against the engines."""

    def __init__(self, services: SemanticServices) -> None:
        self.services = services
        self._last_target: str | None = None

    # -- entry point -------------------------------------------------------
    def execute(self, resolved: ResolvedFrame, context) -> tuple[Outcome, ...]:
        outcomes: list[Outcome] = []
        last_numeric: float | None = None
        self._last_target = None
        for item in resolved.requests:
            outcome = self._execute(item.request, context, last_numeric)
            outcomes.append(outcome)
            if outcome.numeric is not None:
                last_numeric = outcome.numeric
        return tuple(outcomes)

    # -- dispatch ----------------------------------------------------------
    def _execute(
        self, request: Request, context, last_numeric: float | None
    ) -> Outcome:
        handlers: dict[Operation, Callable[[Request, Any, float | None], Outcome]] = {
            Operation.EXPLAIN: self._explain,
            Operation.DESCRIBE: self._describe,
            Operation.ATTRIBUTE: self._attribute,
            Operation.COMPARE: self._compare,
            Operation.RANK: self._rank,
            Operation.LIST: self._list,
            Operation.CONVERT: self._convert,
            Operation.CALCULATE: self._calculate,
            Operation.SUMMARIZE: self._summarize,
            Operation.SEARCH_DOCUMENTS: self._search,
            Operation.RECALL: self._recall,
            Operation.DIAGNOSTICS: self._diagnostics,
            Operation.UNSUPPORTED: self._unsupported,
        }
        handler = handlers.get(request.operation)
        if handler is None:
            return self._unsupported(
                request,
                context,
                last_numeric,
                detail=(
                    "I parsed the request but found no capability that answers it."
                ),
            )
        return handler(request, context, last_numeric)

    # -- subjects ----------------------------------------------------------
    @staticmethod
    def _names(request: Request) -> list[str]:
        names: list[str] = []
        for mention in request.subjects:
            if mention.resolved and mention.resolved not in names:
                names.append(mention.resolved)
        return names

    def _missing_subject(self, request: Request) -> Outcome | None:
        unknown = [mention.text for mention in request.subjects if mention.kind == "unknown"]
        if not unknown:
            return None
        joined = ", ".join(f"**{name}**" for name in unknown)
        return Outcome(
            request=request,
            status=Status.MISSING_INFO,
            notes=(
                f"I don't have {joined} in my fact table or my curated topics, "
                "so I won't guess at it.",
                "I cover 50 entities (20 countries, 10 mountains, 8 planets, "
                "6 rivers, 5 oceans, the Sun) and 200 topics.",
            ),
        )

    # -- explain / describe / attribute ------------------------------------
    def _explain(self, request: Request, context, last_numeric) -> Outcome:
        missing = self._missing_subject(request)
        if missing is not None:
            return missing
        names = self._names(request)
        if not names:
            return self._needs_topic(request)
        name = names[0]

        entity = self.services.facts.find(name)
        if entity is not None and request.requirements:
            return self._attribute_rows(request, [entity], include_all=False)

        entry = self.services.knowledge.lookup(name)
        if entry is not None:
            related = [
                other.title
                for other in self.services.knowledge.entries
                if other.key != entry.key and set(other.tags) & set(entry.tags)
            ][:2]
            return Outcome(
                request=request,
                status=Status.OK,
                title=entry.title,
                paragraph=entry.body,
                sources=(SourceRef("knowledge", entry.title, entry.key),),
                followups=tuple(f"Tell me about {title}" for title in related),
                topic=entry.key,
            )
        if entity is not None:
            return self._describe(request, context, last_numeric)
        suggestions = self.services.knowledge.suggestions(name, limit=3)
        return Outcome(
            request=request,
            status=Status.MISSING_INFO,
            notes=(
                f"I have no curated topic for **{name}**.",
                "Closest topics I do have: " + ", ".join(suggestions) + "."
                if suggestions
                else "Try `/help` to see what I can answer.",
            ),
        )

    def _describe(self, request: Request, context, last_numeric) -> Outcome:
        missing = self._missing_subject(request)
        if missing is not None:
            return missing
        names = self._names(request)
        if not names:
            return self._needs_topic(request)

        entities = []
        for name in names:
            entity = self.services.facts.find(name)
            if entity is not None:
                entities.append(entity)
        if not entities:
            return self._explain(request, context, last_numeric)
        return self._attribute_rows(
            request, entities, include_all=not request.requirements
        )

    def _attribute(self, request: Request, context, last_numeric) -> Outcome:
        missing = self._missing_subject(request)
        if missing is not None:
            return missing
        names = self._names(request)
        if not names:
            return self._needs_topic(request)
        entities = []
        for name in names:
            entity = self.services.facts.find(name)
            if entity is not None:
                entities.append(entity)
            else:
                entry = self.services.knowledge.lookup(name)
                if entry is not None:
                    return Outcome(
                        request=request,
                        status=Status.OK,
                        title=entry.title,
                        paragraph=entry.body,
                        sources=(SourceRef("knowledge", entry.title, entry.key),),
                        topic=entry.key,
                    )
        if not entities:
            return self._needs_topic(request)
        return self._attribute_rows(request, entities, include_all=False)

    def _attribute_rows(
        self, request: Request, entities, *, include_all: bool
    ) -> Outcome:
        requested = [
            attribute for requirement in request.requirements for attribute in requirement.attributes
        ]
        keys: list[str] = []
        for attribute in requested:
            if attribute in ATTRIBUTE_LABELS and attribute not in keys:
                keys.append(attribute)
        if include_all or not keys:
            keys = [
                key
                for key in ATTRIBUTE_LABELS
                if any(entity.get(key) is not None for entity in entities)
            ]

        unit = request.unit
        rows: list[tuple[str, ...]] = []
        missing: list[str] = []
        unconvertible: list[str] = []
        for key in keys:
            values: list[str] = []
            converted = 0
            for entity in entities:
                raw = entity.get(key)
                if raw is None:
                    values.append("not tracked")
                    missing.append(f"{attribute_label(key)} for {entity.name}")
                elif unit:
                    formatted = format_attribute(key, raw, unit)
                    if formatted == format_value(key, raw):
                        # format_attribute falls back to the stored unit when
                        # the attribute cannot be converted, so identical
                        # output means the requested unit was ignored.
                        values.append("not convertible")
                        unconvertible.append(
                            f"{attribute_label(key)} for {entity.name}"
                        )
                    else:
                        values.append(formatted)
                        converted += 1
                else:
                    values.append(format_value(key, raw))
            if unit and converted == 0 and "not convertible" in values:
                # Nothing in this row honoured the unit: leave it out rather
                # than present unconverted values as if they had been.
                continue
            rows.append((attribute_label(key), *values))

        def unit_refusal() -> str:
            listed = "; ".join(unconvertible[:3])
            if len(unconvertible) > 3:
                listed += "; and more"
            return f"I can't express {listed} in {unit}."

        if not rows:
            return Outcome(
                request=request,
                status=Status.UNSUPPORTED,
                notes=(
                    unit_refusal()
                    if unconvertible
                    else f"I don't track {', '.join(requested) or 'that'} for these entities.",
                ),
            )

        notes: list[str] = []
        if unconvertible:
            notes.append(unit_refusal())
        if missing:
            notes.append(
                "I don't track " + "; ".join(missing[:3]) + "."
                if len(missing) <= 3
                else "I don't track several of those values."
            )
        return Outcome(
            request=request,
            status=Status.OK,
            title=", ".join(entity.name for entity in entities),
            columns=("Attribute", *[entity.name for entity in entities]),
            rows=tuple(rows),
            notes=tuple(notes),
            sources=tuple(
                SourceRef("fact", entity.name) for entity in entities
            ),
            topic=entities[0].name if len(entities) == 1 else None,
            followups=(
                ("I can also compare this with another entity.",)
                if len(entities) == 1
                else ()
            ),
        )

    # -- compare / rank ----------------------------------------------------
    def _compare(self, request: Request, context, last_numeric) -> Outcome:
        missing = self._missing_subject(request)
        if missing is not None:
            return missing
        names = self._names(request)
        entities = [entity for entity in (self.services.facts.find(name) for name in names) if entity]
        if len(entities) < 2:
            return Outcome(
                request=request,
                status=Status.MISSING_INFO,
                notes=(
                    "I need two things from my fact table to compare.",
                    "Right now I have: " + ", ".join(names) + "."
                    if names
                    else "Name two entities, for example `compare Germany and France`.",
                ),
            )

        requested = [
            attribute for requirement in request.requirements for attribute in requirement.attributes
        ]
        shared = [
            key
            for key in ATTRIBUTE_LABELS
            if all(entity.get(key) is not None for entity in entities)
        ]
        negative_note = ""
        if request.polarity is Polarity.NEGATIVE and requested:
            excluded = [key for key in requested if key in shared]
            keys = [key for key in shared if key not in excluded]
            if excluded:
                negative_note = (
                    "You asked me not to compare "
                    + ", ".join(attribute_label(key).lower() for key in excluded)
                    + ", so I compared the rest."
                )
        else:
            keys = [key for key in requested if key in shared] if requested else shared
        if not keys:
            return Outcome(
                request=request,
                status=Status.UNSUPPORTED,
                notes=(
                    "Those entities share no attribute I track"
                    + (f" in {', '.join(requested)}" if requested else "")
                    + ".",
                ),
            )

        rows: list[tuple[str, ...]] = []
        notes: list[str] = []
        for key in keys:
            values = [format_value(key, entity.get(key)) for entity in entities]
            rows.append((attribute_label(key), *values))
            if len(entities) == 2:
                left, right = (entity.get(key) for entity in entities[:2])
                if isinstance(left, (int, float)) and isinstance(right, (int, float)):
                    difference = float(left) - float(right)
                    if difference:
                        larger, smaller = (
                            (entities[0], entities[1])
                            if difference > 0
                            else (entities[1], entities[0])
                        )
                        amount = format_value(key, abs(difference))
                        notes.append(
                            f"{larger.name} has the larger "
                            f"{attribute_label(key)}: {amount} more than {smaller.name}."
                        )

        title = f"{entities[0].name} vs {entities[1].name}"
        if len(entities) > 2:
            title = ", ".join(entity.name for entity in entities)
        if negative_note:
            notes.insert(0, negative_note)
        return Outcome(
            request=request,
            status=Status.OK,
            title=title,
            columns=("Metric", *[entity.name for entity in entities]),
            rows=tuple(rows),
            notes=tuple(notes[:3]),
            sources=tuple(SourceRef("fact", entity.name) for entity in entities),
            followups=(
                f"Ask for just one metric, e.g. `compare {entities[0].name} and "
                f"{entities[1].name} by population`.",
            )
            if len(keys) > 3
            else (),
        )

    def _rank(self, request: Request, context, last_numeric) -> Outcome:
        missing = self._missing_subject(request)
        if missing is not None:
            return missing
        names = self._names(request)
        metric = request.metric
        direction = request.direction or "max"

        if len(names) >= 2:
            entities = [
                entity
                for entity in (self.services.facts.find(name) for name in names)
                if entity is not None
            ]
            if metric is None:
                metric = self._infer_metric(entities)
            if metric is None or len(entities) < 2:
                return Outcome(
                    request=request,
                    status=Status.MISSING_INFO,
                    notes=("Tell me which metric to rank them by, for example population.",),
                )
            ordered = sorted(
                entities,
                key=lambda entity: _comparable(entity.get(metric)),  # type: ignore[arg-type]
                reverse=direction == "max",
            )
            bullets = tuple(
                f"**{entity.name}** — {format_value(metric, entity.get(metric))}"
                for entity in ordered
            )
            lead = ""
            if len(ordered) == 2:
                lead = (
                    f"**{ordered[0].name}** has the "
                    f"{'larger' if direction == 'max' else 'smaller'} "
                    f"{attribute_label(metric).lower()}: "
                    f"{format_value(metric, ordered[0].get(metric))} against "
                    f"{format_value(metric, ordered[1].get(metric))} for "
                    f"**{ordered[1].name}**."
                )
            return Outcome(
                request=request,
                status=Status.OK,
                title=f"{attribute_label(metric)} ranking",
                paragraph=lead,
                bullets=bullets,
                sources=tuple(SourceRef("fact", entity.name) for entity in ordered),
                followups=(f"I can also compare {ordered[0].name} and {ordered[-1].name} directly.",),
                numeric=float(ordered[0].get(metric)),  # type: ignore[arg-type]
            )

        kind = request.kind
        if kind and metric:
            scope = next(
                (
                    constraint.text
                    for constraint in request.constraints
                    if constraint.kind == "scope"
                ),
                None,
            )
            ranked = self.services.facts.rank(
                kind, metric, direction=direction, scope=scope
            )
            if not ranked:
                return Outcome(
                    request=request,
                    status=Status.MISSING_INFO,
                    notes=(f"I have no {kind} values for {attribute_label(metric)}.",),
                )
            shown = ranked[:_MAX_LISTED]
            bullets = tuple(
                f"**{entity.name}** — {format_value(metric, entity.get(metric))}"
                for entity in shown
            )
            notes = (
                f"Ranked across the {len(ranked)} {kind} entries"
                + (f" matching **{scope}**" if scope else "")
                + ".",
            )
            return Outcome(
                request=request,
                status=Status.OK,
                title=f"{attribute_label(metric)} ranking",
                bullets=bullets,
                notes=notes,
                sources=tuple(SourceRef("fact", entity.name) for entity in shown[:3]),
                numeric=float(ranked[0].get(metric)),  # type: ignore[arg-type]
            )

        return self._needs_topic(request)

    # -- list / convert / calculate ---------------------------------------
    def _list(self, request: Request, context, last_numeric) -> Outcome:
        kind = request.kind
        if kind:
            scope = next(
                (c.text for c in request.constraints if c.kind == "scope"), None
            )
            members = self.services.facts.members(kind, scope)
            if request.metric:
                members.sort(
                    key=lambda entity: entity.get(request.metric),  # type: ignore[arg-type]
                    reverse=(request.direction or "max") == "max",
                )
            if not members:
                return Outcome(
                    request=request,
                    status=Status.MISSING_INFO,
                    notes=(f"I have no {kind} entries matching that.",),
                )
            bullets = tuple(
                f"**{entity.name}**"
                + (
                    f" — {format_value(request.metric, entity.get(request.metric))}"
                    if request.metric and entity.get(request.metric) is not None
                    else ""
                )
                for entity in members[:_MAX_LISTED]
            )
            return Outcome(
                request=request,
                status=Status.OK,
                title=f"{kind.capitalize()} list",
                bullets=bullets,
                notes=(
                    f"{len(members)} in total."
                    + (f" Showing the first {_MAX_LISTED}." if len(members) > _MAX_LISTED else ""),
                ),
                sources=(SourceRef("fact", kind),),
            )

        lowered = request.clause.lower()
        if any(word in lowered for word in lexicon.DOCUMENT_WORDS):
            records = self.services.document_records() if self.services.document_records else []
            if not records:
                return Outcome(
                    request=request,
                    status=Status.MISSING_INFO,
                    notes=("No documents are imported yet. Add one on the **Documents** page.",),
                )
            return Outcome(
                request=request,
                status=Status.OK,
                title="Imported documents",
                bullets=tuple(
                    f"**{record.name}** — {record.words:,} words, {record.pages} page(s)"
                    for record in records[:_MAX_LISTED]
                ),
                sources=tuple(SourceRef("document", record.name) for record in records[:3]),
            )

        topics = self.services.knowledge.topics()
        return Outcome(
            request=request,
            status=Status.OK,
            title=f"Curated topics ({len(topics)})",
            bullets=tuple(topics[:_MAX_LISTED]),
            notes=(f"Showing {_MAX_LISTED} of {len(topics)}. Ask about any of them by name.",),
            sources=(SourceRef("knowledge", "R-AGI knowledge pack"),),
        )

    def _convert(self, request: Request, context, last_numeric) -> Outcome:
        units = request.units
        if units is None and request.unit and request.dependency is not None:
            # Chained conversion: reuse the previous result and its unit.
            if self._last_target and last_numeric is not None:
                units = (self._last_target, request.unit)
        if not units:
            return Outcome(
                request=request,
                status=Status.MISSING_INFO,
                notes=(
                    "Give me a number and two units, e.g. `convert 3 km to miles`.",
                    "I know: " + ", ".join(known_units()[:12]) + " and more.",
                ),
            )
        source, target = units
        value = request.value if request.value is not None else last_numeric
        if value is None:
            return Outcome(
                request=request,
                status=Status.MISSING_INFO,
                notes=("How many should I convert?",),
            )
        converted = convert_units(value, source, target)
        if converted is None:
            return Outcome(
                request=request,
                status=Status.UNSUPPORTED,
                notes=(
                    f"I can't convert **{source}** to **{target}**: they measure "
                    "different things, or one of them isn't in my unit table.",
                ),
            )
        amount, label = converted
        self._last_target = target
        return Outcome(
            request=request,
            status=Status.OK,
            title="Conversion",
            paragraph=f"**{value:g} {source}** = **{amount:,.4g} {label}**",
            notes=("Exact ratio from my unit table, not an estimate.",),
            numeric=amount,
        )

    def _calculate(self, request: Request, context, last_numeric) -> Outcome:
        expression = (request.detail or request.clause).strip()
        try:
            result = self.services.math.calculate(expression)
        except MathError as error:
            return Outcome(
                request=request,
                status=Status.FAILED,
                notes=(str(error),),
            )
        steps = tuple(
            f"{step.title} — {step.detail}" if step.detail else step.title
            for step in result.steps
        )
        try:
            numeric: float | None = float(result.answer)
        except (TypeError, ValueError):
            numeric = None
        return Outcome(
            request=request,
            status=Status.OK,
            title="Calculation",
            paragraph=f"**{result.answer}**",
            steps=steps,
            sources=(SourceRef("math", expression),),
            numeric=numeric,
        )

    # -- documents, memory, diagnostics ------------------------------------
    def _summarize(self, request: Request, context, last_numeric) -> Outcome:
        if request.detail == "conversation" and self.services.conversation_summary:
            return Outcome(
                request=request,
                status=Status.OK,
                title="This conversation",
                paragraph=self.services.conversation_summary(context),
            )
        record = (
            self.services.active_document(context)
            if self.services.active_document
            else None
        )
        if record is None and self.services.document_records:
            records = self.services.document_records()
            record = records[0] if records else None
        if record is None:
            return Outcome(
                request=request,
                status=Status.MISSING_INFO,
                notes=("No document is loaded. Import one on the **Documents** page first.",),
            )
        try:
            summary = self.services.documents.summarize(record.text, sentences=5)
        except Exception as error:  # noqa: BLE001 - document text can be degenerate
            return Outcome(
                request=request,
                status=Status.FAILED,
                notes=(f"I couldn't summarise **{record.name}**: {error}",),
            )
        return Outcome(
            request=request,
            status=Status.OK,
            title=f"Summary of {record.name}",
            paragraph=summary,
            sources=(SourceRef("document", record.name, f"{record.pages} page(s)"),),
        )

    def _search(self, request: Request, context, last_numeric) -> Outcome:
        query = (request.detail or request.clause).strip()
        record = (
            self.services.active_document(context)
            if self.services.active_document
            else None
        )
        records = self.services.document_records() if self.services.document_records else []
        if record is None and not records:
            return Outcome(
                request=request,
                status=Status.MISSING_INFO,
                notes=("No documents are loaded yet.",),
            )
        matches = []
        if record is not None:
            matches = self.services.documents.search(record.text, query, limit=5)
            name = record.name
        else:
            name = records[0].name
            matches = self.services.documents.search(records[0].text, query, limit=5)
        if not matches:
            return Outcome(
                request=request,
                status=Status.MISSING_INFO,
                notes=(f"Nothing in **{name}** mentions **{query}**.",),
            )
        return Outcome(
            request=request,
            status=Status.OK,
            title=f"Matches in {name}",
            bullets=tuple(f"Line {match.line}: {match.snippet}" for match in matches),
            sources=(SourceRef("document", name),),
        )

    def _recall(self, request: Request, context, last_numeric) -> Outcome:
        query = (request.detail or "").strip()
        facts = (
            self.services.memory.recall(query)
            if query
            else self.services.memory.recall()
        )
        if not facts:
            return Outcome(
                request=request,
                status=Status.MISSING_INFO,
                notes=(
                    "Nothing you've asked me to remember matches that."
                    if query
                    else "You haven't asked me to remember anything yet.",
                ),
            )
        return Outcome(
            request=request,
            status=Status.OK,
            title="Saved memories",
            bullets=tuple(f"**#{fact.id}** — {fact.fact}" for fact in facts[:_MAX_LISTED]),
            sources=(SourceRef("memory", "saved facts"),),
        )

    def _diagnostics(self, request: Request, context, last_numeric) -> Outcome:
        if self.services.diagnostics_snapshot is None:
            return self._unsupported(request, context, last_numeric, "diagnostics")
        snapshot = self.services.diagnostics_snapshot()
        rows = (
            ("CPU", snapshot.cpu.value, snapshot.cpu.detail),
            ("Memory", snapshot.memory.value, snapshot.memory.detail),
            ("Disk", snapshot.disk.value, snapshot.disk.detail),
        )
        return Outcome(
            request=request,
            status=Status.OK,
            title="System state",
            columns=("Metric", "Value", "Detail"),
            rows=tuple(row for row in rows if row[1]),
            notes=(f"Captured at {snapshot.captured_at}." if snapshot.captured_at else "",),
            sources=(SourceRef("diagnostics", "psutil"),),
        )

    def _infer_metric(self, entities) -> str | None:
        """Choose a numeric attribute shared by every entity."""

        kinds = {entity.kind for entity in entities}
        if len(kinds) == 1:
            default = lexicon.KIND_DEFAULT_METRIC.get(next(iter(kinds)))
            if default and all(
                isinstance(entity.get(default), (int, float)) for entity in entities
            ):
                return default
        for key in ATTRIBUTE_LABELS:
            values = [entity.get(key) for entity in entities]
            if all(isinstance(value, (int, float)) for value in values):
                return key
        return None

    # -- refusals ----------------------------------------------------------
    def _unsupported(
        self, request: Request, context, last_numeric, detail: str = ""
    ) -> Outcome:
        label = request.detail or request.action_word or "that"
        reason = detail or "that needs a model I don't have"
        return Outcome(
            request=request,
            status=Status.UNSUPPORTED,
            notes=(
                f"I can't {label} — {reason}.",
                "What I can do: " + capabilities.supported_summary() + ".",
            ),
        )

    def _needs_topic(self, request: Request) -> Outcome:
        return Outcome(
            request=request,
            status=Status.MISSING_INFO,
            notes=(
                "I need a subject: a country, planet, mountain, ocean, river, topic "
                "or document name.",
            ),
        )


__all__ = ["SemanticExecutor", "SemanticServices"]
