"""Static file serving for the bridge HTTP server.

Extracted from server.py; Handler._static and Handler._serve_file delegate
here, passing the active handler so response helpers stay identical.
"""

from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Any

INDEX_FALLBACK = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>agent-bridge</title>
<style>
  body { margin: 0; min-height: 100vh; display: grid; place-items: center;
         font: 14px/1.5 "Segoe UI", system-ui, sans-serif; }
  main { max-width: 40rem; padding: 2rem; }
</style></head>
<body><main>
  <h1>agent-bridge is running</h1>
  <p>The API is live at <code>/api/health</code>. The web client has not been
  placed in the static directory yet.</p>
</main></body></html>
"""


def serve_static(handler: Any, path: str) -> None:
    root = handler.server.static_root
    if path in ("/", "/index.html"):
        index = root / "index.html"
        if not index.is_file():
            handler._send(200, INDEX_FALLBACK.encode("utf-8"), "text/html; charset=utf-8")
            return
        handler._serve_file(index)
        return
    if path.startswith("/static/"):
        relative = path[len("/static/") :]
        if not relative:
            handler._json(404, {"error": "Not found."})
            return
        candidate = (root / relative).resolve()
        if not candidate.is_relative_to(root):
            handler._json(404, {"error": "Not found."})
            return
        if not candidate.is_file():
            handler._json(404, {"error": "Not found."})
            return
        handler._serve_file(candidate)
        return
    handler._json(404, {"error": "Not found."})


def serve_file(handler: Any, candidate: Path) -> None:
    body = candidate.read_bytes()
    content_type, _encoding = mimetypes.guess_type(candidate.name)
    handler._send(200, body, content_type or "application/octet-stream")


__all__ = ["INDEX_FALLBACK", "serve_file", "serve_static"]
