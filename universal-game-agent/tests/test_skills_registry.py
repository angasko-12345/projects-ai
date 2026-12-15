"""Unit tests for the local Tier 2 skill registry."""

try:
    from . import _bootstrap  # noqa: F401 - sys.path bootstrap side effect
except ImportError:
    import _bootstrap  # noqa: F401

import json
import tempfile
import unittest
from pathlib import Path

from agent.skills import (
    BUILTIN_SKILLS,
    DEFAULT_REGISTRY_PATH,
    REGISTRY_VERSION,
    SkillEntry,
    load_registry,
    match_skill,
    register_skill,
    remove_skill,
)


class TestSkillEntry(unittest.TestCase):
    def test_checkpoint_path_is_product_relative(self):
        entry = SkillEntry("demo", "checkpoints/demo.pt")
        self.assertEqual(
            entry.checkpoint_path, DEFAULT_REGISTRY_PATH.parents[1] / "checkpoints" / "demo.pt"
        )
        absolute = Path(tempfile.gettempdir()) / "demo.pt"
        self.assertEqual(SkillEntry("demo", str(absolute)).checkpoint_path, absolute)

    def test_validates_names_and_parallel_action_lists(self):
        for kwargs in (
            {"name": "", "checkpoint": "x.pt"},
            {"name": "demo", "checkpoint": ""},
            {"name": "demo", "checkpoint": "x.pt", "patterns": "not-a-list"},
            {
                "name": "demo",
                "checkpoint": "x.pt",
                "action_map": [("a",)],
                "action_names": ("a", "b"),
            },
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    SkillEntry(**kwargs)

    def test_dict_round_trip(self):
        entry = SkillEntry(
            "demo",
            "checkpoints/demo.pt",
            patterns=("demo.html",),
            titles=("Demo",),
            url_prefixes=("https://example.test/",),
            keys=("ArrowLeft",),
            action_map=((), ("ArrowLeft",)),
            action_names=("NOOP", "LEFT"),
        )
        self.assertEqual(SkillEntry.from_dict(entry.to_dict()), entry)


class TestRegistryFile(unittest.TestCase):
    def _path(self, tmp):
        return Path(tmp) / "skills.json"

    def test_missing_file_returns_builtins(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = load_registry(self._path(tmp))
        self.assertEqual(registry.entries, BUILTIN_SKILLS)
        self.assertIsNotNone(registry.by_name("tetris"))
        self.assertIsNotNone(registry.by_name("breakout"))

    def test_register_load_match_remove(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._path(tmp)
            entry = SkillEntry(
                "demo",
                "checkpoints/demo.pt",
                patterns=("demo.html",),
                titles=("Demo Game",),
                url_prefixes=("https://example.test/demo",),
                keys=("ArrowLeft",),
                action_map=((), ("ArrowLeft",)),
            )
            self.assertEqual(register_skill(entry, path), path)
            registry = load_registry(path)
            self.assertEqual(registry.by_name("demo"), entry)

            self.assertEqual(
                match_skill("https://example.test/demo/play", registry=registry), entry
            )
            self.assertEqual(
                match_skill("https://other.test/path/demo.html", registry=registry), entry
            )
            self.assertEqual(match_skill("https://other.test/", "Demo Game", registry), entry)
            self.assertIsNone(match_skill("https://other.test/nothing", registry=registry))

            self.assertTrue(remove_skill("demo", path))
            self.assertFalse(remove_skill("demo", path))
            self.assertIsNone(load_registry(path).by_name("demo"))

    def test_url_prefix_beats_pattern(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._path(tmp)
            register_skill(
                SkillEntry("pattern", "a.pt", patterns=("*demo*",)),
                path,
            )
            register_skill(
                SkillEntry("prefix", "b.pt", url_prefixes=("https://example.test/demo",)),
                path,
            )
            matched = match_skill("https://example.test/demo/play", registry=load_registry(path))
        self.assertEqual(matched.name, "prefix")

    def test_register_replaces_by_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._path(tmp)
            register_skill(SkillEntry("demo", "a.pt"), path)
            register_skill(SkillEntry("demo", "b.pt"), path)
            registry = load_registry(path)
        self.assertEqual(registry.by_name("demo").checkpoint, "b.pt")

    def test_register_without_replace_rejects_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._path(tmp)
            register_skill(SkillEntry("demo", "a.pt"), path)
            with self.assertRaises(ValueError):
                register_skill(SkillEntry("demo", "b.pt"), path, replace=False)

    def test_builtin_cannot_be_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                remove_skill("tetris", self._path(tmp))

    def test_malformed_registry_reports_the_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._path(tmp)
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(ValueError) as raised:
                load_registry(path)
            self.assertIn(str(path), str(raised.exception))

    def test_wrong_version_and_shape_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._path(tmp)
            for payload in (
                {"version": REGISTRY_VERSION + 1, "skills": []},
                {"version": REGISTRY_VERSION, "skills": "nope"},
                [],
            ):
                path.write_text(json.dumps(payload), encoding="utf-8")
                with self.subTest(payload=payload):
                    with self.assertRaises(ValueError):
                        load_registry(path)

    def test_registry_shadows_builtin_by_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._path(tmp)
            register_skill(SkillEntry("tetris", "checkpoints/custom_tetris.pt"), path)
            registry = load_registry(path)
        self.assertEqual(registry.by_name("tetris").checkpoint, "checkpoints/custom_tetris.pt")
        self.assertEqual(len([e for e in registry.entries if e.name == "tetris"]), 1)

    def test_default_registry_is_local_and_gitignored_sibling(self):
        self.assertEqual(DEFAULT_REGISTRY_PATH.name, "skills.json")
        self.assertEqual(DEFAULT_REGISTRY_PATH.parent.name, "checkpoints")


if __name__ == "__main__":
    unittest.main()
