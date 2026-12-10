"""Automatic cloudflared quick-tunnel management for the remote MCP server.

One step starts a loopback remote MCP server plus a quick tunnel, records the
assigned trycloudflare host in the remote settings, and verifies the public
endpoint answers with the OAuth challenge. Nothing here binds a non-loopback
interface: cloudflared owns the public edge.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from typing import Any

from .constants import DEFAULT_REMOTE_PORT

logger = logging.getLogger(__name__)

TUNNEL_URL_PATTERN = re.compile(
    r"https://([a-z0-9][a-z0-9-]*\.trycloudflare\.com)", re.IGNORECASE
)
DEFAULT_CLOUDFLARED = r"C:\Program Files (x86)\cloudflared\cloudflared.exe"
INSTALL_HINT = (
    "cloudflared not found; install with winget install "
    "--id Cloudflare.cloudflared --exact"
)
VERIFY_TIMEOUT_SECONDS = 60
VERIFY_INTERVAL_SECONDS = 3
HOST_TIMEOUT_SECONDS = 60
OUTPUT_BUFFER_LINES = 20


def _normalize_host(raw: str) -> str:
    return str(raw or "").strip().rstrip(".").rstrip("/").lower()


def _probe_once(host: str) -> tuple[bool, str]:
    """Single unauthenticated initialize POST; success is the 401 challenge."""
    url = f"https://{host}/mcp"
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    ).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            response.read()
    except urllib.error.HTTPError as error:
        header = error.headers.get("WWW-Authenticate") or ""
        try:
            error.read()
        except OSError:
            pass
        finally:
            error.close()
        if error.code == 401 and "resource_metadata" in header:
            return True, "ok"
        return False, f"HTTP {error.code}"
    except (urllib.error.URLError, OSError, ValueError) as error:
        return False, str(error)
    return False, "unexpected success without an auth challenge"


def verify_https_challenge(host: str, remote_port: int) -> tuple[bool, str]:
    """Default verifier: retry the public probe for up to 60 seconds."""
    del remote_port  # the public edge always answers on 443
    deadline = time.monotonic() + VERIFY_TIMEOUT_SECONDS
    detail = ""
    while True:
        ok, detail = _probe_once(host)
        if ok:
            return True, detail
        if time.monotonic() + VERIFY_INTERVAL_SECONDS > deadline:
            break
        time.sleep(VERIFY_INTERVAL_SECONDS)
    return False, (
        "HTTPS probe did not observe the OAuth challenge within 60s "
        f"({detail or 'no response'})"
    )


class TunnelManager:
    """Own one cloudflared quick-tunnel process for a loopback MCP port."""

    def __init__(
        self,
        store: Any,
        remote_port: int = DEFAULT_REMOTE_PORT,
        cloudflared_cmd: Any = None,
        verifier: Any = None,
    ) -> None:
        self.store = store
        self.remote_port = int(remote_port)
        self.cloudflared_cmd = cloudflared_cmd
        self.verifier = verifier or verify_https_challenge
        self._lock = threading.RLock()
        self._process: subprocess.Popen[str] | None = None
        self._readers: list[threading.Thread] = []
        self._output: deque[str] = deque(maxlen=OUTPUT_BUFFER_LINES)
        self._state = "off"
        self._host: str | None = None
        self._error: str | None = None
        self._verified = False
        self._host_event = threading.Event()

    # -- public surface -------------------------------------------------------

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self._state == "starting":
                return self._snapshot()
            current = self._process
            if current is not None and current.poll() is None:
                return self._snapshot()
            stale = current if current is not None else None
            self._process = None
            self._state = "starting"
            self._host = None
            self._error = None
            self._verified = False
            self._output.clear()
            self._readers = []
            self._host_event = threading.Event()
        if stale is not None:
            self._terminate(stale)

        executable = self._resolve_executable()
        if executable is None:
            with self._lock:
                self._state = "failed"
                self._error = INSTALL_HINT
            return self.status()

        argv = [*executable, "tunnel", "--url", f"http://127.0.0.1:{self.remote_port}"]
        argv.append("--no-autoupdate")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            process = subprocess.Popen(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                creationflags=creationflags,
            )
        except (OSError, ValueError) as error:
            with self._lock:
                self._state = "failed"
                self._error = f"{INSTALL_HINT} (could not start {executable[0]}: {error})"
            return self.status()

        with self._lock:
            self._process = process
        for stream in (process.stdout, process.stderr):
            reader = threading.Thread(
                target=self._pump,
                args=(stream,),
                daemon=True,
                name="agent-bridge-tunnel-reader",
            )
            self._readers.append(reader)
            reader.start()
        monitor = threading.Thread(
            target=self._monitor,
            args=(process,),
            daemon=True,
            name="agent-bridge-tunnel-monitor",
        )
        monitor.start()

        self._host_event.wait(timeout=HOST_TIMEOUT_SECONDS)
        with self._lock:
            state = self._state
            host = self._host
        if state == "failed":
            return self.status()
        if host is None:
            with self._lock:
                alive = self._process
                self._process = None
                self._state = "failed"
                self._error = (
                    "cloudflared did not announce a tunnel host within 60s"
                )
            if alive is not None:
                self._terminate(alive)
            return self.status()

        verified, detail = self._run_verifier(host)
        with self._lock:
            if self._state == "running" and self._host == host:
                self._verified = bool(verified)
                if not verified:
                    self._error = detail or "HTTPS verification did not complete"
            return self._snapshot()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            process = self._process
            self._process = None
            self._state = "off"
            self._host = None
            self._error = None
            self._verified = False
            self._host_event.set()
        if process is not None:
            self._terminate(process)
        return self.status()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot()

    # -- internals ------------------------------------------------------------

    def _snapshot(self) -> dict[str, Any]:
        host = self._host
        return {
            "state": self._state,
            "url": f"https://{host}/mcp" if host else None,
            "tunnel_host": host,
            "error": self._error,
            "verified": bool(self._verified),
        }

    def _resolve_executable(self) -> list[str] | None:
        explicit = self.cloudflared_cmd
        if isinstance(explicit, (list, tuple)):
            parts = [str(part) for part in explicit if str(part)]
            return parts or None
        if explicit:
            return [str(explicit)]
        from_env = os.environ.get("CLOUDFLARED", "").strip()
        if from_env:
            return [from_env]
        found = shutil.which("cloudflared")
        if found:
            return [found]
        if os.path.isfile(DEFAULT_CLOUDFLARED):
            return [DEFAULT_CLOUDFLARED]
        return None

    def _run_verifier(self, host: str) -> tuple[bool, str]:
        try:
            ok, detail = self.verifier(host, self.remote_port)
        except Exception as error:  # noqa: BLE001 - verification never raises
            logger.debug("tunnel verifier raised: %s", error)
            return False, f"verification failed: {error}"
        return bool(ok), str(detail or "")

    def _pump(self, stream: Any) -> None:
        if stream is None:
            return
        try:
            for line in stream:
                self._consume_line(line)
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def _consume_line(self, line: str) -> None:
        text = str(line).strip()
        if not text:
            return
        with self._lock:
            self._output.append(text)
            if self._state != "starting" or self._host is not None:
                return
            match = TUNNEL_URL_PATTERN.search(text)
            if match is None:
                return
            host = _normalize_host(match.group(1))
            if not host:
                return
            self._host = host
            self._state = "running"
        try:
            self.store.set_remote_settings(tunnel_host=host, enabled=True)
        except Exception:  # noqa: BLE001 - keep the tunnel even if persistence fails
            logger.exception("failed to persist the tunnel host")
        self._host_event.set()

    def _monitor(self, process: subprocess.Popen[str]) -> None:
        try:
            code = process.wait()
        except OSError:
            code = -1
        with self._lock:
            if self._process is not process:
                return
            previous = self._state
            if previous not in ("starting", "running"):
                return
            self._state = "failed"
            self._host = None
            if previous == "starting":
                tail = " | ".join(self._output)
                self._error = (
                    "cloudflared exited before announcing a tunnel host"
                    + (f": {tail}" if tail else f" (exit code {code})")
                )
            else:
                self._error = f"cloudflared exited with code {code}"
            self._host_event.set()

    @staticmethod
    def _terminate_tree(pid: Any, process: subprocess.Popen[str]) -> None:
        if os.name == "nt" and pid and isinstance(process, subprocess.Popen):
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    timeout=10,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            except Exception:  # noqa: BLE001 - fall back to plain termination
                logger.warning("taskkill failed for tunnel pid %s", pid, exc_info=True)
            else:
                try:
                    process.wait(timeout=5)
                    return
                except Exception:  # noqa: BLE001 - fall through to terminate
                    pass
        try:
            if process.poll() is None:
                process.terminate()
        except OSError:
            return
        try:
            process.wait(timeout=5)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            process.kill()
        except OSError:
            return
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass

    @classmethod
    def _terminate(cls, process: subprocess.Popen[str]) -> None:
        cls._terminate_tree(getattr(process, "pid", None), process)
        for stream in (
            getattr(process, "stdout", None),
            getattr(process, "stderr", None),
        ):
            if stream is not None:
                try:
                    stream.close()
                except Exception:  # noqa: BLE001 - closing pipes is best effort
                    pass


__all__ = ["TunnelManager", "verify_https_challenge"]
