import http.client
import json
import threading
import unittest
from pathlib import Path

from agent_bridge.client import BridgeClient, BridgeError
from agent_bridge.server import make_server
from agent_bridge.site_catalog import (
    SELECTOR_FIELDS,
    SITE_CATALOG,
    get_site,
    public_catalog,
)
from agent_bridge.store import BridgeStore

PRODUCT_ROOT = Path(__file__).resolve().parent.parent
SHARED_HOSTS = ("chatgpt.com", "claude.ai", "gemini.google.com", "aistudio.google.com")

EXPECTED_HOSTS = {
    "chatgpt": "chatgpt.com",
    "claude": "claude.ai",
    "gemini": "gemini.google.com",
    "aistudio": "aistudio.google.com",
    "grok": "grok.com",
    "perplexity": "perplexity.ai",
    "deepseek": "chat.deepseek.com",
    "mistral": "chat.mistral.ai",
    "copilot": "copilot.microsoft.com",
    "qwen": "qwen.ai",
    "huggingchat": "huggingface.co",
}

EXPECTED_VERIFIED = {
    "chatgpt": True,
    "claude": True,
    "gemini": True,
    "aistudio": False,
    "grok": False,
    "perplexity": False,
    "deepseek": False,
    "mistral": False,
    "copilot": False,
    "qwen": False,
    "huggingchat": False,
}

FULL_SELECTORS = {
    "assistantMessage": ["#assistant"],
    "composer": ["#composer"],
    "sendButton": ["#send"],
    "streamingIndicator": ["#stop"],
    "loginMarker": ["#login"],
    "captchaMarker": ["#captcha"],
}


class SiteCatalogTests(unittest.TestCase):
    def test_catalog_has_eleven_entries_with_all_selector_fields(self):
        self.assertEqual(len(SITE_CATALOG), 11)
        self.assertEqual({entry["key"] for entry in SITE_CATALOG}, set(EXPECTED_HOSTS))
        for entry in SITE_CATALOG:
            self.assertEqual(
                set(entry),
                {
                    "key",
                    "display_name",
                    "host",
                    "channel",
                    "selectors",
                    "verified",
                    "notes",
                },
            )
            self.assertEqual(entry["host"], EXPECTED_HOSTS[entry["key"]])
            self.assertEqual(entry["channel"], f"consumer:{entry['key']}")
            self.assertEqual(set(entry["selectors"]), set(SELECTOR_FIELDS))
            for field in SELECTOR_FIELDS:
                candidates = entry["selectors"][field]
                self.assertTrue(
                    isinstance(candidates, list) and candidates,
                    f"{entry['key']}.{field} must be a non-empty list",
                )
                self.assertTrue(
                    all(isinstance(item, str) and item.strip() for item in candidates),
                    f"{entry['key']}.{field} entries must be non-empty strings",
                )

    def test_verified_flags_as_specced(self):
        for entry in SITE_CATALOG:
            self.assertEqual(
                entry["verified"],
                EXPECTED_VERIFIED[entry["key"]],
                f"verified flag for {entry['key']}",
            )
            self.assertIsInstance(entry["notes"], str)
        notes = {entry["key"]: entry["notes"] for entry in SITE_CATALOG}
        self.assertIn("Never live-tested", notes["aistudio"])
        self.assertIn("Composer verified logged-out 2026-12-10", notes["grok"])
        self.assertIn("Bot-challenged", notes["deepseek"])
        self.assertIn("Bot-challenged", notes["mistral"])
        self.assertIn("Composer verified logged-out", notes["qwen"])
        self.assertIn("Composer verified logged-out", notes["huggingchat"])
        self.assertIn("/chat", notes["huggingchat"])

    def test_get_site_by_key_host_and_suffix(self):
        self.assertEqual(get_site("grok")["key"], "grok")
        self.assertEqual(get_site("grok.com")["key"], "grok")
        self.assertEqual(get_site("www.grok.com")["key"], "grok")
        self.assertEqual(get_site("GROK.COM")["key"], "grok")
        self.assertEqual(get_site("chat.deepseek.com")["key"], "deepseek")
        self.assertEqual(get_site("sub.gemini.google.com")["key"], "gemini")
        self.assertEqual(
            get_site("https://chat.deepseek.com/chat?x=1")["key"], "deepseek"
        )
        self.assertIsNone(get_site("example.com"))
        self.assertIsNone(get_site("evilchatgpt.com"))
        self.assertIsNone(get_site("chatgpt.com.evil.com"))
        self.assertIsNone(get_site(""))
        self.assertIsNone(get_site(None))

    def test_public_catalog_and_get_site_return_copies(self):
        public = public_catalog()
        self.assertEqual(len(public), 11)
        public[0]["selectors"]["composer"].append("#mutated")
        public[0]["notes"] = "mutated"
        fresh = get_site(public[0]["key"])
        self.assertNotIn("#mutated", fresh["selectors"]["composer"])
        self.assertNotEqual(fresh["notes"], "mutated")
        fresh["selectors"]["composer"].append("#again")
        again = get_site(public[0]["key"])
        self.assertNotIn("#again", again["selectors"]["composer"])

    def test_no_drift_with_extension_selectors_json(self):
        selectors_path = PRODUCT_ROOT / "extension" / "selectors.json"
        extension_selectors = json.loads(selectors_path.read_text(encoding="utf-8"))
        for host in SHARED_HOSTS:
            entry = get_site(host)
            self.assertIsNotNone(entry, f"catalog missing shared host {host}")
            self.assertEqual(
                entry["selectors"],
                extension_selectors[host],
                f"selectors drifted for {host}",
            )


class SiteProfileStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")

    def tearDown(self):
        self.store.close()

    def test_merge_fills_missing_fields_from_catalog(self):
        taught = {
            "composer": ["#my-composer"],
            "sendButton": ["#my-send"],
            "assistantMessage": ["#my-assistant"],
        }
        stored = self.store.set_site_profile("grok.com", taught)
        self.assertEqual(stored["host"], "grok.com")
        self.assertEqual(stored["source"], "teach")
        self.assertTrue(stored["updated_at"])
        catalog = get_site("grok.com")
        for field in SELECTOR_FIELDS:
            if field in taught:
                self.assertEqual(stored["selectors"][field], taught[field])
            else:
                self.assertEqual(
                    stored["selectors"][field], catalog["selectors"][field]
                )
        self.assertEqual(self.store.get_site_profile("grok.com"), stored)
        self.assertIsNone(self.store.get_site_profile("claude.ai"))

    def test_upsert_and_delete(self):
        first = self.store.set_site_profile("qwen.ai", dict(FULL_SELECTORS))
        updated = dict(FULL_SELECTORS)
        updated["composer"] = ["#new-composer"]
        second = self.store.set_site_profile("qwen.ai", updated)
        self.assertEqual(second["selectors"]["composer"], ["#new-composer"])
        self.assertNotEqual(second["updated_at"], "")  # shape check only
        self.assertEqual(first["host"], second["host"])
        self.assertTrue(self.store.delete_site_profile("qwen.ai"))
        self.assertIsNone(self.store.get_site_profile("qwen.ai"))
        self.assertFalse(self.store.delete_site_profile("qwen.ai"))
        self.assertFalse(self.store.delete_site_profile(""))

    def test_unknown_host_needs_all_six_fields(self):
        stored = self.store.set_site_profile("unknown.example", dict(FULL_SELECTORS))
        self.assertEqual(stored["selectors"], FULL_SELECTORS)
        with self.assertRaises(ValueError) as caught:
            self.store.set_site_profile(
                "other.example",
                {
                    "composer": ["#c"],
                    "sendButton": ["#s"],
                    "assistantMessage": ["#a"],
                },
            )
        message = str(caught.exception)
        self.assertIn("missing selector fields", message)
        self.assertIn("loginMarker", message)
        self.assertIn("captchaMarker", message)
        self.assertIn("streamingIndicator", message)

    def test_validation_errors(self):
        with self.assertRaises(ValueError):
            self.store.set_site_profile("grok.com", {"composer": []})
        with self.assertRaises(ValueError):
            self.store.set_site_profile("grok.com", {"composer": ["   "]})
        with self.assertRaises(ValueError):
            self.store.set_site_profile("grok.com", {"composer": [123]})
        with self.assertRaises(ValueError):
            self.store.set_site_profile("grok.com", {"composer": "#composer"})
        with self.assertRaises(ValueError):
            self.store.set_site_profile("grok.com", ["#composer"])
        with self.assertRaises(ValueError):
            self.store.set_site_profile("grok.com", {"bogus": ["#x"]})
        with self.assertRaises(ValueError):
            self.store.set_site_profile("", dict(FULL_SELECTORS))
        with self.assertRaises(ValueError):
            self.store.set_site_profile(None, dict(FULL_SELECTORS))
        with self.assertRaises(ValueError):
            self.store.set_site_profile(123, dict(FULL_SELECTORS))


class SiteHttpTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.server, self.token = make_server(port=0, store=self.store)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.client = BridgeClient(f"http://127.0.0.1:{self.port}", token=self.token)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.store.close()

    def _raw(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"X-Agent-Bridge-Token": self.token}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=headers)
        response = conn.getresponse()
        raw = response.read()
        conn.close()
        parsed = json.loads(raw.decode("utf-8")) if raw else {}
        return response.status, parsed

    def test_list_sites_roundtrip(self):
        result = self.client.list_sites()
        sites = result["sites"]
        self.assertEqual(len(sites), 11)
        self.assertEqual({entry["key"] for entry in sites}, set(EXPECTED_HOSTS))
        for entry in sites:
            self.assertEqual(set(entry["selectors"]), set(SELECTOR_FIELDS))
            self.assertEqual(entry["verified"], EXPECTED_VERIFIED[entry["key"]])
        status, body = self._raw("POST", "/api/sites", {})
        self.assertEqual(status, 405)

    def test_get_profile_defaults_to_catalog(self):
        result = self.client.get_site_profile("claude.ai")
        self.assertEqual(result["host"], "claude.ai")
        self.assertEqual(result["source"], "catalog")
        self.assertIsNone(result["updated_at"])
        self.assertEqual(result["catalog"]["key"], "claude")
        self.assertEqual(result["selectors"], result["catalog"]["selectors"])
        self.assertEqual(result["selectors"], get_site("claude.ai")["selectors"])

    def test_get_profile_unknown_host_has_no_catalog(self):
        result = self.client.get_site_profile("nope.example")
        self.assertEqual(result["host"], "nope.example")
        self.assertEqual(result["selectors"], {})
        self.assertEqual(result["source"], "catalog")
        self.assertIsNone(result["updated_at"])
        self.assertIsNone(result["catalog"])

    def test_post_profile_merges_and_test_endpoint_uses_stored(self):
        taught = {
            "composer": ["#taught-composer"],
            "sendButton": ["#taught-send"],
            "assistantMessage": ["#taught-assistant"],
        }
        # Before teaching, the test endpoint returns catalog selectors.
        before = self.client.test_site("perplexity.ai")
        self.assertEqual(before["host"], "perplexity.ai")
        self.assertEqual(before["source"], "catalog")
        self.assertEqual(before["selectors"], get_site("perplexity.ai")["selectors"])

        stored = self.client.set_site_profile("perplexity.ai", taught)
        catalog = get_site("perplexity.ai")
        for field in SELECTOR_FIELDS:
            expected = taught.get(field, catalog["selectors"][field])
            self.assertEqual(stored["selectors"][field], expected)
        self.assertEqual(stored["source"], "teach")
        self.assertTrue(stored["updated_at"])

        profile = self.client.get_site_profile("perplexity.ai")
        self.assertEqual(profile["selectors"], stored["selectors"])
        self.assertEqual(profile["source"], "teach")
        self.assertEqual(profile["catalog"]["key"], "perplexity")

        effective = self.client.test_site("perplexity.ai")
        self.assertEqual(effective["selectors"], stored["selectors"])
        self.assertEqual(effective["source"], "teach")

    def test_delete_profile_roundtrip(self):
        self.client.set_site_profile("qwen.ai", dict(FULL_SELECTORS))
        self.assertEqual(
            self.client.delete_site_profile("qwen.ai"), {"deleted": True}
        )
        self.assertEqual(
            self.client.delete_site_profile("qwen.ai"), {"deleted": False}
        )
        profile = self.client.get_site_profile("qwen.ai")
        self.assertEqual(profile["source"], "catalog")
        self.assertEqual(profile["selectors"], get_site("qwen.ai")["selectors"])
        status, body = self._raw("DELETE", "/api/sites/qwen.ai/profile")
        self.assertEqual(status, 200)
        self.assertEqual(body, {"deleted": False})

    def test_profile_validation_errors_over_http(self):
        status, body = self._raw(
            "POST",
            "/api/sites/nope.example/profile",
            {"selectors": {"composer": ["#c"]}},
        )
        self.assertEqual(status, 400)
        self.assertIn("missing selector fields", body["error"])

        status, body = self._raw(
            "POST",
            "/api/sites/grok.com/profile",
            {"selectors": {"composer": []}},
        )
        self.assertEqual(status, 400)
        self.assertIn("composer", body["error"])

        status, body = self._raw(
            "POST",
            "/api/sites/grok.com/profile",
            {"selectors": {"composer": [123]}},
        )
        self.assertEqual(status, 400)

        status, body = self._raw(
            "POST", "/api/sites/grok.com/profile", {"nope": {}}
        )
        self.assertEqual(status, 400)

        with self.assertRaises(BridgeError) as caught:
            self.client.set_site_profile("grok.com", {"composer": []})
        self.assertEqual(caught.exception.status, 400)

    def test_test_endpoint_unknown_host_404(self):
        status, _body = self._raw(
            "POST", "/api/sites/test", {"host": "nope.example"}
        )
        self.assertEqual(status, 404)
        with self.assertRaises(BridgeError) as caught:
            self.client.test_site("nope.example")
        self.assertEqual(caught.exception.status, 404)
        status, _body = self._raw("POST", "/api/sites/test", {})
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
