"""The local HTTP bridge.

Loopback only. Every request must be addressed to the bridge's own loopback host
and port, every API call needs the per-run token (header or session cookie set
when the served page was fetched), and a request carrying any foreign ``Origin``
is refused. Static files are resolved strictly inside the built client directory.

The Host check comes first. Without it, DNS rebinding lets an attacker point a
hostname they control at 127.0.0.1; the browser then treats the request as
same-origin, sends the existing cookie, and the Origin/Host comparison agrees with
itself. Validating the two headers independently, against the port the server is
actually listening on, is what closes that hole.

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
#: A file travels base64-encoded inside a JSON body: four characters for every
#: three bytes, plus the JSON envelope. Deriving the body cap from the advertised
#: file limit keeps a file at that limit from being refused as "too large" before
#: the reader ever sees it. The extra megabyte covers the envelope and the name.
MAX_BODY_BYTES = 4 * ((MAX_UPLOAD_BYTES + 2) // 3) + 1024 * 1024

#: The only host names the bridge answers to. Loopback aliases are listed
#: explicitly: a suffix match would accept ``localhost.evil.test``, and a string
#: prefix match would accept ``127.0.0.1.nip.io``.
LOOPBACK_HOSTNAMES: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
    "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)

SECURITY_HEADERS: tuple[tuple[str, str], ...] = (
    ("Content-Security-Policy", CSP),
    ("X-Frame-Options", "DENY"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()"),
)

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
        # Keep the query string: paged document previews select a page with it.
        routed = f"{path}?{parsed.query}" if parsed.query else path

        # The Host header is checked before the token, before routing and before
        # any cookie is issued. A request for another host name is never served,
        # even when the attacker controls DNS and the browser believes it is
        # talking to this origin (DNS rebinding).
        if not self._approved_host():
            self._json(
                HTTPStatus.FORBIDDEN,
                {"error": "The bridge only answers requests addressed to its loopback host."},
            )
            return
        if not self._approved_origin():
            self._json(HTTPStatus.FORBIDDEN, {"error": "Cross-origin requests are refused."})
            return

        if path.startswith("/api/"):
            if not self._authorised():
                self._json(HTTPStatus.UNAUTHORIZED, {"error": "Missing or wrong bridge token."})
                return
            if path.startswith("/api/files/plots/") and method == "GET":
                self._plot(path.rsplit("/", 1)[-1])
                return
            try:
                payload = self._read_json() if method in {"POST", "PATCH"} else {}
                status, body = self._api(method, routed, payload)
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

    def _approved_host(self) -> bool:
        """True only for this server's own loopback host and port."""

        parsed = _split_host(self.headers.get("Host", ""))
        if parsed is None:
            return False
        _host, port = parsed
        return port == self.server.server_address[1]

    def _approved_origin(self) -> bool:
        """Validate ``Origin`` on its own, never against the request's own Host.

        An absent Origin is allowed: same-origin navigation and non-browser
        clients do not send one, and the Host check already pins the target.
        """

        origin = self.headers.get("Origin")
        if not origin:
            return True
        try:
            parts = urlsplit(origin)
            port = parts.port
        except ValueError:
            return False
        if parts.scheme != "http":
            return False
        if parts.username or parts.password:
            return False
        if parts.path not in ("", "/") or parts.query or parts.fragment:
            return False
        if parts.hostname is None:
            return False
        if parts.hostname.lower().rstrip(".") not in LOOPBACK_HOSTNAMES:
            return False
        return port == self.server.server_address[1]


    # -- API ---------------------------------------------------------------
    def _api(
        self,
        method: str,
        path: str,
        payload: dict[str, object],
    ) -> tuple[int, object]:
        core = self.server.core
        path_only, _, query_string = path.partition("?")
        parts = [part for part in path_only.strip("/").split("/") if part]
        # parts[0] == "api"
        head = parts[1:]

        if head == ["session"] and method == "GET":
            return HTTPStatus.OK, {"token": self.server.token}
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
        if (
            len(head) == 3
            and head[0] == "conversations"
            and head[2] == "export"
            and method == "GET"
        ):
            return HTTPStatus.OK, core.export_conversation(head[1])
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
        if len(head) == 2 and head[0] == "documents":
            document_id = _int(head[1])
            if method == "PATCH":
                return HTTPStatus.OK, core.rename_document(
                    document_id, str(payload.get("name") or "")
                )
            if method == "DELETE":
                return HTTPStatus.OK, core.delete_document(document_id)
        if len(head) == 3 and head[0] == "documents":
            document_id = _int(head[1])
            if head[2] == "activate" and method == "POST":
                return HTTPStatus.OK, core.activate_document(str(payload.get("conversation_id") or ""), document_id)
            if head[2] == "search" and method == "POST":
                return HTTPStatus.OK, core.search_document(document_id, str(payload.get("query") or ""))
            if head[2] == "summarize" and method == "POST":
                return HTTPStatus.OK, core.summarize_document(document_id, _int(payload.get("sentences") or 5))
            if head[2] == "text" and method == "GET":
                page = 1
                if query_string:
                    raw_page = parse_qs(query_string).get("page", ["1"])[0]
                    page = _int(raw_page) if raw_page.isdigit() else 1
                return HTTPStatus.OK, core.document_text(document_id, page)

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
        if head == ["knowledge", "overrides"] and method == "POST":
            return HTTPStatus.OK, core.save_override(
                str(payload.get("entry_key") or ""),
                str(payload.get("title") or ""),
                str(payload.get("body") or ""),
                str(payload.get("source") or "user"),
            )
        if len(head) == 3 and head[0] == "knowledge" and head[1] == "topic" and method == "GET":
            return HTTPStatus.OK, core.knowledge_topic(head[2])
        if len(head) == 3 and head[0] == "knowledge" and head[1] == "overrides" and method == "DELETE":
            return HTTPStatus.OK, core.delete_override(head[2])

        if head == ["code", "analyze"] and method == "POST":
            return HTTPStatus.OK, core.analyze_code()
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
        if head == ["settings", "schema"] and method == "GET":
            return HTTPStatus.OK, core.settings_schema()
        if head == ["settings"] and method == "PATCH":
            return HTTPStatus.OK, core.update_settings(payload)
        if head == ["settings", "action"] and method == "POST":
            return HTTPStatus.OK, core.data_action(str(payload.get("action") or ""))

        if head == ["trash"] and method == "GET":
            return HTTPStatus.OK, {"trash": core.trash()}
        if head == ["trash"] and method == "DELETE":
            return HTTPStatus.OK, core.empty_trash()
        if len(head) == 3 and head[0] == "trash" and head[2] == "restore" and method == "POST":
            return HTTPStatus.OK, core.restore_conversation(head[1])
        if len(head) == 2 and head[0] == "trash" and method == "DELETE":
            return HTTPStatus.OK, core.purge_conversation(head[1])

        if head == ["archive"] and method == "GET":
            return HTTPStatus.OK, core.export_archive()
        if head == ["archive"] and method == "POST":
            return HTTPStatus.OK, core.import_archive(payload)

        if head == ["gaps"] and method == "GET":
            return HTTPStatus.OK, core.answer_gaps()
        if head == ["gaps"] and method == "DELETE":
            return HTTPStatus.OK, core.clear_answer_gaps()

        if head == ["memory"] and method == "GET":
            return HTTPStatus.OK, {"memories": core.memories()}
        if len(head) == 2 and head[0] == "memory" and method == "DELETE":
            return HTTPStatus.OK, core.delete_memory(_int(head[1]))

        raise ApiError(HTTPStatus.NOT_FOUND, "No such endpoint.")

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
        for name, value in SECURITY_HEADERS:
            self.send_header(name, value)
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
        for name, value in SECURITY_HEADERS:
            self.send_header(name, value)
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
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in SECURITY_HEADERS:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)


