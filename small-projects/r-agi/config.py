"""Application metadata, filesystem layout and persisted defaults for R-AGI.

Everything R-AGI writes lives inside the project directory, under ``data/``.
There is no telemetry, no network access and no hidden state elsewhere on the
machine.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Final

APP_NAME: Final[str] = "R-AGI"
APP_FULL_NAME: Final[str] = "Real AGI"
APP_VERSION: Final[str] = "1.0.0"
APP_BUILD: Final[str] = "rule-engine-1"
APP_TAGLINE: Final[str] = "Rule-based reasoning. No neural networks."
APP_DESCRIPTION: Final[str] = (
    "R-AGI is a local, rule-based desktop assistant built with PySide6 and SymPy. "
    "It classifies intent with patterns and keywords, answers from a curated "
    "knowledge base, and computes mathematics symbolically."
)
DISCLAIMER: Final[str] = (
    "R-AGI is a rule-based assistant, not artificial general intelligence. "
    "It has no language model, no neural network and no cloud inference."
)

PROJECT_ROOT: Final[Path] = Path(__file__).resolve().parent
DATA_DIR: Final[Path] = PROJECT_ROOT / "data"
DATABASE_PATH: Final[Path] = DATA_DIR / "r_agi.sqlite3"
LOG_DIR: Final[Path] = DATA_DIR / "logs"
PLOT_DIR: Final[Path] = DATA_DIR / "plots"
#: Optional user knowledge packs (JSON). Missing directory means "no packs".
KNOWLEDGE_PACK_DIR: Final[Path] = DATA_DIR / "knowledge"
THEME_ASSET_DIR: Final[Path] = DATA_DIR / "theme_assets"
ASSETS_DIR: Final[Path] = PROJECT_ROOT / "assets"

STARTED_AT_MONOTONIC: Final[float] = time.monotonic()
STARTED_AT_UTC: Final[datetime] = datetime.now(timezone.utc)

DEFAULT_SETTINGS: Final[dict[str, Any]] = {
    "theme": "dark",
    "sarcasm_level": 3,
    "tts_enabled": False,
    "tts_rate": 175,
    "voice_input_enabled": False,
    "vosk_model_path": "",
    "send_on_enter": True,
    "show_timestamps": True,
    "document_citations": True,
    "typing_indicator": True,
    "font_scale": 1.0,
    "active_document_id": 0,
}

#: Feature flags with their code defaults. Later phases add their own entry here
#: and gate their code on it, so a phase can be rolled back without a rebuild.
#:
#: ``router`` is structural rather than optional: P1 replaced the inline dispatch
#: chain with :class:`core.router.Router`, and this build contains no second
#: dispatch path. Turning it off in preferences logs a warning and keeps routing;
#: rolling back means reverting to the pre-P1 commit.
FEATURES: Final[dict[str, bool]] = {
    "router": True,
    #: U1: prefer a curated specific topic over the broader host that shares its
    #: vocabulary. Off restores the pre-upgrade ranking exactly.
    "specificity_tiebreak": True,
    #: Retrieval: when the top-ranked topic does not explain the question, answer a
    #: close candidate that covers it instead of refusing. Off restores the strict
    #: single-candidate guard. Separate from ``specificity_tiebreak`` because this
    #: is recall, not a preference between two plausible topics.
    "coverage_rescue": True,
    #: U2: answer relationship questions from the curated edge table.
    "relations": True,
    #: U4: persist bounded conversation context so a restart keeps continuity.
    "context_persistence": True,
    #: U5: accept feedback rows (write-only; no answer reads them).
    "feedback": True,
    #: U6: bounded forward chaining over typed premises.
    "reasoning": True,
}

#: Each effective flag is mirrored to this preference key at startup, so the
#: settings page and the evaluation report can show what actually ran.
FEATURE_PREFERENCE_PREFIX: Final[str] = "feature."

#: The persisted preference for every flag, keyed the way the settings payload and
#: both settings pages read and write it. One namespace everywhere:
#: ``feature.<name>``. A bare flag name is not a preference key.
FEATURE_SETTINGS: Final[dict[str, bool]] = {
    f"{FEATURE_PREFERENCE_PREFIX}{name}": default for name, default in FEATURES.items()
}


def feature_setting(name: str) -> str:
    """The preference key that stores one flag's value."""

    return f"{FEATURE_PREFERENCE_PREFIX}{name}"


def feature_flags(database: Any = None) -> dict[str, bool]:
    """Resolve every flag and mirror the effective value back to preferences."""

    flags = dict(FEATURES)
    if database is None:
        return flags
    for name, default in FEATURES.items():
        key = feature_setting(name)
        effective = bool(database.get_bool(key, default))
        flags[name] = effective
        database.set_preference(key, effective)
    return flags


@dataclass(frozen=True, slots=True)
class AppPaths:
    """Concrete directories used by the application."""

    project_root: Path
    data_dir: Path
    database: Path
    logs: Path
    plots: Path
    theme_assets: Path


def paths() -> AppPaths:
    """Return the canonical project-local paths."""

    return AppPaths(
        project_root=PROJECT_ROOT,
        data_dir=DATA_DIR,
        database=DATABASE_PATH,
        logs=LOG_DIR,
        plots=PLOT_DIR,
        theme_assets=THEME_ASSET_DIR,
    )


def ensure_directories() -> AppPaths:
    """Create every directory the application expects, inside the project."""

    layout = paths()
    for directory in (
        layout.data_dir,
        layout.logs,
        layout.plots,
        layout.theme_assets,
        ASSETS_DIR / "icons",
        ASSETS_DIR / "fonts",
    ):
        directory.mkdir(parents=True, exist_ok=True)
    return layout


def uptime_seconds() -> float:
    """Seconds elapsed since the process started."""

    return max(0.0, time.monotonic() - STARTED_AT_MONOTONIC)


def format_duration(total_seconds: float) -> str:
    """Human-friendly duration such as ``2h 14m 05s``."""

    seconds = int(max(0, total_seconds))
    days, seconds = divmod(seconds, 86_400)
    hours, seconds = divmod(seconds, 3_600)
    minutes, seconds = divmod(seconds, 60)
    if days:
        return f"{days}d {hours:02d}h {minutes:02d}m"
    if hours:
        return f"{hours}h {minutes:02d}m {seconds:02d}s"
    if minutes:
        return f"{minutes}m {seconds:02d}s"
    return f"{seconds}s"


def boolish(value: Any, default: bool = False) -> bool:
    """Interpret a stored preference value as a boolean."""

    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on", "enabled"}


def configure_logging(level: int = logging.INFO) -> Path:
    """Configure console plus rotating-file logging and return the log path."""

    layout = ensure_directories()
    log_file = layout.logs / "r-agi.log"

    root = logging.getLogger()
    if getattr(root, "_r_agi_configured", False):
        return log_file

    root.setLevel(level)
    formatter = logging.Formatter(
        fmt="%(asctime)s %(levelname)-8s %(name)-22s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=1_500_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(level)

    console = logging.StreamHandler(stream=sys.stderr)
    console.setFormatter(formatter)
    console.setLevel(max(level, logging.WARNING))

    root.addHandler(file_handler)
    root.addHandler(console)
    root._r_agi_configured = True
    logging.getLogger(__name__).info("%s %s starting", APP_NAME, APP_VERSION)
    return log_file
