"""The bridge is tested against a real server on port 0, not a mock.

What matters here is the contract the web client relies on: a token is required,
foreign origins are refused, traversal is refused, and each route reaches the
same core call the desktop client uses.
"""

from __future__ import annotations

import base64
import http.client
import json
import threading
from pathlib import Path
from urllib.parse import quote

import pytest

from bridge.core_api import Core
from bridge.server import BridgeHTTPServer, Handler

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
):
    host, port = server.server_address
    connection = http.client.HTTPConnection(host, port, timeout=15)
    headers: dict[str, str] = {}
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
    assert body["knowledge"]["entries"] > 100
    assert body["capabilities"]["tts"] is False  # voice disabled in this fixture
    assert {theme["id"] for theme in body["themes"]} == {"dark", "light"}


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


def test_unsupported_upload_is_refused(bridge: BridgeHTTPServer) -> None:
    payload = {"name": "evil.exe", "data": base64.b64encode(b"MZ").decode("ascii")}
    status, body, _ = call(bridge, "POST", "/api/documents/import", payload)
    assert status == 400
    assert ".exe" in body["error"]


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


def test_diagnostics_snapshot_is_json_ready(bridge: BridgeHTTPServer) -> None:
    status, snapshot, _ = call(bridge, "GET", "/api/diagnostics")
    assert status == 200
    assert "cpu" in snapshot
    assert "runtime_rows" in snapshot
    assert snapshot["uptime_seconds"] >= 0
