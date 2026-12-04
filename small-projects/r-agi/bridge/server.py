"""The local HTTP bridge.

Loopback only. Every API call needs the per-run token (header or session cookie
set when the served page was fetched), and every mutating call is refused when it
arrives with a foreign ``Origin``. Static files are resolved strictly inside the
built client directory.

The server is a presentation adapter: it validates a request, calls
:class:`bridge.core_api.Core`, and serialises the result. It owns no answer logic.
"""

from __future__ import annotations

import hmac
import json
import logging
import mimetypes
import secrets
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import config
from bridge.core_api import MAX_UPLOAD_BYTES, ApiError, Core, decode_upload

logger = logging.getLogger(__name__)

TOKEN_HEADER = "X-R-AGI-Token"
COOKIE_NAME = "ragi_session"
STATIC_ROOT = config.PROJECT_ROOT / "web" / "dist"
MAX_BODY_BYTES = MAX_UPLOAD_BYTES + 2 * 1024 * 1024

INDEX_FALLBACK = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>R-AGI — web client not built</title>
<style>
  :root { color-scheme: light dark; }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center;
         background: #0B0B0A; color: #ECEAE6;
         font: 14px/1.5 "Segoe UI", system-ui, sans-serif; }
  main { max-width: 46rem; padding: 2.5rem; border: 1px solid #262624;
         border-radius: 10px; background: #141413; }
  h1 { font-size: 1.15rem; font-weight: 600; margin: 0 0 .75rem; }
  p { margin: 0 0 .75rem; color: #A9A6A0; }
  code { font-family: "Cascadia Code", Consolas, monospace; color: #ECEAE6; }
  pre { margin: 0; padding: .75rem 1rem; background: #0E0E0D;
        border: 1px solid #262624; border-radius: 6px; overflow-x: auto; }
</style></head>
<body><main>
  <h1>The web client has not been built yet</h1>
  <p>The bridge is running and the API is live, but <code>web/dist</code> is empty.</p>
  <p>Build it once, then reload this page:</p>
  <pre>cd web
bun install
bun run build</pre>
  <p style="margin-top:.75rem">For development, <code>bun run dev</code> serves the client
  and proxies <code>/api</code> to this bridge.</p>
</main></body></html>
"""


class BridgeHTTPServer(ThreadingHTTPServer):
    """A threading server carrying the core, the static root and the token."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        handler: type[BaseHTTPRequestHandler],
        *,
        core: Core,
        static_root: Path,
        token: str,
    ) -> None:
        super().__init__(address, handler)
        self.core = core
        self.static_root = Path(static_root)
        self.token = token


class Handler(BaseHTTPRequestHandler):
    server_version = "RAGI/1.0"
    server: BridgeHTTPServer

    # -- verbs -------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler contract
        self._route("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._route("POST")

    def do_PATCH(self) -> None:  # noqa: N802
        self._route("PATCH")

    def do_DELETE(self) -> None:  # noqa: N802
        self._route("DELETE")

    def do_OPTIONS(self) -> None:  # noqa: N802 - no CORS is granted, ever.
        self._send(HTTPStatus.METHOD_NOT_ALLOWED, b"", "text/plain")

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        logger.debug("bridge %s - %s", self.address_string(), format % args)

    # -- dispatch ----------------------------------------------------------
    def _route(self, method: str) -> None:
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)

        if path.startswith("/api/"):
            if not self._authorised():
                self._json(HTTPStatus.UNAUTHORIZED, {"error": "Missing or wrong bridge token."})
                return
            if method != "GET" and not self._same_origin():
                self._json(HTTPStatus.FORBIDDEN, {"error": "Cross-origin requests are refused."})
                return
            if path.startswith("/api/files/plots/") and method == "GET":
                self._plot(path.rsplit("/", 1)[-1])
                return
            if path == "/api/chat/stream" and method == "POST":
                self._stream_chat()
                return
            try:
                payload = self._read_json() if method in {"POST", "PATCH"} else {}
                query = {key: values[-1] for key, values in parse_qs(parsed.query).items()}
                status, body = self._api(method, path, payload, query)
            except ApiError as exc:
                self._json(exc.status, {"error": exc.message})
                return
            except Exception:  # noqa: BLE001 - report, never kill the server
                logger.exception("bridge route failed: %s %s", method, path)
                self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "The bridge failed to handle that request."})
                return
            self._json(status, body)
            return

        if method != "GET":
            self._send(HTTPStatus.METHOD_NOT_ALLOWED, b"", "text/plain")
            return
        self._static(path)

    # -- auth --------------------------------------------------------------
    def _authorised(self) -> bool:
        supplied = self.headers.get(TOKEN_HEADER, "") or _cookie(self.headers.get("Cookie", ""), COOKIE_NAME)
        return bool(supplied) and hmac.compare_digest(supplied, self.server.token)

    def _same_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        host = self.headers.get("Host", "")
        return bool(host) and origin.rstrip("/") == f"http://{host}"

    # -- API ---------------------------------------------------------------
    def _api(
        self,
        method: str,
        path: str,
        payload: dict[str, object],
        query: dict[str, str],
    ) -> tuple[int, object]:
        core = self.server.core
        parts = [part for part in path.strip("/").split("/") if part]
        # parts[0] == "api"
        head = parts[1:]

        if head == ["session"] and method == "GET":
            return HTTPStatus.OK, {"token": self.server.token}
        if head == ["health"] and method == "GET":
            return HTTPStatus.OK, {"ok": True, "app": config.APP_NAME, "version": config.APP_VERSION}
        if head == ["bootstrap"] and method == "GET":
            return HTTPStatus.OK, core.bootstrap()

        if head == ["conversations"] and method == "GET":
            return HTTPStatus.OK, {"conversations": core.conversations()}
        if head == ["conversations"] and method == "POST":
            return HTTPStatus.CREATED, core.create_conversation(str(payload.get("title") or ""))
        if len(head) == 2 and head[0] == "conversations":
            conversation_id = head[1]
            if method == "GET":
                return HTTPStatus.OK, core.conversation_detail(conversation_id)
            if method == "PATCH":
                return HTTPStatus.OK, core.rename_conversation(conversation_id, str(payload.get("title") or ""))
            if method == "DELETE":
                return HTTPStatus.OK, core.delete_conversation(conversation_id)
        if len(head) == 3 and head[0] == "conversations" and head[2] == "messages" and method == "GET":
            return HTTPStatus.OK, core.conversation_detail(head[1])

        if head == ["chat"] and method == "POST":
            return HTTPStatus.OK, core.chat(str(payload.get("conversation_id") or ""), str(payload.get("message") or ""))
        if head == ["chat", "speak"] and method == "POST":
            return HTTPStatus.OK, core.speak(str(payload.get("text") or ""))
        if head == ["chat", "stop"] and method == "POST":
            return HTTPStatus.OK, core.stop_speaking()

        if head == ["documents"] and method == "GET":
            return HTTPStatus.OK, {"documents": core.documents()}
        if head == ["documents", "import"] and method == "POST":
            name, data = decode_upload(payload)
            return HTTPStatus.CREATED, core.import_document(name, data)
        if len(head) == 2 and head[0] == "documents" and method == "DELETE":
            return HTTPStatus.OK, core.delete_document(_int(head[1]))
        if len(head) == 3 and head[0] == "documents":
            document_id = _int(head[1])
            if head[2] == "activate" and method == "POST":
                return HTTPStatus.OK, core.activate_document(str(payload.get("conversation_id") or ""), document_id)
            if head[2] == "search" and method == "POST":
                return HTTPStatus.OK, core.search_document(document_id, str(payload.get("query") or ""))
            if head[2] == "summarize" and method == "POST":
                return HTTPStatus.OK, core.summarize_document(document_id, _int(payload.get("sentences") or 5))
            if head[2] == "text" and method == "GET":
                return HTTPStatus.OK, core.document_text(document_id)

        if head == ["knowledge"] and method == "GET":
            return HTTPStatus.OK, core.knowledge_summary()
        if head == ["knowledge", "packs"] and method == "GET":
            return HTTPStatus.OK, core.knowledge_packs()
        if head == ["knowledge", "packs", "import"] and method == "POST":
            name, data = decode_upload(payload)
            return HTTPStatus.CREATED, core.import_pack_bytes(name, data)
        if head == ["knowledge", "packs"] and method == "PATCH":
            return HTTPStatus.OK, core.set_pack_enabled(str(payload.get("path") or ""), bool(payload.get("enabled")))
        if head == ["knowledge", "packs"] and method == "DELETE":
            return HTTPStatus.OK, core.delete_pack(str(payload.get("path") or ""))
        if head == ["knowledge", "overrides"] and method == "GET":
            return HTTPStatus.OK, core.knowledge_overrides()
        if head == ["knowledge", "overrides"] and method == "POST":
            return HTTPStatus.OK, core.save_override(
                str(payload.get("entry_key") or ""),
                str(payload.get("title") or ""),
                str(payload.get("body") or ""),
                str(payload.get("source") or "user"),
            )
        if head == ["knowledge", "traverse"] and method == "GET":
            return HTTPStatus.OK, core.knowledge_traverse(query.get("key", ""), _int(query.get("depth", 2)))
        if len(head) == 3 and head[0] == "knowledge" and head[1] == "topic" and method == "GET":
            return HTTPStatus.OK, core.knowledge_topic(head[2])
        if len(head) == 3 and head[0] == "knowledge" and head[1] == "overrides" and method == "DELETE":
            return HTTPStatus.OK, core.delete_override(head[2])

        if head == ["code", "analyze"] and method == "POST":
            return HTTPStatus.OK, core.analyze_code(str(payload.get("module") or ""))
        if head == ["code", "impact"] and method == "POST":
            return HTTPStatus.OK, core.code_impact(str(payload.get("module") or ""))
        if head == ["code", "proposals"] and method == "POST":
            module = payload.get("module")
            return HTTPStatus.OK, core.code_proposals(str(module) if module else None)
        if head == ["code", "save"] and method == "POST":
            return HTTPStatus.OK, core.save_code_report()

        if head == ["diagnostics"] and method == "GET":
            return HTTPStatus.OK, core.diagnostics()

        if head == ["settings"] and method == "GET":
            return HTTPStatus.OK, {"settings": core.settings()}
        if head == ["settings"] and method == "PATCH":
            return HTTPStatus.OK, core.update_settings(payload)
        if head == ["settings", "action"] and method == "POST":
            return HTTPStatus.OK, core.data_action(str(payload.get("action") or ""))

        if head == ["memory"] and method == "GET":
            return HTTPStatus.OK, {"memories": core.memories()}
        if len(head) == 2 and head[0] == "memory" and method == "DELETE":
            return HTTPStatus.OK, core.delete_memory(_int(head[1]))

        raise ApiError(HTTPStatus.NOT_FOUND, "No such endpoint.")

    def _stream_chat(self) -> None:
        """Server-sent events for one turn.

        Two events, because two things are true: the turn started, and the turn
        finished with this reply. There is no fabricated stage feed in between.
        """

        try:
            payload = self._read_json()
        except ApiError as exc:
            self._json(exc.status, {"error": exc.message})
            return
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self._event({"stage": "started"})
            result = self.server.core.chat(
                str(payload.get("conversation_id") or ""),
                str(payload.get("message") or ""),
            )
            self._event({"stage": "reply", "result": result})
        except ApiError as exc:
            self._event({"stage": "error", "error": exc.message, "status": exc.status})
        except Exception:  # noqa: BLE001
            logger.exception("chat stream failed")
            self._event({"stage": "error", "error": "The bridge failed to answer that turn."})
        finally:
            self.close_connection = True

    # -- bodies ------------------------------------------------------------
    def _read_json(self) -> dict[str, object]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError as exc:
            raise ApiError(400, "Bad Content-Length.") from exc
        if length > MAX_BODY_BYTES:
            raise ApiError(413, "That request is too large.")
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(400, "The request body is not valid JSON.") from exc
        if not isinstance(parsed, dict):
            raise ApiError(400, "The request body must be a JSON object.")
        return parsed

    def _event(self, payload: dict[str, object]) -> None:
        line = json.dumps(payload, ensure_ascii=False, default=str)
        self.wfile.write(f"data: {line}\n\n".encode())
        self.wfile.flush()

    # -- responses ---------------------------------------------------------
    def _json(self, status: int, payload: object) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(int(status))
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if content_type.startswith("text/html"):
            self.send_header(
                "Set-Cookie",
                f"{COOKIE_NAME}={self.server.token}; Path=/; HttpOnly; SameSite=Strict",
            )
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    # -- static ------------------------------------------------------------
    def _static(self, path: str) -> None:
        root = self.server.static_root.resolve()
        if not path or path == "/":
            self._index(root)
            return
        if path.startswith("/api/"):
            self._json(HTTPStatus.NOT_FOUND, {"error": "No such endpoint."})
            return
        candidate = (root / path.lstrip("/")).resolve()
        if not candidate.is_relative_to(root):
            self._json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
            return
        if candidate.is_dir():
            self._index(root)
            return
        if not candidate.is_file():
            # The client is a single page; unknown paths without an extension are
            # its routes, not files.
            if "." not in Path(path).name:
                self._index(root)
                return
            self._json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
            return
        body = candidate.read_bytes()
        content_type, _encoding = mimetypes.guess_type(candidate.name)
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.send_header(
            "Cache-Control",
            "public, max-age=31536000, immutable" if path.startswith("/assets/") else "no-store",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        if content_type and content_type.startswith("text/html"):
            self.send_header(
                "Set-Cookie",
                f"{COOKIE_NAME}={self.server.token}; Path=/; HttpOnly; SameSite=Strict",
            )
        self.end_headers()
        self.wfile.write(body)

    def _index(self, root: Path) -> None:
        index = root / "index.html"
        if not index.is_file():
            self._send(HTTPStatus.OK, INDEX_FALLBACK.encode("utf-8"), "text/html; charset=utf-8")
            return
        self._send(HTTPStatus.OK, index.read_bytes(), "text/html; charset=utf-8")

    def _plot(self, name: str) -> None:
        try:
            path = self.server.core.plot_path(name)
        except ApiError as exc:
            self._json(exc.status, {"error": exc.message})
            return
        body = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def _cookie(header: str, name: str) -> str:
    for chunk in header.split(";"):
        key, _, value = chunk.strip().partition("=")
        if key == name:
            return value
    return ""


def _int(value: object) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError) as exc:
        raise ApiError(400, "Expected a number.") from exc


def run(
    *,
    port: int = 0,
    open_browser: bool = True,
    static_root: Path | None = None,
) -> int:
    """Start the bridge and block until interrupted."""

    core = Core()
    token = secrets.token_urlsafe(32)
    server = BridgeHTTPServer(
        ("127.0.0.1", int(port)),
        Handler,
        core=core,
        static_root=Path(static_root or STATIC_ROOT),
        token=token,
    )
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"R-AGI web client: {url}")
    print("Press Ctrl+C to stop the bridge.")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nBridge stopped.")
    finally:
        server.server_close()
        core.close()
    return 0


__all__ = ["BridgeHTTPServer", "Handler", "run", "STATIC_ROOT", "TOKEN_HEADER"]
