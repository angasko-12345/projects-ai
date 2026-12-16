"""Static fixture checks for the deterministic Jumper page.

Pure stdlib string checks only: no browser, no network, no Playwright.
"""

try:
    from . import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect
except ImportError:  # run as script or discovered top-level: no package context
    import _bootstrap  # noqa: F401

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JUMPER_HTML = ROOT / "games" / "web" / "jumper.html"

PHYSICS_CONSTANTS = (
    "WIDTH",
    "HEIGHT",
    "GROUND_Y",
    "GROUND_H",
    "PLAYER_X",
    "PLAYER_W",
    "PLAYER_H",
    "WORLD_SPEED",
    "GRAVITY",
    "JUMP_VELOCITY",
    "TICK_MS",
    "STRIPE_W",
    "BG_STRIPE_W",
    "SPIKE_MIN_W",
    "SPIKE_MAX_W",
    "SPIKE_MIN_H",
    "SPIKE_MAX_H",
    "FIRST_SPAWN_IN",
    "FIRST_SPAWN_JITTER",
    "SPAWN_MIN_GAP",
    "SPAWN_MAX_GAP",
    "SCORE_DIVISOR",
)

UGA_SURFACE = (
    "state",
    "score",
    "jumps",
    "done",
    "speed",
    "act",
    "step",
    "reset",
    "setPaused",
    "seed",
    "obstacles",
)


class TestJumperFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = JUMPER_HTML.read_bytes() if JUMPER_HTML.exists() else b""
        cls.text = cls.raw.decode("ascii", errors="replace")

    def test_file_exists_nonempty_and_ascii(self):
        self.assertTrue(JUMPER_HTML.is_file(), f"missing fixture: {JUMPER_HTML}")
        self.assertGreater(len(self.raw), 0)
        try:
            self.raw.decode("ascii")
        except UnicodeDecodeError as exc:
            self.fail(f"jumper.html is not ASCII: {exc}")

    def test_canvas_and_hud_attributes(self):
        self.assertIn('width="320" height="180"', self.text)
        self.assertIn('data-score="0"', self.text)
        self.assertIn('data-jumps="0"', self.text)
        self.assertIn('data-gameover="0"', self.text)
        self.assertIn('data-speed="3"', self.text)
        for dataset_name in ("score", "jumps", "speed", "gameover"):
            self.assertIn(f"dataset.{dataset_name}", self.text)

    def test_fixed_tick_url_params_and_hints(self):
        self.assertIn("window.__uga", self.text)
        self.assertIn("function step(count)", self.text)
        self.assertIn("?seed=", self.text)
        self.assertIn('params.get("seed")', self.text)
        self.assertIn("?paused=1", self.text)
        self.assertIn('params.get("paused") === "1"', self.text)
        self.assertIn("SPACE to jump", self.text)
        self.assertIn('act("jump")', self.text)
        self.assertIn('"none"', self.text)

    def test_uga_surface(self):
        start = self.text.index("window.__uga = {")
        end = self.text.index("};", start)
        block = self.text[start:end]
        for name in UGA_SURFACE:
            self.assertRegex(
                block,
                rf"(?m)^\s*(?:{re.escape(name)}\s*:|{re.escape(name)}\s*,)",
                f"window.__uga is missing {name!r}",
            )

    def test_prevent_default_only_on_space_and_arrow_up(self):
        self.assertEqual(self.text.count("preventDefault"), 1)
        self.assertIn(
            'if (event.key === " " || event.key === "ArrowUp") event.preventDefault();',
            self.text,
        )

    def test_no_external_references(self):
        for marker in ("src=", "href=", "http://", "https://"):
            self.assertNotIn(marker, self.text)

    def test_physics_constants_declared_once_in_named_block(self):
        start_marker = "// --- Physics constants"
        end_marker = "// --- End physics constants ---"
        self.assertIn(start_marker, self.text)
        self.assertIn(end_marker, self.text)
        block = self.text.split(start_marker, 1)[1].split(end_marker, 1)[0]
        for name in PHYSICS_CONSTANTS:
            declaration = rf"\bconst\s+{re.escape(name)}\s*="
            self.assertEqual(
                len(re.findall(declaration, self.text)),
                1,
                f"{name} must be declared exactly once",
            )
            self.assertRegex(
                block,
                declaration,
                f"{name} must be declared inside the physics constants block",
            )
        self.assertIn("const WORLD_SPEED = 3;", block)


if __name__ == "__main__":
    unittest.main()
