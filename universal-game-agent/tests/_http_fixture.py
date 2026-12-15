"""Local HTTP server fixture for tests serving vendored web-game mirrors."""

from __future__ import annotations

import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


class LocalWebServer:
    """Serve ``root`` over http://127.0.0.1 on an ephemeral port."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        handler = partial(_QuietHandler, directory=str(self.root))
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._closed = False
        self._thread.start()

    @property
    def url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()

    def __enter__(self) -> LocalWebServer:
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()
