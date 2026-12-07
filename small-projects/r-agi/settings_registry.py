"""One declarative list of every stored setting.

The Qt cards, the web section, the bridge's accepted keys and the coverage tests
all read this module, so a setting cannot exist without a control and a control
cannot name a key SQLite does not store. Keys are the stored preference names:
``theme`` is stored as ``theme`` and ``relations`` as ``feature.relations``.

Defaults stay in :mod:`config`, where the engines and the database helpers
already read them; this module supplies the labels, the control type, the owning
clients and the effect timing. ``tests/test_settings_registry.py`` fails when the
two disagree.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, Literal

import config

Section = Literal["Appearance", "Answers", "Voice", "Chat", "Features", "Internal"]
Control = Literal["theme", "switch", "range", "text", "none"]
Timing = Literal["immediate", "restart"]
Client = Literal["desktop", "web"]


@dataclass(frozen=True, slots=True)
class Setting:
    """One stored preference and the control that writes it."""

    key: str
    label: str
    description: str
    section: Section
    control: Control
    clients: tuple[Client, ...]
    timing: Timing = "immediate"

    def default(self) -> Any:
        """The shipped value, read from the place the code reads it."""

        if self.key in config.DEFAULT_SETTINGS:
            return config.DEFAULT_SETTINGS[self.key]
        return config.FEATURE_SETTINGS[self.key]


SETTINGS: Final[tuple[Setting, ...]] = (
    Setting(
        key="theme",
        label="Theme",
        description="Both themes use the same monochrome palette.",
        section="Appearance",
        control="theme",
        clients=("desktop", "web"),
    ),
    Setting(
        key="font_scale",
        label="Interface scale",
        description="Scale the interface type between 85% and 135%.",
        section="Appearance",
        control="range",
        clients=("desktop", "web"),
    ),
    Setting(
        key="sarcasm_level",
        label="Sarcasm level",
        description="0 is flat, 5 is as dry as the personality engine gets.",
        section="Answers",
        control="range",
        clients=("desktop", "web"),
    ),
    Setting(
        key="show_timestamps",
        label="Show timestamps",
        description="Clock time beside each message in the transcript.",
        section="Answers",
        control="switch",
        clients=("desktop", "web"),
    ),
    Setting(
        key="document_citations",
        label="Document citations",
        description="Answer cross-document questions with the page or line a sentence came from.",
        section="Answers",
        control="switch",
        clients=("desktop", "web"),
    ),
    Setting(
        key="tts_enabled",
        label="Text-to-speech",
        description="Read answers aloud with the optional desktop voice package.",
        section="Voice",
        control="switch",
        clients=("desktop",),
    ),
    Setting(
        key="tts_rate",
        label="Speech rate",
        description="Words per minute for read-aloud answers.",
        section="Voice",
        control="range",
        clients=("desktop", "web"),
    ),
    Setting(
        key="voice_input_enabled",
        label="Microphone input",
        description="Speech-to-text capture, when the optional desktop packages are installed.",
        section="Voice",
        control="switch",
        clients=("desktop",),
    ),
    Setting(
        key="vosk_model_path",
        label="Speech model folder",
        description="Path to a local speech-to-text model. Empty means the default.",
        section="Voice",
        control="text",
        clients=("desktop",),
    ),
    Setting(
        key="send_on_enter",
        label="Send on Enter",
        description="Enter sends the message; shift+Enter adds a line.",
        section="Chat",
        control="switch",
        clients=("desktop", "web"),
    ),
    Setting(
        key="typing_indicator",
        label="Typing indicator",
        description="Show an animated placeholder while an answer is being computed.",
        section="Chat",
        control="switch",
        clients=("desktop", "web"),
    ),
    Setting(
        key="active_document_id",
        label="Active document",
        description="The document the transcript attaches questions to. Set by opening a document.",
        section="Internal",
        control="none",
        clients=(),
    ),
    Setting(
        key="feature.router",
        label="Router",
        description="Structural dispatch in this build: there is no second path to fall back to.",
        section="Internal",
        control="none",
        clients=(),
    ),
    Setting(
        key="feature.specificity_tiebreak",
        label="Prefer the specific topic",
        description="When two topics share vocabulary, answer the narrower one.",
        section="Features",
        control="switch",
        clients=("desktop", "web"),
    ),
    Setting(
        key="feature.coverage_rescue",
        label="Rescue partial matches",
        description="Answer a close topic that explains the question instead of refusing.",
        section="Features",
        control="switch",
        clients=("desktop", "web"),
    ),
    Setting(
        key="feature.relations",
        label="Typed relationships",
        description="Answer relationship questions from the curated edge table.",
        section="Features",
        control="switch",
        clients=("desktop", "web"),
    ),
    Setting(
        key="feature.context_persistence",
        label="Conversation continuity",
        description="Restore bounded conversation context after a restart.",
        section="Features",
        control="switch",
        clients=("desktop", "web"),
    ),
    Setting(
        key="feature.feedback",
        label="Feedback rows",
        description="Accept helpful and not-helpful verdicts. No answer path reads them.",
        section="Features",
        control="switch",
        clients=("desktop", "web"),
    ),
    Setting(
        key="feature.reasoning",
        label="Rule-based proofs",
        description="Derive answers by bounded forward chaining over typed premises.",
        section="Features",
        control="switch",
        clients=("desktop", "web"),
    ),
)

BY_KEY: Final[dict[str, Setting]] = {row.key: row for row in SETTINGS}
SETTING_KEYS: Final[frozenset[str]] = frozenset(BY_KEY)
FEATURE_SETTINGS_LIST: Final[tuple[Setting, ...]] = tuple(
    row for row in SETTINGS if row.section == "Features"
)


def defaults() -> dict[str, Any]:
    """Every stored setting and its shipped value."""

    return {row.key: row.default() for row in SETTINGS}


def schema() -> list[dict[str, Any]]:
    """The controls a client may render, with their labels and timing."""

    return [
        {
            "key": row.key,
            "label": row.label,
            "description": row.description,
            "section": row.section,
            "control": row.control,
            "clients": list(row.clients),
            "timing": row.timing,
            "default": row.default(),
        }
        for row in SETTINGS
        if row.control != "none"
    ]


__all__ = [
    "BY_KEY",
    "FEATURE_SETTINGS_LIST",
    "SETTING_KEYS",
    "SETTINGS",
    "Setting",
    "defaults",
    "schema",
]
