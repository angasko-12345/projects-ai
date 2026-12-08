import json
import unittest
from pathlib import Path

PRODUCT_ROOT = Path(__file__).resolve().parent.parent
EXTENSION_DIR = PRODUCT_ROOT / "extension"
FORBIDDEN_PERMISSIONS = {"cookies", "debugger", "scripting", "nativeMessaging"}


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
            self.manifest.get("host_permissions"), ["http://127.0.0.1:8765/*"]
        )

    def test_no_content_scripts_or_forbidden_permissions(self):
        self.assertNotIn("content_scripts", self.manifest)
        permissions = set(self.manifest.get("permissions") or [])
        self.assertTrue(
            permissions.isdisjoint(FORBIDDEN_PERMISSIONS),
            f"manifest grants forbidden permissions: {permissions & FORBIDDEN_PERMISSIONS}",
        )

    def test_side_panel_default_path_exists(self):
        side_panel = self.manifest.get("side_panel") or {}
        default_path = side_panel.get("default_path")
        self.assertTrue(default_path, "manifest side_panel.default_path is missing")
        target = EXTENSION_DIR / str(default_path)
        self.assertTrue(target.is_file(), f"side panel file does not exist: {target}")

    def test_no_innerhtml_in_extension_or_gui_scripts(self):
        for path in (
            EXTENSION_DIR / "sidepanel.js",
            PRODUCT_ROOT / "agent_bridge" / "static" / "app.js",
        ):
            self.assertTrue(path.is_file(), f"missing script file: {path}")
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("innerHTML", text, f"{path} must not use innerHTML")


if __name__ == "__main__":
    unittest.main()
