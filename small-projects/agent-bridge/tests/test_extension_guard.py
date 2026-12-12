import json
import unittest
from pathlib import Path

PRODUCT_ROOT = Path(__file__).resolve().parent.parent
EXTENSION_DIR = PRODUCT_ROOT / "extension"
FORBIDDEN_PERMISSIONS = {"cookies", "debugger", "nativeMessaging"}
# scripting + activeTab are granted deliberately (PR1): the background worker
# uses scripting.executeScript only to (re)inject content.js into a tab when
# the user toggles Auto-relay ON there or the tab lost its script after an
# extension reload. Injection never enables relay by itself.
CHAT_HOSTS = [
    "https://chatgpt.com/*",
    "https://claude.ai/*",
    "https://aistudio.google.com/*",
    "https://gemini.google.com/*",
    "https://grok.com/*",
    "https://www.perplexity.ai/*",
    "https://*.perplexity.ai/*",
    "https://chat.deepseek.com/*",
    "https://chat.mistral.ai/*",
    "https://copilot.microsoft.com/*",
    "https://qwen.ai/*",
    "https://huggingface.co/*",
    "https://*.huggingface.co/*",
]
SELECTOR_FIELDS = [
    "assistantMessage",
    "composer",
    "sendButton",
    "streamingIndicator",
    "loginMarker",
    "captchaMarker",
]


class ExtensionGuardTests(unittest.TestCase):
    def setUp(self):
        self.manifest_path = EXTENSION_DIR / "manifest.json"
        self.assertTrue(
            self.manifest_path.is_file(), f"missing extension manifest: {self.manifest_path}"
        )
        self.manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))

    def test_manifest_version_and_host_permissions(self):
        self.assertEqual(self.manifest.get("manifest_version"), 3)
        self.assertEqual(
            self.manifest.get("host_permissions"),
            ["http://127.0.0.1:6767/*"] + CHAT_HOSTS,
        )

    def test_content_scripts_only_on_chat_sites(self):
        scripts = self.manifest.get("content_scripts") or []
        self.assertEqual(len(scripts), 1)
        self.assertEqual(scripts[0].get("matches"), CHAT_HOSTS)
        self.assertEqual(scripts[0].get("js"), ["content.js"])
        self.assertTrue((EXTENSION_DIR / "content.js").is_file())
        permissions = set(self.manifest.get("permissions") or [])
        self.assertTrue(
            permissions.isdisjoint(FORBIDDEN_PERMISSIONS),
            f"manifest grants forbidden permissions: {permissions & FORBIDDEN_PERMISSIONS}",
        )

    def test_selectors_live_in_editable_json_not_code(self):
        selectors_path = EXTENSION_DIR / "selectors.json"
        self.assertTrue(selectors_path.is_file(), "selectors.json is missing")
        selectors = json.loads(selectors_path.read_text(encoding="utf-8"))
        for host in ("chatgpt.com", "claude.ai", "aistudio.google.com", "gemini.google.com"):
            site = selectors.get(host) or {}
            for field in SELECTOR_FIELDS:
                candidates = site.get(field)
                self.assertTrue(
                    isinstance(candidates, list) and candidates,
                    f"selectors.json[{host}][{field}] must be a non-empty list",
                )
        content_js = (EXTENSION_DIR / "content.js").read_text(encoding="utf-8")
        self.assertNotIn("data-message-author-role", content_js)
        self.assertNotIn(".font-claude-message", content_js)
        self.assertNotIn("document.cookie", content_js)

    def test_relay_safety_markers(self):
        content_js = (EXTENSION_DIR / "content.js").read_text(encoding="utf-8")
        self.assertIn("captchaMarker", content_js)
        self.assertIn("loginMarker", content_js)
        background_js = (EXTENSION_DIR / "background.js").read_text(encoding="utf-8")
        self.assertIn("DEFAULT_COOLDOWN_SEC = 8", background_js)
        self.assertIn("autoDiscardable", background_js)
        self.assertIn("panel-kill-all", background_js)
        self.assertIn('"tab:" + site.sitekey', background_js)
        panel_html = (EXTENSION_DIR / "sidepanel.html").read_text(encoding="utf-8")
        self.assertIn("secondary Google account", panel_html)

    def test_auto_send_gate_fail_closed(self):
        background_js = (EXTENSION_DIR / "background-relay.js").read_text(encoding="utf-8")
        self.assertIn("conv.auto_relay === true && conv.auto_send === true", background_js)
        self.assertIn("autoSend: true", background_js)
        content_js = (EXTENSION_DIR / "content.js").read_text(encoding="utf-8")
        self.assertIn("message.autoSend !== true", content_js)

    def test_side_panel_default_path_exists(self):
        side_panel = self.manifest.get("side_panel") or {}
        default_path = side_panel.get("default_path")
        self.assertTrue(default_path, "manifest side_panel.default_path is missing")
        target = EXTENSION_DIR / str(default_path)
        self.assertTrue(target.is_file(), f"side panel file does not exist: {target}")

    def test_no_innerhtml_in_extension_or_gui_scripts(self):
        for path in (
            EXTENSION_DIR / "sidepanel.js",
            EXTENSION_DIR / "content.js",
            EXTENSION_DIR / "background.js",
            PRODUCT_ROOT / "agent_bridge" / "static" / "app.js",
        ):
            self.assertTrue(path.is_file(), f"missing script file: {path}")
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("innerHTML", text, f"{path} must not use innerHTML")


if __name__ == "__main__":
    unittest.main()
