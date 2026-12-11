"""Apply, preview and remove knowledge overrides (U3).

An override replaces a curated entry's title and body while the library keeps the
original text in the database row. That makes removal exact: restoring is not a
re-import, it is simply not applying the override, so the curated entry comes back
byte for byte.

Nothing here promotes an override to curated fact. An overridden entry reports
its own source and ``verification="override"``, and the answer footer says so.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import replace

from database.database import KnowledgeOverride
from engines.knowledge import KnowledgeEntry

__all__ = [
    "apply_overrides",
]


def apply_overrides(
    entries: Sequence[KnowledgeEntry],
    overrides: Iterable[KnowledgeOverride],
) -> tuple[KnowledgeEntry, ...]:
    """Return ``entries`` with every active override applied.

    An override naming a key the library does not have is skipped: an override is
    a replacement, never an entry creation path.
    """

    active = {override.entry_key: override for override in overrides if override.active}
    if not active:
        return tuple(entries)
    merged: list[KnowledgeEntry] = []
    for entry in entries:
        override = active.get(entry.key)
        if override is None:
            merged.append(entry)
            continue
        merged.append(
            replace(
                entry,
                title=override.title or entry.title,
                body=override.body or entry.body,
                source=override.source,
                updated=override.created_at[:10],
                verification="override",
            )
        )
    return tuple(merged)
