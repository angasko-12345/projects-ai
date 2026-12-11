"""The bridge is tested against a real server on port 0, not a mock.

What matters here is the contract the web client relies on: a token is required,
foreign origins are refused, traversal is refused, and each route reaches the
same core call the desktop client uses.
"""

from __future__ import annotations

import base64
import http.client
import io
import json
import threading
import zipfile
from pathlib import Path
from urllib.parse import quote

import pytest

from bridge.core_api import MAX_UPLOAD_BYTES, Core
from core.answer import AssistantReply
from settings_registry import BY_KEY, SETTING_KEYS
from bridge.server import MAX_BODY_BYTES, BridgeHTTPServer, Handler

TOKEN = "test-token"


@pytest.fixture()
def bridge(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "core").mkdir(parents=True)
    (repo / "core" / "alpha.py").write_text(
        "from core import beta\n\n\ndef alpha():\n    return 1\n", encoding="utf-8"
    )
    (repo / "core" / "beta.py").write_text("def beta():\n    return 2\n", encoding="utf-8")
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>R-AGI</title>", encoding="utf-8")

    core = Core(
        tmp_path / "test.sqlite3",
        project_root=repo,
        upload_dir=tmp_path / "uploads",
        enable_voice=False,
    )
    server = BridgeHTTPServer(
        ("127.0.0.1", 0), Handler, core=core, static_root=dist, token=TOKEN
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        core.close()


def call(
    server: BridgeHTTPServer,
    method: str,
    path: str,
    body: dict | None = None,
    *,
    token: str | None = TOKEN,
    origin: str | None = None,
    cookie: str | None = None,
    host_header: str | None = None,
):
    host, port = server.server_address
    connection = http.client.HTTPConnection(host, port, timeout=15)
    headers: dict[str, str] = {}
    if host_header is not None:
        headers["Host"] = host_header
    if token is not None:
        headers["X-R-AGI-Token"] = token
    if origin is not None:
        headers["Origin"] = origin
    if cookie is not None:
        headers["Cookie"] = cookie
    payload = None
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    connection.request(method, path, body=payload, headers=headers)
    response = connection.getresponse()
    raw = response.read()
    content_type = response.getheader("Content-Type") or ""
    connection.close()
    if content_type.startswith("application/json") and raw:
        return response.status, json.loads(raw), response
    return response.status, raw, response


# -- auth and transport ----------------------------------------------------


def test_api_requires_the_run_token(bridge: BridgeHTTPServer) -> None:
    status, body, _ = call(bridge, "GET", "/api/bootstrap", token=None)
    assert status == 401
    assert "token" in body["error"].lower()


def test_index_sets_the_session_cookie(bridge: BridgeHTTPServer) -> None:
    status, body, response = call(bridge, "GET", "/", token=None)
    assert status == 200
    assert b"R-AGI" in body
    cookie = response.getheader("Set-Cookie") or ""
    assert f"ragi_session={TOKEN}" in cookie
    assert "HttpOnly" in cookie
    # The cookie is accepted where the header is not sent (plot images).
    status, _body, _ = call(bridge, "GET", "/api/bootstrap", token=None, cookie=f"ragi_session={TOKEN}")
    assert status == 200


def test_foreign_origin_is_refused(bridge: BridgeHTTPServer) -> None:
    status, body, _ = call(
        bridge, "POST", "/api/conversations", {"title": "x"}, origin="http://evil.example"
    )
    assert status == 403
    assert "origin" in body["error"].lower()


def test_same_origin_mutation_is_accepted(bridge: BridgeHTTPServer) -> None:
    host, port = bridge.server_address
    status, _, _ = call(
        bridge,
        "POST",
        "/api/conversations",
        {"title": "same origin"},
        origin=f"http://{host}:{port}",
    )
    assert status == 201


def test_a_foreign_host_header_is_refused(bridge: BridgeHTTPServer) -> None:
    status, body, _ = call(
        bridge, "GET", "/api/bootstrap", host_header="127.0.0.1.evil.test"
    )
    assert status == 403
    assert "loopback" in body["error"].lower()


@pytest.mark.parametrize(
    "host_header",
    [
        "localhost.evil.test:8765",
        "attacker.example:8765",
        "127.0.0.1.nip.io:8765",
        "127.0.0.1",  # no port: the server never listens on 80
        "127.0.0.1:1234",  # the wrong port
        "127.0.0.1:notaport",
        "user@127.0.0.1:8765",
        "127.0.0.1:8765/../x",
        "[::1",
    ],
)
def test_malformed_and_mismatched_hosts_are_refused(
    bridge: BridgeHTTPServer, host_header: str
) -> None:
    _host, port = bridge.server_address
    status, _body, _ = call(
        bridge, "GET", "/", token=None, host_header=host_header.replace("8765", str(port))
    )
    assert status == 403


def test_the_real_host_and_port_are_accepted(bridge: BridgeHTTPServer) -> None:
    host, port = bridge.server_address
    status, _, _ = call(bridge, "GET", "/api/bootstrap", host_header=f"{host}:{port}")
    assert status == 200
    status, _, _ = call(bridge, "GET", "/api/bootstrap", host_header=f"localhost:{port}")
    assert status == 200


def test_a_foreign_origin_is_refused_even_for_a_get(bridge: BridgeHTTPServer) -> None:
    status, body, _ = call(bridge, "GET", "/", token=None, origin="http://evil.example")
    assert status == 403
    assert "origin" in body["error"].lower()


@pytest.mark.parametrize(
    "origin",
    [
        "null",
        "http://localhost.evil.test",
        "http://127.0.0.1.nip.io",
        "https://127.0.0.1:{port}",
        "http://127.0.0.1:1",
        "http://user:pass@127.0.0.1:{port}",
        "http://127.0.0.1/elsewhere",
        "not a url",
    ],
)
def test_malformed_and_foreign_origins_are_refused(
    bridge: BridgeHTTPServer, origin: str
) -> None:
    _host, port = bridge.server_address
    status, _, _ = call(
        bridge,
        "POST",
        "/api/conversations",
        {"title": "origin"},
        origin=origin.replace("{port}", str(port)),
    )
    assert status == 403


def test_a_rejected_host_never_receives_the_session_cookie(
    bridge: BridgeHTTPServer,
) -> None:
    status, _body, response = call(
        bridge, "GET", "/", token=None, host_header="localhost.evil.test"
    )
    assert status == 403
    assert response.getheader("Set-Cookie") is None


def test_security_headers_are_present_on_every_response(
    bridge: BridgeHTTPServer,
) -> None:
    for path, token in (("/", None), ("/api/bootstrap", TOKEN)):
        _status, _body, response = call(bridge, "GET", path, token=token)
        policy = response.getheader("Content-Security-Policy") or ""
        assert "frame-ancestors 'none'" in policy
        assert "default-src 'self'" in policy
        assert response.getheader("X-Frame-Options") == "DENY"
        assert response.getheader("Cross-Origin-Resource-Policy") == "same-origin"
        assert "geolocation=()" in (response.getheader("Permissions-Policy") or "")


def test_no_cors_header_is_ever_granted(bridge: BridgeHTTPServer) -> None:
    origin = f"http://127.0.0.1:{bridge.server_address[1]}"
    _status, _body, response = call(bridge, "POST", "/api/conversations", {}, origin=origin)
    assert response.getheader("Access-Control-Allow-Origin") is None


def test_path_traversal_is_refused(bridge: BridgeHTTPServer) -> None:
    status, _, _ = call(bridge, "GET", "/..%2F..%2Fconfig.py", token=None)
    assert status == 404


def test_unknown_api_route_is_404(bridge: BridgeHTTPServer) -> None:
    status, _, _ = call(bridge, "GET", "/api/nope")
    assert status == 404


# -- conversations and chat -------------------------------------------------


def test_bootstrap_describes_the_running_app(bridge: BridgeHTTPServer) -> None:
    status, body, _ = call(bridge, "GET", "/api/bootstrap")
    assert status == 200
    assert body["app"]["name"] == "R-AGI"
    assert body["conversations"] == []
    assert body["capabilities"]["tts"] is False  # voice disabled in this fixture


def test_conversation_lifecycle_and_a_real_turn(bridge: BridgeHTTPServer) -> None:
    status, created, _ = call(bridge, "POST", "/api/conversations", {"title": "Bridge test"})
    assert status == 201
    conversation_id = created["conversation"]["id"]

    status, detail, _ = call(bridge, "GET", f"/api/conversations/{conversation_id}")
    assert status == 200
    assert detail["messages"] == []

    status, result, _ = call(
        bridge,
        "POST",
        "/api/chat",
        {"conversation_id": conversation_id, "message": "What is photosynthesis?"},
    )
    assert status == 200
    assert result["reply"]["text"].strip()
    assert "photosynthesis" in result["reply"]["text"].lower()
    assert [message["role"] for message in result["messages"]] == ["user", "assistant"]
    assert result["reply"]["timings"]["total"] >= 0

    status, renamed, _ = call(
        bridge, "PATCH", f"/api/conversations/{conversation_id}", {"title": "Renamed"}
    )
    assert status == 200
    assert renamed["conversation"]["title"] == "Renamed"

    status, deleted, _ = call(bridge, "DELETE", f"/api/conversations/{conversation_id}")
    assert status == 200
    assert deleted["deleted"] == conversation_id

    status, _, _ = call(bridge, "GET", f"/api/conversations/{conversation_id}")
    assert status == 404


def test_chat_refuses_an_unknown_conversation(bridge: BridgeHTTPServer) -> None:
    status, body, _ = call(bridge, "POST", "/api/chat", {"conversation_id": "nope", "message": "hi"})
    assert status == 404


# -- documents --------------------------------------------------------------


def test_document_import_search_summary_and_delete(bridge: BridgeHTTPServer) -> None:
    text = b"Water is a molecule. Its formula is H2O and it covers most of the planet."
    payload = {
        "name": "note.txt",
        "data": base64.b64encode(text).decode("ascii"),
    }
    status, imported, _ = call(bridge, "POST", "/api/documents/import", payload)
    assert status == 201
    document = imported["document"]
    assert document["name"] == "note.txt"
    assert document["kind"] == "text"

    status, listing, _ = call(bridge, "GET", "/api/documents")
    assert status == 200
    assert [item["id"] for item in listing["documents"]] == [document["id"]]

    status, found, _ = call(bridge, "POST", f"/api/documents/{document['id']}/search", {"query": "H2O"})
    assert status == 200
    assert found["matches"]
    assert "H2O" in found["matches"][0]["snippet"]

    status, summary, _ = call(bridge, "POST", f"/api/documents/{document['id']}/summarize", {})
    assert status == 200
    assert summary["summary"].strip()

    status, after, _ = call(bridge, "DELETE", f"/api/documents/{document['id']}")
    assert status == 200
    assert after["documents"] == []


def test_document_listing_does_not_load_document_text(
    bridge: BridgeHTTPServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = b"First line of the note.\nSecond line of the note."
    status, imported, _ = call(
        bridge,
        "POST",
        "/api/documents/import",
        {"name": "note.txt", "data": base64.b64encode(raw).decode("ascii")},
    )
    assert status == 201

    core = bridge.core
    loaded: list[int] = []
    original = core.db.list_documents

    def spy(*args, **kwargs):
        loaded.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(core.db, "list_documents", spy)

    status, listing, _ = call(bridge, "GET", "/api/documents")
    assert status == 200
    # The list route must not read whole document rows just to describe them.
    assert loaded == []
    item = listing["documents"][0]
    assert item["id"] == imported["document"]["id"]
    assert item["characters"] == len(raw)
    assert item["first_line"] == "First line of the note."


def test_document_summaries_match_the_full_records(bridge: BridgeHTTPServer) -> None:
    from bridge.core_api import _document, _document_summaries

    texts = [
        "",
        "   \n\n  padded first line  \nsecond line",
        "x" * 400 + "\nrest",
        "\n\n\n",
        "one line only",
    ]
    for index, text in enumerate(texts):
        bridge.core.db.save_document(
            f"doc {index}.txt", f"/library/doc {index}.txt", "text", text
        )

    expected = sorted(
        (_document(record) for record in bridge.core.db.list_documents()),
        key=lambda item: item["id"],
    )
    actual = sorted(_document_summaries(bridge.core.db), key=lambda item: item["id"])

    assert actual == expected


def test_unsupported_upload_is_refused(bridge: BridgeHTTPServer) -> None:
    payload = {"name": "evil.exe", "data": base64.b64encode(b"MZ").decode("ascii")}
    status, body, _ = call(bridge, "POST", "/api/documents/import", payload)
    assert status == 400
    assert ".exe" in body["error"]


def test_upload_at_the_advertised_limit_clears_the_body_cap(bridge: BridgeHTTPServer) -> None:
    # Base64 is four characters for every three bytes. The body cap has to cover
    # that encoding plus the JSON envelope, or a file at the stated limit is
    # rejected by the transport with "That request is too large."
    encoded_limit = 4 * ((MAX_UPLOAD_BYTES + 2) // 3)
    assert encoded_limit <= MAX_BODY_BYTES < encoded_limit + 2 * 1024 * 1024

    at_limit = b"a" * MAX_UPLOAD_BYTES
    payload = base64.b64encode(at_limit).decode("ascii")
    assert len(payload) <= MAX_BODY_BYTES
    status, imported, _ = call(
        bridge,
        "POST",
        "/api/documents/import",
        {"name": "at-limit.txt", "data": payload},
    )
    assert status == 201, imported
    assert imported["document"]["characters"] == MAX_UPLOAD_BYTES

    # One byte over the advertised limit reaches the document layer, which
    # refuses it with the limit's own message rather than the transport's.
    over = base64.b64encode(b"a" * (MAX_UPLOAD_BYTES + 1)).decode("ascii")
    status, refused, _ = call(
        bridge,
        "POST",
        "/api/documents/import",
        {"name": "over-limit.txt", "data": over},
    )
    assert status == 413
    assert "20 MB" in refused["error"]


def test_html_and_docx_import_extract_only_visible_text(bridge: BridgeHTTPServer) -> None:
    html = (
        b"<html><head><style>.x{}</style><script>secret()</script></head>"
        b"<body><p>Auditors flagged the lease.</p></body></html>"
    )
    status, imported, _ = call(
        bridge, "POST", "/api/documents/import",
        {"name": "note.html", "data": base64.b64encode(html).decode("ascii")},
    )
    assert status == 201
    assert imported["document"]["kind"] == "html"
    status, body, _ = call(bridge, "GET", f"/api/documents/{imported['document']['id']}/text")
    assert status == 200
    assert "Auditors flagged the lease" in body["text"]
    assert "secret()" not in body["text"]

    xml = (
        '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/'
        'wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Brief body.</w:t></w:r></w:p>'
        "</w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", xml)
    status, imported, _ = call(
        bridge, "POST", "/api/documents/import",
        {"name": "brief.docx", "data": base64.b64encode(buffer.getvalue()).decode("ascii")},
    )
    assert status == 201
    assert imported["document"]["kind"] == "docx"
    status, body, _ = call(bridge, "GET", f"/api/documents/{imported['document']['id']}/text")
    assert status == 200
    assert "Brief body." in body["text"]


def test_document_rename_trims_and_refuses_blank(bridge: BridgeHTTPServer) -> None:
    text = b"Renaming is metadata only."
    status, imported, _ = call(
        bridge, "POST", "/api/documents/import",
        {"name": "before.txt", "data": base64.b64encode(text).decode("ascii")},
    )
    assert status == 201
    document_id = imported["document"]["id"]

    status, renamed, _ = call(
        bridge, "PATCH", f"/api/documents/{document_id}", {"name": "  After   rename "}
    )
    assert status == 200
    assert renamed["document"]["name"] == "After rename"
    assert [item["name"] for item in renamed["documents"]] == ["After rename"]

    status, body, _ = call(bridge, "PATCH", f"/api/documents/{document_id}", {"name": "   "})
    assert status == 400
    assert "name" in body["error"].lower()


def test_document_text_pages_follow_the_query_string(bridge: BridgeHTTPServer) -> None:
    text = (("page filler words here " * 1400) + "tail marker").encode("utf-8")
    assert len(text) > 24_000
    status, imported, _ = call(
        bridge, "POST", "/api/documents/import",
        {"name": "long.txt", "data": base64.b64encode(text).decode("ascii")},
    )
    assert status == 201
    document_id = imported["document"]["id"]

    status, first, _ = call(bridge, "GET", f"/api/documents/{document_id}/text")
    assert status == 200
    assert first["page"] == 1
    assert first["text_pages"] >= 3
    assert len(first["text"]) <= 12_000

    status, second, _ = call(bridge, "GET", f"/api/documents/{document_id}/text?page=2")
    assert status == 200
    assert second["page"] == 2
    assert second["text"] and second["text"] != first["text"]

    status, last, _ = call(bridge, "GET", f"/api/documents/{document_id}/text?page=99")
    assert status == 200
    assert last["page"] == last["text_pages"]


def test_conversation_export_is_markdown(bridge: BridgeHTTPServer) -> None:
    status, created, _ = call(bridge, "POST", "/api/conversations", {"title": "Export me"})
    assert status == 201
    conversation_id = created["conversation"]["id"]
    status, _reply, _ = call(
        bridge, "POST", "/api/chat",
        {"conversation_id": conversation_id, "message": "2+2"},
    )
    assert status == 200

    status, export, _ = call(bridge, "GET", f"/api/conversations/{conversation_id}/export")
    assert status == 200
    assert export["filename"] == "export-me.md"
    assert export["markdown"].startswith("# Export me\n")
    assert "## You" in export["markdown"]
    assert "## R-AGI" in export["markdown"]
    assert export["messages"] == 2

    status, body, _ = call(bridge, "GET", "/api/conversations/missing/export")
    assert status == 404


def test_one_web_session_from_refusal_to_export(bridge: BridgeHTTPServer) -> None:
    """The whole journey one browser tab performs, in order.

    Each route has its own test above; this one proves they still compose: a
    question is refused and queued, a document is imported and paged, the
    conversation is renamed and the export contains both turns.
    """

    status, created, _ = call(bridge, "POST", "/api/conversations", {"title": "Journey"})
    assert status == 201
    conversation_id = created["conversation"]["id"]

    status, result, _ = call(
        bridge,
        "POST",
        "/api/chat",
        {"conversation_id": conversation_id, "message": "How do quasars form?"},
    )
    assert status == 200
    assert result["reply"]["kind"] == "fallback"
    status, gaps, _ = call(bridge, "GET", "/api/gaps")
    assert status == 200 and gaps["total"] == 1

    text = (("journey filler words " * 1200) + "final marker").encode("utf-8")
    status, imported, _ = call(
        bridge,
        "POST",
        "/api/documents/import",
        {"name": "journey.txt", "data": base64.b64encode(text).decode("ascii")},
    )
    assert status == 201
    document_id = imported["document"]["id"]

    status, second, _ = call(bridge, "GET", f"/api/documents/{document_id}/text?page=2")
    assert status == 200 and second["page"] == 2

    status, renamed, _ = call(
        bridge, "PATCH", f"/api/documents/{document_id}", {"name": "Renamed journey"}
    )
    assert status == 200
    assert renamed["document"]["name"] == "Renamed journey"

    status, renamed_chat, _ = call(
        bridge, "PATCH", f"/api/conversations/{conversation_id}", {"title": "Export journey"}
    )
    assert status == 200
    assert renamed_chat["conversation"]["title"] == "Export journey"

    status, export, _ = call(bridge, "GET", f"/api/conversations/{conversation_id}/export")
    assert status == 200
    assert export["markdown"].startswith("# Export journey\n")
    assert "How do quasars form?" in export["markdown"]
    assert export["messages"] == 2

    status, cleared, _ = call(bridge, "DELETE", "/api/gaps")
    assert status == 200 and cleared["removed"] == 1


# -- knowledge --------------------------------------------------------------


def test_knowledge_summary_and_topic(bridge: BridgeHTTPServer) -> None:
    status, summary, _ = call(bridge, "GET", "/api/knowledge")
    assert status == 200
    topics = summary["topics"]
    assert len(topics) > 100
    key = topics[0]["key"]

    status, topic, _ = call(bridge, "GET", f"/api/knowledge/topic/{quote(key)}")
    assert status == 200
    assert topic["key"] == key
    assert topic["body"].strip()
    assert isinstance(topic["related"], list)


def test_override_round_trip_restores_the_curated_body(bridge: BridgeHTTPServer) -> None:
    status, summary, _ = call(bridge, "GET", "/api/knowledge")
    topic = summary["topics"][0]
    status, original, _ = call(bridge, "GET", f"/api/knowledge/topic/{quote(topic['key'])}")
    assert status == 200

    status, updated, _ = call(
        bridge,
        "POST",
        "/api/knowledge/overrides",
        {"entry_key": topic["key"], "title": "", "body": "An override body."},
    )
    assert status == 200
    assert updated["body"] == "An override body."
    assert updated["verification"] == "override"

    status, _, _ = call(
        bridge, "DELETE", f"/api/knowledge/overrides/{quote(topic['key'])}"
    )
    assert status == 200
    status, restored, _ = call(bridge, "GET", f"/api/knowledge/topic/{quote(topic['key'])}")
    assert status == 200
    assert restored["body"] == original["body"]
    assert restored["override"] is None


# -- code intelligence ------------------------------------------------------


def test_code_analysis_runs_on_the_project_tree(bridge: BridgeHTTPServer) -> None:
    status, analysis, _ = call(bridge, "POST", "/api/code/analyze", {})
    assert status == 200
    assert analysis["counts"]["modules"] == 2
    assert {module["path"] for module in analysis["modules"]} == {
        "core/alpha.py",
        "core/beta.py",
    }

    status, impact, _ = call(
        bridge, "POST", "/api/code/impact", {"module": "core/beta.py"}
    )
    assert status == 200
    assert impact["importers"] == ["core/alpha.py"]


# -- settings ---------------------------------------------------------------


def test_settings_round_trip_and_validation(bridge: BridgeHTTPServer) -> None:
    status, body, _ = call(bridge, "PATCH", "/api/settings", {"theme": "light"})
    assert status == 200
    assert body["settings"]["theme"] == "light"

    status, body, _ = call(bridge, "PATCH", "/api/settings", {"theme": "neon"})
    assert status == 400

    status, body, _ = call(bridge, "PATCH", "/api/settings", {"not_a_setting": 1})
    assert status == 400

    status, body, _ = call(bridge, "GET", "/api/settings")
    assert status == 200
    assert body["settings"]["theme"] == "light"


def test_feature_flag_uses_one_key_and_resets(bridge: BridgeHTTPServer) -> None:
    core = bridge.core

    # The key both settings pages send is the stored key: ``feature.<name>``.
    status, body, _ = call(bridge, "PATCH", "/api/settings", {"feature.relations": False})
    assert status == 200
    assert body["settings"]["feature.relations"] is False
    assert core.db.get_bool("feature.relations", True) is False
    assert core.brain.services.flags["relations"] is False

    status, body, _ = call(bridge, "GET", "/api/settings")
    assert status == 200
    assert body["settings"]["feature.relations"] is False
    assert set(body["settings"]) == SETTING_KEYS

    status, schema, _ = call(bridge, "GET", "/api/settings/schema")
    assert status == 200
    entries = {entry["key"]: entry for entry in schema["settings"]}
    assert set(entries) == {
        key for key, row in BY_KEY.items() if row.control != "none"
    }
    assert entries["feature.relations"]["label"] == "Typed relationships"
    assert entries["feature.relations"]["timing"] == "immediate"
    # A switch with no stored key is not offered.
    assert entries["feature.relations"]["control"] == "switch"

    # A bare flag name is not a preference key; only one namespace is accepted.
    status, _, _ = call(bridge, "PATCH", "/api/settings", {"relations": False})
    assert status == 400

    status, body, _ = call(
        bridge, "POST", "/api/settings/action", {"action": "reset-settings"}
    )
    assert status == 200
    assert body["settings"]["feature.relations"] is True
    assert core.db.get_bool("feature.relations", True) is True
    assert core.brain.services.flags["relations"] is True


def test_one_slow_conversation_does_not_block_another(
    bridge: BridgeHTTPServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = bridge.core.create_conversation("first")["conversation"]["id"]
    second = bridge.core.create_conversation("second")["conversation"]["id"]
    started = threading.Event()
    release = threading.Event()

    def slow(text: str, conversation_id: str, **kwargs: object) -> AssistantReply:
        if conversation_id == first:
            started.set()
            release.wait(10)
        return AssistantReply("answered")

    monkeypatch.setattr(bridge.core.brain, "respond", slow)

    blocked: list[object] = []

    def ask_first() -> None:
        blocked.append(call(bridge, "POST", "/api/chat", {"conversation_id": first, "message": "slow"}))

    worker = threading.Thread(target=ask_first, daemon=True)
    worker.start()
    assert started.wait(5)

    status, body, _ = call(
        bridge, "POST", "/api/chat", {"conversation_id": second, "message": "fast"}
    )
    assert status == 200, body
    assert body["reply"]["text"] == "answered"

    release.set()
    worker.join(5)
    assert blocked and blocked[0][0] == 200


def test_an_unanswered_question_reaches_the_gaps_route(
    bridge: BridgeHTTPServer,
) -> None:
    """The queue is fed by a real chat turn, not only by direct store writes.

    Most misses are refused by the knowledge route, so a test that seeds the
    store itself proves the route and the page agree but not that a question a
    user types is ever recorded.
    """

    status, created, _ = call(bridge, "POST", "/api/conversations", {"title": "Gaps"})
    assert status == 201
    conversation_id = created["conversation"]["id"]

    status, result, _ = call(
        bridge,
        "POST",
        "/api/chat",
        {
            "conversation_id": conversation_id,
            "message": "How do quasars form in the early universe?",
        },
    )
    assert status == 200
    assert result["reply"]["kind"] == "fallback"

    status, body, _ = call(bridge, "GET", "/api/gaps")
    assert status == 200
    assert body["total"] == 1
    assert body["gaps"][0]["question"] == "How do quasars form in the early universe?"
    assert body["gaps"][0]["count"] == 1
    assert body["gaps"][0]["nearest"]

    status, body, _ = call(bridge, "DELETE", "/api/gaps")
    assert status == 200
    assert body["removed"] == 1

    status, body, _ = call(bridge, "GET", "/api/gaps")
    assert body["total"] == 0
    assert body["gaps"] == []


def test_trash_restore_and_purge_round_trip(bridge: BridgeHTTPServer) -> None:
    status, created, _ = call(bridge, "POST", "/api/conversations", {"title": "Undo me"})
    conversation_id = created["conversation"]["id"]
    call(bridge, "POST", "/api/chat", {"conversation_id": conversation_id, "message": "2+2"})

    status, deleted, _ = call(bridge, "DELETE", f"/api/conversations/{conversation_id}")
    assert status == 200
    assert [item["id"] for item in deleted["trash"]] == [conversation_id]
    assert deleted["conversations"] == []
    assert call(bridge, "GET", f"/api/conversations/{conversation_id}")[0] == 404

    status, trash, _ = call(bridge, "GET", "/api/trash")
    assert status == 200 and trash["trash"][0]["title"] == "Undo me"

    status, restored, _ = call(
        bridge, "POST", f"/api/trash/{conversation_id}/restore", {}
    )
    assert status == 200
    assert restored["conversation"]["title"] == "Undo me"
    assert restored["trash"] == []
    detail = call(bridge, "GET", f"/api/conversations/{conversation_id}")[1]
    assert len(detail["messages"]) == 2

    call(bridge, "DELETE", f"/api/conversations/{conversation_id}")
    status, purged, _ = call(bridge, "DELETE", f"/api/trash/{conversation_id}")
    assert status == 200 and purged["trash"] == []
    assert call(bridge, "GET", "/api/trash")[1]["trash"] == []


def test_emptying_the_trash_only_touches_trashed_rows(bridge: BridgeHTTPServer) -> None:
    active = call(bridge, "POST", "/api/conversations", {"title": "Keep"})[1]["conversation"]["id"]
    doomed = call(bridge, "POST", "/api/conversations", {"title": "Drop"})[1]["conversation"]["id"]
    call(bridge, "DELETE", f"/api/conversations/{doomed}")

    status, emptied, _ = call(bridge, "DELETE", "/api/trash")
    assert status == 200 and emptied["removed"] == 1
    assert call(bridge, "GET", f"/api/conversations/{active}")[0] == 200


def test_a_backup_can_be_exported_and_imported(bridge: BridgeHTTPServer) -> None:
    conversation_id = call(bridge, "POST", "/api/conversations", {"title": "Backup me"})[1][
        "conversation"
    ]["id"]
    call(bridge, "POST", "/api/chat", {"conversation_id": conversation_id, "message": "2+2"})

    status, archive, _ = call(bridge, "GET", "/api/archive")
    assert status == 200
    assert archive["format"] == "r-agi-archive"
    assert archive["version"] == 1
    assert archive["conversations"][0]["title"] == "Backup me"
    assert len(archive["conversations"][0]["messages"]) == 2

    status, imported, _ = call(bridge, "POST", "/api/archive", {"archive": archive})
    assert status == 200
    assert imported["imported"]["conversations"] == 1
    assert imported["imported"]["messages"] == 2
    assert len(imported["conversations"]) == 2

    status, refused, _ = call(bridge, "POST", "/api/archive", {"format": "nope"})
    assert status == 400
    assert "backup" in refused["error"].lower()


def test_diagnostics_snapshot_is_json_ready(bridge: BridgeHTTPServer) -> None:
    status, snapshot, _ = call(bridge, "GET", "/api/diagnostics")
    assert status == 200
    assert "cpu" in snapshot
    assert "runtime_rows" in snapshot
    assert snapshot["uptime_seconds"] >= 0


def test_semantic_fact_answer_keeps_its_sources_at_the_bridge(
    bridge: BridgeHTTPServer,
) -> None:
    status, created, _ = call(bridge, "POST", "/api/conversations", {"title": "Semantic"})
    assert status == 201
    conversation_id = created["conversation"]["id"]

    status, result, _ = call(
        bridge,
        "POST",
        "/api/chat",
        {
            "conversation_id": conversation_id,
            "message": (
                "Compare Germany and France economically, "
                "and tell me which has a larger population."
            ),
        },
    )
    assert status == 200
    fact_sources = [
        source for source in result["reply"]["sources"] if source["kind"] == "fact"
    ]
    assert fact_sources, "the semantic route must not drop outcome sources"
    assert {source["name"] for source in fact_sources} >= {"Germany", "France"}

    assistant = [
        message for message in result["messages"] if message["role"] == "assistant"
    ][-1]
    assert any(
        source["kind"] == "fact" for source in assistant["meta"]["sources"]
    )
