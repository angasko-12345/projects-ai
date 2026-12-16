"""Unit tests for ``agent.uga_config`` (JSON config, no network)."""

import tests._bootstrap  # noqa: F401

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from agent import uga_config
from agent.uga_config import UgaConfig


class TestDefaults(unittest.TestCase):
    def test_defaults(self):
        cfg = UgaConfig()
        self.assertEqual(cfg.mode, "zero")
        self.assertEqual(cfg.recent, [])
        self.assertIsNone(cfg.model_name)
        self.assertIsNone(cfg.api_base)
        self.assertEqual(cfg.timeout_s, 60.0)
        self.assertTrue(cfg.include_image)
        self.assertIsNone(cfg.registry)
        self.assertFalse(hasattr(cfg, "api_key"))


class TestConfigPath(unittest.TestCase):
    def test_env_override_wins(self):
        path = uga_config.config_path({"UGA_CONFIG": "somewhere/custom.json"})
        self.assertEqual(path, Path("somewhere/custom.json"))

    def test_default_under_home(self):
        path = uga_config.config_path({})
        self.assertEqual(path.name, "config.json")
        self.assertEqual(path.parent.name, ".uga")


class TestSaveLoad(unittest.TestCase):
    def test_roundtrip_in_temp_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "config.json"
            cfg = UgaConfig(mode="vlm", model_name="m1", timeout_s=12.5)
            uga_config.add_recent(cfg, "window", "My Game")
            returned = uga_config.save(cfg, path)
            self.assertEqual(returned, path)
            self.assertTrue(path.is_file())
            text = path.read_text(encoding="utf-8")
            self.assertTrue(text.endswith("\n"))
            loaded = uga_config.load(path)
            self.assertEqual(loaded.mode, "vlm")
            self.assertEqual(loaded.model_name, "m1")
            self.assertEqual(loaded.timeout_s, 12.5)
            self.assertEqual(loaded.recent[0]["value"], "My Game")
            self.assertEqual(loaded.recent[0]["kind"], "window")

    def test_save_is_sorted_two_space_json_without_tmp_left(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            uga_config.save(UgaConfig(mode="allow-vlm"), path)
            text = path.read_text(encoding="utf-8")
            data = json.loads(text)
            self.assertEqual(list(data), sorted(data))
            self.assertIn('\n  "', text)
            self.assertFalse(Path(str(path) + ".tmp").exists())

    def test_missing_file_is_defaults_without_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                cfg = uga_config.load(Path(tmp) / "absent.json")
            self.assertEqual(cfg, UgaConfig())
            self.assertEqual(err.getvalue(), "")

    def test_malformed_json_defaults_with_one_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text("{nope", encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                cfg = uga_config.load(path)
            self.assertEqual(cfg, UgaConfig())
            lines = [line for line in err.getvalue().splitlines() if line.strip()]
            self.assertEqual(len(lines), 1)

    def test_unknown_keys_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(
                json.dumps({"mode": "vlm", "surprise": 42, "other": {"x": 1}}),
                encoding="utf-8",
            )
            cfg = uga_config.load(path)
            self.assertEqual(cfg.mode, "vlm")
            self.assertFalse(hasattr(cfg, "surprise"))

    def test_handwritten_api_key_dropped_and_never_resaved(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(
                json.dumps({"mode": "zero", "api_key": "secret-key-123"}),
                encoding="utf-8",
            )
            cfg = uga_config.load(path)
            self.assertFalse(hasattr(cfg, "api_key"))
            uga_config.save(cfg, path)
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("api_key", text)
            self.assertNotIn("secret-key-123", text)
            self.assertNotIn("api_key", uga_config.describe(cfg))


class TestRecent(unittest.TestCase):
    def test_add_recent_dedupes_newest_first_and_caps(self):
        cfg = UgaConfig()
        uga_config.add_recent(cfg, "url", "https://a.test")
        uga_config.add_recent(cfg, "url", "https://b.test")
        uga_config.add_recent(cfg, "url", "https://a.test")
        self.assertEqual(
            [entry["value"] for entry in cfg.recent],
            ["https://a.test", "https://b.test"],
        )
        small = UgaConfig()
        for index in range(5):
            uga_config.add_recent(small, "window", f"Game {index}", limit=2)
        self.assertEqual(len(small.recent), 2)
        self.assertEqual(small.recent[0]["value"], "Game 4")

    def test_add_recent_rejects_bad_kind(self):
        with self.assertRaises(ValueError):
            uga_config.add_recent(UgaConfig(), "carrier-pigeon", "x")


class TestModeAndModel(unittest.TestCase):
    def test_remember_mode_validation(self):
        cfg = UgaConfig()
        self.assertIs(uga_config.remember_mode(cfg, "allow-vlm"), cfg)
        self.assertEqual(cfg.mode, "allow-vlm")
        with self.assertRaises(ValueError):
            uga_config.remember_mode(cfg, "turbo")

    def test_set_model_partial_updates(self):
        cfg = UgaConfig(model_name="old", timeout_s=60.0)
        result = uga_config.set_model(cfg, api_base="https://api.test", include_image=False)
        self.assertIs(result, cfg)
        self.assertEqual(cfg.model_name, "old")
        self.assertEqual(cfg.api_base, "https://api.test")
        self.assertEqual(cfg.timeout_s, 60.0)
        self.assertFalse(cfg.include_image)
        uga_config.set_model(cfg, model_name="new", timeout_s=5, registry="reg.json")
        self.assertEqual(cfg.model_name, "new")
        self.assertEqual(cfg.timeout_s, 5.0)
        self.assertEqual(cfg.registry, "reg.json")
        self.assertEqual(cfg.api_base, "https://api.test")

    def test_describe_is_json_serializable(self):
        cfg = UgaConfig(mode="vlm")
        uga_config.add_recent(cfg, "window", "Game")
        summary = uga_config.describe(cfg)
        encoded = json.dumps(summary)
        self.assertIn('"mode": "vlm"', encoded)
        self.assertNotIn("api_key", encoded)


if __name__ == "__main__":
    unittest.main()
