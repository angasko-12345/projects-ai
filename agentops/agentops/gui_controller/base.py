"""AgentOpsController: config, repository-root resolution and the one-operation lifecycle."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from ..config import AppConfig
from .. import gui_controller as _ns

EventCallback = Callable[[dict[str, object]], None]

# Display labels for the winning config source. The keys are the ``source``
# values ``config.resolve_config_source`` returns; the labels are the exact
# words the Settings surface shows.
_CONFIG_KIND_LABELS = {
    "flag": "Explicit",
    "repo": "Repo",
    "user": "User",
    "bundled": "Bundled",
}


class ControllerBase:
    """Config, repository-root resolution and the one-operation lifecycle.

    Configuration resolution mirrors the CLI exactly, through
    ``config.resolve_config_source``: an explicit file wins, then
    ``<target repo>/.agentops/config.yaml``, then the per-user config, then
    the bundled defaults. This class is the thin controller-side wrapper
    around that machinery: it remembers the GUI's target repository,
    caches the parsed config for the current (explicit file, target, source
    file) triple, and records the winning source plus any load error so the
    GUI can show both. A malformed explicit or repo file is never silently
    replaced by the bundled defaults: the error is stored and re-raised.
    """

    def _load_config(self, directory: str | Path | None = None) -> AppConfig:
        if self.config is not None:
            return self.config
        target = Path(directory) if directory is not None else self._target_directory
        with self._config_lock:
            source = _ns.resolve_config_source(self.config_path, target)
            self._config_source = source
            key = self._config_cache_key(source, target)
            if self._resolved_config is not None and self._resolved_key == key:
                self._config_error = None
                return self._resolved_config
            try:
                config = _ns.load_config(source.path)
            except Exception as error:
                message = f"Invalid configuration ({source.describe()}): {error}"
                self._config_error = message
                self._resolved_config = None
                self._resolved_key = None
                raise ValueError(message) from error
            self._config_error = None
            self._resolved_config = config
            self._resolved_key = key
            return config

    def _config_cache_key(self, source: object, target: Path | None) -> tuple[object, ...]:
        path = getattr(source, "path", None)
        stamp: tuple[int, int] | None = None
        if path is not None:
            try:
                stat = Path(path).stat()
                stamp = (stat.st_mtime_ns, stat.st_size)
            except OSError:
                stamp = None
        return (
            str(self.config_path) if self.config_path is not None else None,
            str(target) if target is not None else None,
            str(path) if path is not None else None,
            stamp,
        )

    def _invalidate_config(self) -> None:
        self._resolved_config = None
        self._resolved_key = None
        self._config_error = None
        self._config_source = None

    def config_info(self, directory: str | Path | None = None) -> dict[str, object]:
        """The active configuration source for display, plus any load error.

        Never raises for a malformed file: the error is reported in the
        returned ``error`` field (and kept as controller state) so the GUI
        can show it. ``kind`` is one of Explicit, Repo, User, Bundled.
        """
        target = Path(directory) if directory is not None else self._target_directory
        if self.config is not None:
            return {
                "source": "flag" if self.config_path is not None else "bundled",
                "kind": "Explicit" if self.config_path is not None else "Bundled",
                "path": self.config_path.as_posix() if self.config_path else None,
                "error": None,
                "repository": target.as_posix() if target is not None else None,
            }
        try:
            self._load_config(target)
        except Exception:
            pass  # The error is recorded on the controller; report it below.
        source = self._config_source
        source_name = getattr(source, "source", "bundled")
        path = getattr(source, "path", None)
        return {
            "source": source_name,
            "kind": _CONFIG_KIND_LABELS.get(str(source_name), str(source_name)),
            "path": Path(path).as_posix() if path is not None else None,
            "error": self._config_error,
            "repository": target.as_posix() if target is not None else None,
        }

    def set_target_directory(self, directory: str | Path | None) -> dict[str, object]:
        """Point the controller at a new target repository and re-resolve.

        Called by the GUI shell whenever its repository selection changes,
        so reads and runs started afterwards use the new repository's
        configuration immediately instead of a startup snapshot. Returns the
        fresh :meth:`config_info`; a malformed repo config is reported
        there, never raised and never silently replaced by the defaults.
        """
        cleaned = str(directory or "").strip()
        with self._config_lock:
            self._target_directory = Path(cleaned) if cleaned else None
            self._invalidate_config()
            return self.config_info(self._target_directory)

    def set_explicit_config(self, config_path: str | Path | None) -> dict[str, object]:
        """Set (or clear) the explicit config file and re-resolve.

        An explicit file still wins over the target repository's config.
        Clearing it (``None``) returns resolution to the repo, user, then
        bundled precedence for the current target. An injected ``config``
        is cleared so file resolution takes over.
        """
        with self._config_lock:
            self.config_path = Path(config_path) if config_path else None
            self.config = None
            self._invalidate_config()
            return self.config_info()

    def _operation_root(self, directory: str | Path) -> Path:
        # Cache git-root lookups: the GUI resolves this on every poll, and
        # each miss spawns a git process.  Roots essentially never move
        # within a controller's lifetime; failures are NOT cached.  The
        # lock makes the miss path single-flight so concurrent pollers do
        # not each spawn git for the same key.
        key = str(directory)
        with self._root_cache_lock:
            cached = self._root_cache.get(key)
            if cached is not None:
                return Path(cached)
            try:
                root = _ns.GitWorktreeManager().repository_root(directory)
            except _ns.GitError:
                return Path(directory)
            self._root_cache[key] = str(root)
            return root

    def _state_path(self, directory: str | Path) -> Path:
        if self.state_path is not None:
            return self.state_path
        return self._operation_root(directory) / ".agentops" / "state.sqlite"

    def _artifact_root(self, directory: str | Path) -> Path:
        return self._state_path(directory).parent / "artifacts"

    def cancel(self) -> None:
        """Request cancellation of the current operation, if one exists."""
        self._cancel_event.set()

    @property
    def operation_thread(self) -> threading.Thread | None:
        """The worker thread of the current/last operation, if any."""
        return self._operation_thread

    def join_operation(self, timeout: float | None = None) -> bool:
        """Join the current operation worker within ``timeout``.

        Returns True when there is no live worker (none started, already
        finished, or the caller is the worker itself).  The reference is
        kept after ``_end_operation`` so a late close-time join still finds
        the worker; ``_begin_operation`` resets it for the next operation.
        """
        thread = self._operation_thread
        if thread is None or thread is threading.current_thread():
            return True
        thread.join(timeout)
        return not thread.is_alive()

    def _begin_operation(self) -> threading.Event:
        with self._operation_lock:
            if self._active:
                raise RuntimeError("An AgentOps operation is already running.")
            self._active = True
            self._operation_thread = None
            # Fresh identity per operation: _end_operation's identity check
            # must reject a stale worker's event once a newer operation runs.
            self._cancel_event = threading.Event()
            return self._cancel_event

    def _end_operation(self, event: threading.Event) -> None:
        if event is self._cancel_event:
            with self._operation_lock:
                self._active = False
