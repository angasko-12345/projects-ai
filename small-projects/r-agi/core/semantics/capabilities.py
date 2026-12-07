"""What R-AGI can actually do, declared once and used for honest answers.

Every semantic operation maps to a capability record. The executor consults this
table before claiming an answer, and the composer uses it to explain a refusal
instead of improvising one.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.semantics.types import Operation


@dataclass(frozen=True, slots=True)
class Capability:
    """One supported (or explicitly unsupported) operation."""

    operation: Operation
    label: str
    description: str
    requires: tuple[str, ...] = ()
    supported: bool = True
    verified: bool = True


CAPABILITIES: dict[Operation, Capability] = {
    Operation.EXPLAIN: Capability(
        Operation.EXPLAIN,
        "Explain a topic",
        "Answer from the 200 curated topics, with the topic title as the source.",
        ("a topic",),
    ),
    Operation.DESCRIBE: Capability(
        Operation.DESCRIBE,
        "Describe an entity",
        "List every attribute the fact table holds for one entity.",
        ("an entity",),
    ),
    Operation.COMPARE: Capability(
        Operation.COMPARE,
        "Compare entities",
        "Compare two or more table entities attribute by attribute.",
        ("two entities",),
    ),
    Operation.RANK: Capability(
        Operation.RANK,
        "Rank entities",
        "Order entities of one kind by a stored numeric attribute.",
        ("entities or a kind",),
    ),
    Operation.ATTRIBUTE: Capability(
        Operation.ATTRIBUTE,
        "Look up an attribute",
        "Read population, GDP, area, height, depth, length and similar values.",
        ("an entity", "an attribute"),
    ),
    Operation.LIST: Capability(
        Operation.LIST,
        "List things",
        "List entities of a kind, imported documents, or curated topics.",
        (),
    ),
    Operation.CONVERT: Capability(
        Operation.CONVERT,
        "Convert units",
        "Convert between the 44 length and area units in the fact table.",
        ("a number", "two units"),
    ),
    Operation.CALCULATE: Capability(
        Operation.CALCULATE,
        "Calculate",
        "Exact symbolic mathematics through SymPy, with steps.",
        ("an expression",),
    ),
    Operation.SUMMARIZE: Capability(
        Operation.SUMMARIZE,
        "Summarise",
        "Extractive summaries of an imported document or this conversation.",
        (),
    ),
    Operation.SEARCH_DOCUMENTS: Capability(
        Operation.SEARCH_DOCUMENTS,
        "Search documents",
        "Find sentences in the documents you imported.",
        ("a query",),
    ),
    Operation.RECALL: Capability(
        Operation.RECALL,
        "Recall saved facts",
        "Search the facts you explicitly asked me to remember.",
        (),
    ),
    Operation.DIAGNOSTICS: Capability(
        Operation.DIAGNOSTICS,
        "Report system state",
        "Local CPU, memory, disk and runtime figures from psutil.",
        (),
    ),
    Operation.UNSUPPORTED: Capability(
        Operation.UNSUPPORTED,
        "Not available",
        "Prediction, generation, translation, browsing and other model-based work.",
        (),
        supported=False,
        verified=False,
    ),
    Operation.FRAGMENT: Capability(
        Operation.FRAGMENT,
        "Continue the previous request",
        "Resolve a follow-up against the current conversation.",
        (),
    ),
    Operation.UNKNOWN: Capability(
        Operation.UNKNOWN,
        "Unknown",
        "Nothing in the request matched a known operation.",
        (),
        supported=False,
        verified=False,
    ),
}


def capability(operation: Operation) -> Capability:
    return CAPABILITIES.get(
        operation,
        Capability(operation, "Unknown", "No capability is registered.", supported=False),
    )


def is_supported(operation: Operation) -> bool:
    return capability(operation).supported


def supported_summary() -> str:
    """One sentence listing the real capabilities, for refusals and help."""

    labels = [
        record.label.lower()
        for record in CAPABILITIES.values()
        if record.supported and record.operation is not Operation.FRAGMENT
    ]
    return ", ".join(labels[:-1]) + " and " + labels[-1]


def unsupported_reason(operation: Operation) -> str:
    record = capability(operation)
    if record.supported:
        return record.description
    return (
        f"{record.label.lower()} is outside what I do: I'm a deterministic, "
        "offline rule engine with no model behind me."
    )


__all__ = [
    "CAPABILITIES",
    "Capability",
    "capability",
    "is_supported",
    "supported_summary",
    "unsupported_reason",
]