def _split_host(value: str) -> tuple[str, int] | None:
    """Parse a ``Host`` header into ``(loopback name, port)`` or ``None``.

    Unknown names, malformed ports, userinfo, whitespace and any path are
    refused. A bare IPv6 literal is only accepted in the bracketed form browsers
    actually send, ``[::1]:port``.
    """

    text = (value or "").strip()
    if not text or any(character in text for character in "/\\@?#, "):
        return None

    if text.startswith("["):
        end = text.find("]")
        if end < 0:
            return None
        host = text[1:end]
        rest = text[end + 1 :]
        if rest and not rest.startswith(":"):
            return None
        port_text = rest[1:] if rest else ""
    else:
        # A bare IPv6 address contains several colons and no port; it is not the
        # form a browser sends and cannot be validated here.
        if text.count(":") > 1:
            return None
        host, _, port_text = text.partition(":")

    host = host.lower().rstrip(".")
    if host not in LOOPBACK_HOSTNAMES:
        return None
    if not port_text:
        port = 80
    elif port_text.isdigit():
        port = int(port_text)
    else:
        return None
    if not 0 < port <= 65535:
        return None
    return host, port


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


__all__ = [
    "BridgeHTTPServer",
    "CSP",
    "Handler",
    "LOOPBACK_HOSTNAMES",
    "SECURITY_HEADERS",
    "STATIC_ROOT",
    "TOKEN_HEADER",
    "run",
]
