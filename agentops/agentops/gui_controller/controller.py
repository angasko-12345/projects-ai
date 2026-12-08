"""The composed AgentOpsController dataclass.

Behaviour lives in the per-concern mixins; this class only declares the
dataclass fields and composes them, so ``AgentOpsController(...)``, its
``__init__`` signature, repr and equality are what they were in the single
``gui_controller.py`` module.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path

from ..config import AppConfig, ConfigSource
from .agents import AgentsMixin
from .base import ControllerBase
from .records import RecordsMixin
from .tasks import TasksMixin
from .verification import VerificationMixin
from .workflows import WorkflowsMixin
from .worktrees import WorktreesMixin


@dataclass
class AgentOpsController(
    AgentsMixin,
    WorkflowsMixin,
    TasksMixin,
    VerificationMixin,
    RecordsMixin,
    WorktreesMixin,
    ControllerBase,
):
    """Lifecycle and discovery facade for one AgentOps configuration."""

    config_path: Path | None = None
    state_path: Path | None = None
    config: AppConfig | None = None
    _cancel_event: threading.Event = field(default_factory=threading.Event, init=False, repr=False)
    _operation_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _active: bool = field(default=False, init=False, repr=False)
    _operation_thread: threading.Thread | None = field(default=None, init=False, repr=False)
    _root_cache: dict[str, str] = field(default_factory=dict, init=False, repr=False)
    _root_cache_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    # Config resolution state (base.ControllerBase). The target directory is
    # the GUI's currently selected repository; changing it re-resolves the
    # configuration through the same machinery the CLI uses.
    _target_directory: Path | None = field(default=None, init=False, repr=False)
    _config_source: ConfigSource | None = field(default=None, init=False, repr=False)
    _config_error: str | None = field(default=None, init=False, repr=False)
    _resolved_config: AppConfig | None = field(default=None, init=False, repr=False)
    _resolved_key: tuple[object, ...] | None = field(default=None, init=False, repr=False)
    _config_lock: threading.RLock = field(default_factory=threading.RLock, init=False, repr=False)
    # Cached StateStores, one per database path, checked out per read (see
    # ControllerBase._state_checkout). The connection is closed on check-in
    # and reopened cheaply on the next checkout, so no file handle stays
    # open between reads while the one-time setup (directory, write probe,
    # migrations) runs only at first open for a path.
    _state_stores: dict[str, object] = field(default_factory=dict, init=False, repr=False)
    _state_holders: dict[int, int] = field(default_factory=dict, init=False, repr=False)
    _state_use_lock: threading.RLock = field(
        default_factory=threading.RLock, init=False, repr=False
    )
    # Cached AgentRegistry instances keyed by resolved-config identity, so
    # repeated profile/detect reads reuse one probe round instead of
    # spawning a version/health probe per configured agent on every read.
    _registries: dict[tuple[object, ...], object] = field(
        default_factory=dict, init=False, repr=False
    )
    _registry_lock: threading.RLock = field(default_factory=threading.RLock, init=False, repr=False)
