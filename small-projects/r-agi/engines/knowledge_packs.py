"""Optional user knowledge packs: validated JSON, never code.

A pack is a small JSON file a user writes by hand. It is parsed with
``json.loads`` only — nothing is imported, evaluated or executed — and every
field is checked before an entry becomes part of the library. A pack that fails
validation contributes nothing and reports why, so a broken file cannot half-load.

Packs never overwrite curated knowledge: a key that already exists is a
validation error, not a silent replacement. Imported entries are marked
``verification="unverified"`` unless the pack says otherwise, so an answer built
from one can never be presented as curated fact.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from engines.knowledge import KnowledgeEntry

#: The only pack schema version this build understands.
PACK_VERSION = 1

#: Bounds that keep a pack a pack and not a corpus dump.
MAX_PACKS = 50
MAX_ENTRIES_PER_PACK = 500
MAX_PACK_BYTES = 2 * 1024 * 1024
MIN_BODY = 40
MAX_BODY = 8000
MAX_TERMS = 32
MAX_TERM_LENGTH = 80

#: Verification values a pack may declare. Anything else is refused.
VERIFICATION_VALUES = ("curated", "imported", "unverified")

_PACK_FIELDS = {"version", "name", "source", "updated", "verification", "entries"}
_ENTRY_FIELDS = {
    "key",
    "title",
    "body",
    "keywords",
    "aliases",
    "synonyms",
    "tags",
    "verification",
}
_KEY_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")


class PackError(ValueError):
    """A pack could not be loaded; the message says exactly which field."""


def _string_list(value: Any, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise PackError(f"{field} must be a list of strings")
    if len(value) > MAX_TERMS:
        raise PackError(f"{field} has more than {MAX_TERMS} items")
    terms: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise PackError(f"{field} must contain non-empty strings")
        text = " ".join(item.split())
        if len(text) > MAX_TERM_LENGTH:
            raise PackError(f"{field} item is longer than {MAX_TERM_LENGTH} characters")
        terms.append(text)
    return tuple(terms)


def _entry_from(
    payload: Any,
    *,
    index: int,
    source: str,
    updated: str,
    verification: str,
) -> KnowledgeEntry:
    where = f"entries[{index}]"
    if not isinstance(payload, dict):
        raise PackError(f"{where} must be an object")
    unknown = set(payload) - _ENTRY_FIELDS
    if unknown:
        raise PackError(f"{where} has unknown field(s): {', '.join(sorted(unknown))}")

    key = payload.get("key")
    if not isinstance(key, str) or not _KEY_PATTERN.match(key):
        raise PackError(f"{where}.key must be lowercase letters, digits and hyphens")
    title = payload.get("title")
    if not isinstance(title, str) or not title.strip():
        raise PackError(f"{where}.title must be a non-empty string")
    body = payload.get("body")
    if not isinstance(body, str):
        raise PackError(f"{where}.body must be a string")
    body = " ".join(body.split())
    if len(body) < MIN_BODY:
        raise PackError(f"{where}.body is shorter than {MIN_BODY} characters")
    if len(body) > MAX_BODY:
        raise PackError(f"{where}.body is longer than {MAX_BODY} characters")

    entry_verification = payload.get("verification", verification)
    if entry_verification not in VERIFICATION_VALUES:
        raise PackError(
            f"{where}.verification must be one of {', '.join(VERIFICATION_VALUES)}"
        )

    return KnowledgeEntry(
        key=key,
        title=" ".join(title.split()),
        body=body,
        keywords=_string_list(payload.get("keywords"), f"{where}.keywords"),
        aliases=_string_list(payload.get("aliases"), f"{where}.aliases"),
        synonyms=_string_list(payload.get("synonyms"), f"{where}.synonyms"),
        tags=_string_list(payload.get("tags"), f"{where}.tags"),
        source=source,
        updated=updated,
        verification=entry_verification,
    )


def load_pack(path: Path) -> tuple[KnowledgeEntry, ...]:
    """Load one pack file, or raise :class:`PackError` naming the problem."""

    path = Path(path)
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise PackError(f"{path.name}: cannot be read ({error.strerror})") from error
    if len(raw) > MAX_PACK_BYTES:
        raise PackError(f"{path.name}: larger than {MAX_PACK_BYTES} bytes")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise PackError(f"{path.name}: not valid UTF-8 JSON ({error})") from error
    if not isinstance(payload, dict):
        raise PackError(f"{path.name}: the document must be a JSON object")

    unknown = set(payload) - _PACK_FIELDS
    if unknown:
        raise PackError(
            f"{path.name}: unknown field(s): {', '.join(sorted(unknown))}"
        )
    version = payload.get("version")
    if version != PACK_VERSION:
        raise PackError(f"{path.name}: version must be {PACK_VERSION}")

    entries = payload.get("entries")
    if not isinstance(entries, list) or not entries:
        raise PackError(f"{path.name}: entries must be a non-empty list")
    if len(entries) > MAX_ENTRIES_PER_PACK:
        raise PackError(
            f"{path.name}: more than {MAX_ENTRIES_PER_PACK} entries"
        )

    verification = payload.get("verification", "unverified")
    if verification not in VERIFICATION_VALUES:
        raise PackError(
            f"{path.name}: verification must be one of "
            f"{', '.join(VERIFICATION_VALUES)}"
        )
    declared_source = payload.get("source")
    source = (
        " ".join(declared_source.split())
        if isinstance(declared_source, str) and declared_source.strip()
        else f"user pack {path.name}"
    )
    updated = payload.get("updated")
    if not isinstance(updated, str) or not updated.strip():
        updated = "unspecified"

    loaded: list[KnowledgeEntry] = []
    seen: set[str] = set()
    for index, item in enumerate(entries):
        try:
            entry = _entry_from(
                item,
                index=index,
                source=source,
                updated=updated,
                verification=verification,
            )
        except PackError as error:
            # Every message names the file it came from, so a directory scan is
            # readable without cross-referencing.
            raise PackError(f"{path.name}: {error}") from error
        if entry.key in seen:
            raise PackError(f"{path.name}: duplicate key {entry.key!r} in one pack")
        seen.add(entry.key)
        loaded.append(entry)
    return tuple(loaded)


def pack_digest(path: Path) -> str:
    """SHA-256 of a pack file, so a re-import can be recognised."""

    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def import_pack(source: Path, directory: Path) -> tuple[Path, tuple[KnowledgeEntry, ...]]:
    """Copy a validated pack into the library directory.

    Validation happens **before** anything is written, so a bad file cannot leave
    a half-imported pack behind. A file with the same name and different contents
    is stored beside the original rather than overwriting someone's work.
    """

    source = Path(source)
    entries = load_pack(source)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    payload = source.read_bytes()
    target = directory / source.name
    counter = 2
    while target.exists() and target.read_bytes() != payload:
        target = directory / f"{source.stem}-{counter}{source.suffix}"
        counter += 1
    if not target.exists():
        target.write_bytes(payload)
    return target, entries


def apply_packs(
    base: tuple[KnowledgeEntry, ...],
    directory: Path | None,
    *,
    disabled: Iterable[str] = (),
) -> tuple[tuple[KnowledgeEntry, ...], tuple[str, ...]]:
    """Curated entries plus every valid pack in ``directory``.

    Returns the merged entries and one message per pack that was skipped. A
    missing directory is normal (no packs) and reports nothing; a broken pack is
    skipped whole, never partially applied, and colliding keys are refused so a
    pack cannot replace curated knowledge.
    """

    if directory is None:
        return base, ()
    path = Path(directory)
    if not path.is_dir():
        return base, ()

    problems: list[str] = []
    entries = list(base)
    taken = {entry.key for entry in base}
    blocked = {str(Path(item)) for item in disabled}
    files = sorted(
        candidate
        for candidate in path.glob("*.json")
        if candidate.is_file() and str(candidate) not in blocked
    )
    if len(files) > MAX_PACKS:
        problems.append(
            f"{path.name}: {len(files)} pack files, only the first {MAX_PACKS} were read"
        )
        files = files[:MAX_PACKS]

    for file in files:
        try:
            loaded = load_pack(file)
        except PackError as error:
            problems.append(str(error))
            continue
        colliding = sorted({entry.key for entry in loaded} & taken)
        if colliding:
            problems.append(
                f"{file.name}: key(s) already in the library: {', '.join(colliding)}"
            )
            continue
        taken.update(entry.key for entry in loaded)
        entries.extend(loaded)
    return tuple(entries), tuple(problems)


def pack_keys(entries: Iterable[KnowledgeEntry]) -> set[str]:
    """Keys contributed by user packs, for diagnostics."""

    return {
        entry.key
        for entry in entries
        if entry.verification != "curated" or "user pack" in entry.source
    }


__all__ = [
    "MAX_ENTRIES_PER_PACK",
    "PACK_VERSION",
    "PackError",
    "apply_packs",
    "import_pack",
    "load_pack",
    "pack_digest",
    "pack_keys",
]
