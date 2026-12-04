"""Apply, preview and remove knowledge overrides (U3).

An override replaces a curated entry's title and body while the library keeps the
original text in the database row. That makes removal exact: restoring is not a
re-import, it is simply not applying the override, so the curated entry comes back
byte for byte.

Nothing here promotes an override to curated fact. An overridden entry reports
its own source and ``verification="override"``, and the answer footer says so.
"""

from __future__ import annotations

import difflib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

from database.database import KnowledgeOverride
from engines.knowledge import KnowledgeEntry

__all__ = [
    "OverridePreview",
    "apply_overrides",
    "preview_override",
    "restore_entries",
]


@dataclass(frozen=True, slots=True)
class OverridePreview:
    """What applying an override would change, before it is applied."""

    entry_key: str
    title: str
    source: str
    changed_fields: tuple[str, ...]
    diff: str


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


def restore_entries(
    entries: Sequence[KnowledgeEntry],
    entry_keys: Iterable[str],
) -> tuple[KnowledgeEntry, ...]:
    """The library as it would be with those overrides switched off.

    Used by tests and by the Knowledge page's \"remove override\" action: the
    caller passes the *base* entries (curated plus packs) and the keys to drop.
    """

    keys = set(entry_keys)
    return tuple(entry for entry in entries if entry.key not in keys)


def preview_override(
    entry: KnowledgeEntry, title: str, body: str, source: str
) -> OverridePreview:
    """A readable diff between the curated entry and the proposed override."""

    changed: list[str] = []
    if title.strip() and title.strip() != entry.title:
        changed.append("title")
    if body.strip() and body.strip() != entry.body:
        changed.append("body")
    if not changed:
        changed.append("nothing")
    diff = "\n".join(
        difflib.unified_diff(
            entry.body.splitlines(),
            body.splitlines() or [""],
            fromfile=f"{entry.key}: curated",
            tofile=f"{entry.key}: override",
            lineterm="",
        )
    )
    return OverridePreview(
        entry_key=entry.key,
        title=title.strip() or entry.title,
        source=source,
        changed_fields=tuple(changed),
        diff=diff,
    )
