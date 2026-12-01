"""System diagnostics from local sources only.

psutil supplies CPU, memory and disk figures. Optional packages are reported by
availability rather than imported eagerly, so missing extras never break the
diagnostics screen.
"""

from __future__ import annotations

import importlib.util
import os
import platform
import sys
import threading
from dataclasses import dataclass, field
from datetime import datetime

import config

try:  # psutil is a core dependency, but degrade gracefully if it is absent.
    import psutil
except ImportError:  # pragma: no cover - exercised only on broken installs
    psutil = None  # type: ignore[assignment]


@dataclass(frozen=True, slots=True)
class Metric:
    """A single live metric."""

    label: str
    value: str
    detail: str = ""
    percent: float | None = None
    level: str = "accent"


@dataclass(frozen=True, slots=True)
class Snapshot:
    """Everything the diagnostics page needs at one instant."""

    cpu: Metric
    memory: Metric
    disk: Metric
    system_rows: list[tuple[str, str]] = field(default_factory=list)
    runtime_rows: list[tuple[str, str]] = field(default_factory=list)
    process_rows: list[tuple[str, str]] = field(default_factory=list)
    captured_at: str = ""
    available: bool = True


class Diagnostics:
    """Collects a snapshot of local system state."""

    def __init__(self) -> None:
        self._process = None
        if psutil is not None:
            try:
                self._process = psutil.Process(os.getpid())
                # Prime the non-blocking CPU counter so the first reading is meaningful.
                psutil.cpu_percent(interval=None)
                self._process.cpu_percent(interval=None)
            except (psutil.Error, AttributeError):  # pragma: no cover - defensive
                self._process = None

    # -- public -----------------------------------------------------------
    def snapshot(self, db_stats: dict[str, int] | None = None) -> Snapshot:
        captured = datetime.now().strftime("%H:%M:%S")
        if psutil is None:
            unavailable = Metric("unavailable", "—", "psutil is not installed")
            return Snapshot(
                cpu=unavailable,
                memory=unavailable,
                disk=unavailable,
                runtime_rows=self._runtime_rows(db_stats),
                captured_at=captured,
                available=False,
            )

        cpu_metric = self._cpu_metric()
        memory_metric = self._memory_metric()
        disk_metric = self._disk_metric()
        return Snapshot(
            cpu=cpu_metric,
            memory=memory_metric,
            disk=disk_metric,
            system_rows=self._system_rows(),
            runtime_rows=self._runtime_rows(db_stats),
            process_rows=self._process_rows(),
            captured_at=captured,
            available=True,
        )

    def summary_text(self, db_stats: dict[str, int] | None = None) -> str:
        """Plain-text diagnostics block suitable for chat."""

        snapshot = self.snapshot(db_stats)
        lines = [
            "**System diagnostics**",
            "",
            f"- CPU: {snapshot.cpu.value} — {snapshot.cpu.detail}",
            f"- Memory: {snapshot.memory.value} — {snapshot.memory.detail}",
            f"- Disk: {snapshot.disk.value} — {snapshot.disk.detail}",
            f"- Uptime: {config.format_duration(config.uptime_seconds())}",
            f"- Python: {platform.python_version()}",
            f"- Operating system: {platform.system()} {platform.release()} ({platform.machine()})",
            f"- Conversations: {(db_stats or {}).get('conversations', 0)} · "
            f"messages: {(db_stats or {}).get('messages', 0)} · "
            f"memories: {(db_stats or {}).get('memories', 0)}",
        ]
        return "\n".join(lines)

    # -- metrics ----------------------------------------------------------
    def _cpu_metric(self) -> Metric:
        assert psutil is not None
        percent = float(psutil.cpu_percent(interval=None))
        cores = psutil.cpu_count(logical=True) or 1
        physical = psutil.cpu_count(logical=False) or cores
        detail = f"{physical} physical / {cores} logical cores"
        try:
            frequency = psutil.cpu_freq()
            if frequency and frequency.max:
                detail += f" · up to {frequency.max / 1000:.1f} GHz"
        except (AttributeError, OSError):  # pragma: no cover - platform-specific
            pass
        return Metric("CPU", f"{percent:.0f}%", detail, percent, _level(percent))

    def _memory_metric(self) -> Metric:
        assert psutil is not None
        memory = psutil.virtual_memory()
        used = memory.total - memory.available
        detail = f"{format_bytes(used)} of {format_bytes(memory.total)} used"
        return Metric("Memory", f"{memory.percent:.0f}%", detail, memory.percent, _level(memory.percent))

    def _disk_metric(self) -> Metric:
        assert psutil is not None
        try:
            usage = psutil.disk_usage(str(config.PROJECT_ROOT))
        except OSError:  # pragma: no cover - unusual mounts
            return Metric("Disk", "—", "unavailable", None, "warning")
        detail = f"{format_bytes(usage.used)} of {format_bytes(usage.total)} on this drive"
        return Metric("Disk", f"{usage.percent:.0f}%", detail, usage.percent, _level(usage.percent))

    # -- rows -------------------------------------------------------------
    @staticmethod
    def _system_rows() -> list[tuple[str, str]]:
        rows = [
            ("Operating system", f"{platform.system()} {platform.release()}"),
            ("Version", platform.version()[:90]),
            ("Machine", platform.machine()),
            ("Processor", (platform.processor() or "unknown")[:90]),
            ("Python", f"{platform.python_version()} ({platform.python_implementation()})"),
            ("Executable", sys.executable),
            ("PySide6", _package_version("PySide6")),
            ("App version", f"{config.APP_NAME} {config.APP_VERSION} ({config.APP_BUILD})"),
            ("Data directory", str(config.DATA_DIR)),
        ]
        return rows

    def _runtime_rows(self, db_stats: dict[str, int] | None) -> list[tuple[str, str]]:
        stats = db_stats or {}
        rows = [
            ("Application uptime", config.format_duration(config.uptime_seconds())),
            ("Started (UTC)", config.STARTED_AT_UTC.strftime("%Y-%m-%d %H:%M:%S")),
            ("Conversations", str(stats.get("conversations", 0))),
            ("Messages", str(stats.get("messages", 0))),
            ("Saved memories", str(stats.get("memories", 0))),
            ("Documents", str(stats.get("documents", 0))),
            ("Database size", format_bytes(int(stats.get("database_bytes", 0)))),
            ("Threads", str(threading.active_count())),
        ]
        return rows

    def _process_rows(self) -> list[tuple[str, str]]:
        assert psutil is not None
        if self._process is None:
            return [("Process", "unavailable")]
        try:
            with self._process.oneshot():
                rss = self._process.memory_info().rss
                cpu = self._process.cpu_percent(interval=None)
                threads = self._process.num_threads()
                created = datetime.fromtimestamp(self._process.create_time()).strftime(
                    "%Y-%m-%d %H:%M:%S"
                )
            return [
                ("Process ID", str(os.getpid())),
                ("Resident memory", format_bytes(rss)),
                ("Process CPU", f"{cpu:.1f}%"),
                ("Threads", str(threads)),
                ("Process started", created),
            ]
        except (psutil.Error, OSError):  # pragma: no cover - process race
            return [("Process", "unavailable")]


def _package_version(module_name: str) -> str:
    try:
        module = __import__(module_name)
        return str(getattr(module, "__version__", "installed"))
    except Exception:  # noqa: BLE001 - reporting only
        return "not installed"


def module_available(module_name: str) -> bool:
    """Whether an optional module can be imported, without importing it."""

    try:
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def format_bytes(count: int | float) -> str:
    """Format a byte count using binary units."""

    value = float(max(0, count))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def _level(percent: float) -> str:
    if percent >= 88:
        return "error"
    if percent >= 68:
        return "warning"
    return "accent"


__all__ = [
    "Diagnostics",
    "Snapshot",
    "Metric",
    "format_bytes",
    "module_available",
]
