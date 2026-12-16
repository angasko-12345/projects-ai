"""Unit tests for the Step-0 onboarding probe (no live browser)."""

try:
    from . import _bootstrap  # noqa: F401 - sys.path bootstrap side effect
except ImportError:
    import _bootstrap  # noqa: F401

import unittest

import numpy as np

from environment.browser_env import BrowserGameEnv, Observation
from environment.ocr import OcrRegion
from environment.onboarding import (
    PLAYFIELD_PROBE,
    ActionFamily,
    PlayfieldProbe,
    TempoReport,
    discover_controls,
    focus_playfield,
    onboard,
    parse_control_hint,
    probe_playfield,
    probe_tempo,
)


class FakeDriver:
    """Minimal browser driver for the onboarding probe."""

    def __init__(
        self,
        *,
        probe=None,
        focus=False,
        box=None,
        frames=None,
        doms=None,
        scroll=None,
    ):
        self.probe = probe
        self.focus = focus
        self.box = box
        self.scroll = scroll
        self.frames = list(frames or [np.zeros((60, 80, 3), dtype=np.uint8)])
        self.doms = list(doms or [{"title": "Test", "text": "", "canvases": [], "elements": []}])
        self._dom_index = 0
        self.calls = []
        self._url = "https://example.test/game"

    @property
    def url(self):
        return self._url

    def goto(self, url):
        self.calls.append(("goto", url))
        self._url = url

    def screenshot(self):
        self.calls.append(("screenshot",))
        if len(self.frames) > 1:
            return self.frames.pop(0)
        return self.frames[0]

    def next_dom(self):
        index = min(self._dom_index, len(self.doms) - 1)
        self._dom_index += 1
        return self.doms[index]

    def evaluate(self, expression):
        self.calls.append(("evaluate", expression))
        if expression == PLAYFIELD_PROBE:
            return self.probe
        if "scrollIntoView" in expression:
            return self.scroll
        if "preventScroll" in expression:
            return {"found": True, "focused": self.focus}
        return self.next_dom()

    def click(self, x, y, button="left"):
        self.calls.append(("click", x, y, button))

    def mouse_down(self, x, y, button="left"):
        self.calls.append(("mouse_down", x, y, button))

    def mouse_move(self, x, y, steps=1):
        self.calls.append(("mouse_move", x, y, steps))

    def mouse_up(self, button="left"):
        self.calls.append(("mouse_up", button))

    def wheel(self, dx, dy):
        self.calls.append(("wheel", dx, dy))

    def key_down(self, key):
        self.calls.append(("key_down", key))

    def key_up(self, key):
        self.calls.append(("key_up", key))

    def wait(self, milliseconds):
        self.calls.append(("wait", milliseconds))

    def bounding_box(self, selector):
        self.calls.append(("bounding_box", selector))
        return self.box

    def expose_function(self, name, callback):
        self.calls.append(("expose_function", name))

    def add_init_script(self, script):
        self.calls.append(("add_init_script", script))

    def close(self):
        self.calls.append(("close",))


def make_env(driver, **kwargs):
    options = dict(
        viewport=(400, 300),
        driver=driver,
        capture_pixels=True,
        capture_dom=True,
        dom_extractor=lambda source: source.next_dom(),
    )
    options.update(kwargs)
    return BrowserGameEnv("https://example.test/game", **options)


def probe_payload(bbox=(10, 20, 200, 100), selector="#board", tag="canvas"):
    return {
        "selector": selector,
        "tag": tag,
        "id": selector.lstrip("#"),
        "bbox": list(bbox),
        "canvases": [list(bbox)],
    }


class TestProbePlayfield(unittest.TestCase):
    def test_reads_selector_and_bbox(self):
        driver = FakeDriver(probe=probe_payload())
        env = make_env(driver)
        probe = probe_playfield(env)
        self.assertIsInstance(probe, PlayfieldProbe)
        self.assertEqual(probe.selector, "#board")
        self.assertEqual(probe.bbox, (10.0, 20.0, 200.0, 100.0))
        self.assertEqual(probe.tag, "canvas")
        self.assertEqual(probe.canvases, ((10.0, 20.0, 200.0, 100.0),))

    def test_rejects_tiny_missing_and_malformed(self):
        for payload in (
            None,
            {},
            probe_payload(bbox=(0, 0, 50, 50)),
            {**probe_payload(), "selector": ""},
            {**probe_payload(), "bbox": [0, 0, "wide", 10]},
        ):
            with self.subTest(payload=payload):
                env = make_env(FakeDriver(probe=payload))
                self.assertIsNone(probe_playfield(env))


class TestFocusPlayfield(unittest.TestCase):
    def test_prefers_focus_when_it_sticks(self):
        driver = FakeDriver(focus=True, box=(100, 100, 200, 100))
        env = make_env(driver)
        probe = PlayfieldProbe("#board", (100, 100, 200, 100), tag="canvas")
        self.assertEqual(focus_playfield(env, probe), (True, "focus"))
        self.assertFalse(any(call[0] == "click" for call in driver.calls))

    def test_canvas_corner_click_not_centre(self):
        driver = FakeDriver(focus=False, box=(100, 100, 200, 100))
        env = make_env(driver)
        probe = PlayfieldProbe("#board", (100, 100, 200, 100), tag="canvas")
        self.assertEqual(focus_playfield(env, probe), (True, "canvas-corner-click"))
        clicks = [call for call in driver.calls if call[0] == "click"]
        self.assertEqual(clicks, [("click", 104, 104, "left")])

    def test_non_canvas_never_clicks(self):
        driver = FakeDriver(focus=False, box=(100, 100, 200, 100))
        env = make_env(driver)
        probe = PlayfieldProbe("#board", (100, 100, 200, 100), tag="div")
        self.assertEqual(focus_playfield(env, probe), (False, "none"))
        self.assertFalse(any(call[0] == "click" for call in driver.calls))


class TestProbeTempo(unittest.TestCase):
    def test_static_page_is_turn_based(self):
        frames = [np.zeros((60, 80, 3), dtype=np.uint8)] * 3
        env = make_env(FakeDriver(frames=frames))
        report = probe_tempo(env, checks=2, check_ms=5)
        self.assertIsInstance(report, TempoReport)
        self.assertEqual(report.tempo, "turn_based")
        self.assertEqual(report.window_ms, 10)
        self.assertEqual(report.source, "frame")
        self.assertEqual(report.deltas, (0.0, 0.0))
        waits = [call[1] for call in env.driver.calls if call[0] == "wait"]
        self.assertEqual(waits, [5, 5])

    def test_moving_page_is_real_time(self):
        frames = [
            np.zeros((60, 80, 3), dtype=np.uint8),
            np.full((60, 80, 3), 255, dtype=np.uint8),
            np.full((60, 80, 3), 255, dtype=np.uint8),
        ]
        env = make_env(FakeDriver(frames=frames))
        report = probe_tempo(env, checks=2, check_ms=5)
        self.assertEqual(report.tempo, "real_time")
        self.assertTrue(report.changed)

    def test_dom_fallback_without_pixels(self):
        doms = [{"text": "Moves: 0"}, {"text": "Moves: 0"}, {"text": "Moves: 1"}]
        env = make_env(FakeDriver(doms=doms), capture_pixels=False)
        report = probe_tempo(env, checks=2, check_ms=5)
        self.assertEqual(report.source, "dom")
        self.assertEqual(report.tempo, "real_time")
        self.assertEqual(report.deltas, (0.0, 1.0))

    def test_validates_window(self):
        env = make_env(FakeDriver())
        for kwargs in ({"checks": 0}, {"check_ms": 0}, {"threshold": -1.0}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    probe_tempo(env, **kwargs)


class TestDiscoverControls(unittest.TestCase):
    def test_keyboard_text_wins(self):
        hints = discover_controls({"text": "Use the arrow keys to move", "canvases": [[]]})
        self.assertEqual(hints.family, ActionFamily.KEYS)
        self.assertIn("ArrowLeft", hints.keys)

    def test_wasd_adds_letter_keys(self):
        hints = discover_controls({"text": "WASD or arrows"})
        for key in ("w", "a", "s", "d", "ArrowLeft"):
            self.assertIn(key, hints.keys)

    def test_canvas_without_text_is_canvas_grid(self):
        hints = discover_controls({"text": "", "canvases": [[0, 0, 10, 10]]})
        self.assertEqual(hints.family, ActionFamily.CANVAS_GRID)

    def test_clickable_elements_are_dom_clicks(self):
        hints = discover_controls(
            {"text": "Click a card", "elements": [{"text": "Play", "x": 0.5, "y": 0.5}]}
        )
        self.assertEqual(hints.family, ActionFamily.DOM_CLICKS)

    def test_empty_page_defaults_to_keys(self):
        self.assertEqual(discover_controls(None).family, ActionFamily.KEYS)

    def test_vlm_hint_overrides_heuristics(self):
        hints = discover_controls(
            {"text": "Use arrow keys"},
            vlm_hint={"family": "canvas_grid", "keys": ["ArrowLeft", "ArrowLeft"]},
        )
        self.assertEqual(hints.family, ActionFamily.CANVAS_GRID)
        self.assertEqual(hints.source, "vlm")
        self.assertEqual(hints.keys, ("ArrowLeft",))


class TestParseControlHint(unittest.TestCase):
    def test_mapping_and_phrase(self):
        self.assertEqual(parse_control_hint({"family": "keys"}).family, ActionFamily.KEYS)
        self.assertEqual(parse_control_hint("click the cards").family, ActionFamily.DOM_CLICKS)
        self.assertEqual(parse_control_hint("canvas grid").family, ActionFamily.CANVAS_GRID)
        phrase = parse_control_hint("press ArrowLeft or Space")
        self.assertEqual(phrase.family, ActionFamily.KEYS)
        self.assertEqual(phrase.keys, ("ArrowLeft", "Space"))

    def test_invalid_hints_are_ignored(self):
        for hint in (None, "", "no idea", {"family": "telepathy"}, {"family": 3}):
            with self.subTest(hint=hint):
                self.assertIsNone(parse_control_hint(hint))


class TestOnboard(unittest.TestCase):
    def test_sets_bbox_and_reports_no_step0_move(self):
        doms = [
            {"text": "Use arrow keys. Moves: 0", "canvases": [[10, 20, 200, 100]], "elements": []},
            {"text": "Use arrow keys. Moves: 0", "canvases": [[10, 20, 200, 100]], "elements": []},
            {"text": "Use arrow keys. Moves: 0", "canvases": [[10, 20, 200, 100]], "elements": []},
            {"text": "Use arrow keys. Moves: 0", "canvases": [[10, 20, 200, 100]], "elements": []},
        ]
        driver = FakeDriver(probe=probe_payload(), focus=False, box=(10, 20, 200, 100), doms=doms)
        env = make_env(driver)
        report = onboard(env, tempo_checks=2, check_ms=5)
        self.assertEqual(env.observation_bbox, (10.0, 20.0, 200.0, 100.0))
        self.assertEqual(report.focus_mode, "canvas-corner-click")
        self.assertEqual(report.step0_moves_delta, 0)
        self.assertEqual(report.tempo.tempo, "turn_based")
        self.assertEqual(report.controls.family, ActionFamily.KEYS)

    def test_reports_focus_that_moved_the_game(self):
        doms = [
            {"text": "Moves: 0", "canvases": [[10, 20, 200, 100]], "elements": []},
            {"text": "Moves: 1", "canvases": [[10, 20, 200, 100]], "elements": []},
            {"text": "Moves: 1", "canvases": [[10, 20, 200, 100]], "elements": []},
            {"text": "Moves: 1", "canvases": [[10, 20, 200, 100]], "elements": []},
        ]
        driver = FakeDriver(probe=probe_payload(), focus=False, box=(10, 20, 200, 100), doms=doms)
        env = make_env(driver)
        report = onboard(env, tempo_checks=2, check_ms=5)
        self.assertEqual(report.step0_moves_delta, 1)
        self.assertTrue(any("moves +1" in note for note in report.notes))

    def test_scrolls_playfield_and_uses_refreshed_bbox(self):
        doms = [{"text": "Use arrow keys. Moves: 0", "canvases": [], "elements": []}] * 6
        driver = FakeDriver(
            probe=probe_payload(bbox=(10, 220, 200, 100)),
            focus=False,
            box=(10, 220, 200, 100),
            doms=doms,
            scroll=[10.0, 5.0, 200.0, 100.0],
        )
        env = make_env(driver)
        report = onboard(env, tempo_checks=1, check_ms=5)
        self.assertEqual(env.observation_bbox, (10.0, 5.0, 200.0, 100.0))
        self.assertTrue(any("scrolled into view" in note for note in report.notes))

    def test_full_viewport_when_no_playfield(self):
        driver = FakeDriver(probe=None, doms=[{"text": "hello", "elements": []}])
        env = make_env(driver)
        report = onboard(env, tempo_checks=1, check_ms=5)
        self.assertIsNone(report.playfield)
        self.assertIsNone(env.observation_bbox)
        self.assertEqual(report.focus_mode, "none")
        self.assertTrue(any("full viewport" in note for note in report.notes))


class _DesktopLikeEnv:
    """DOM-free env stand-in: observations carry a frame and no DOM state."""

    supports_dom = False

    def __init__(self):
        self.frame = np.zeros((60, 80, 3), dtype=np.uint8)
        self.observation_bbox = None
        self.executed = []

    def observe(self):
        return Observation(frame=self.frame, dom_state=None)

    def execute(self, action):
        self.executed.append(action)

    def wait(self, ms):
        pass


class _RaisingAbort:
    def __init__(self):
        self.checks = 0

    def check(self):
        self.checks += 1
        raise RuntimeError("user aborted")


class TestOnboardOcrAndAbort(unittest.TestCase):
    def test_injected_ocr_fills_ocr_text_and_controls(self):
        env = _DesktopLikeEnv()
        seen_frames = []

        def fake_ocr(frame):
            seen_frames.append(frame)
            return [
                OcrRegion("WASD to move", 0, 0, 40, 10, 0.9),
                OcrRegion("Score 10", 0, 20, 40, 10, 0.8),
            ]

        report = onboard(env, tempo_checks=1, check_ms=1, ocr=fake_ocr)
        self.assertEqual(seen_frames, [env.frame])
        self.assertEqual(report.ocr_text, ("WASD to move", "Score 10"))
        for key in ("w", "a", "s", "d"):
            self.assertIn(key, report.controls.keys)

    def test_ocr_none_result_is_not_an_error(self):
        env = _DesktopLikeEnv()
        report = onboard(env, tempo_checks=1, check_ms=1, ocr=lambda frame: None)
        self.assertEqual(report.ocr_text, ())
        self.assertEqual(report.controls.family, ActionFamily.KEYS)

    def test_default_ocr_text_is_empty(self):
        env = _DesktopLikeEnv()
        report = onboard(env, tempo_checks=1, check_ms=1)
        self.assertEqual(report.ocr_text, ())

    def test_abort_check_raising_propagates_out_of_onboard(self):
        env = _DesktopLikeEnv()
        abort = _RaisingAbort()
        with self.assertRaises(RuntimeError):
            onboard(env, tempo_checks=1, check_ms=1, abort=abort)
        self.assertGreaterEqual(abort.checks, 1)

    def test_abort_check_raising_propagates_out_of_probe_tempo(self):
        env = _DesktopLikeEnv()
        with self.assertRaises(RuntimeError):
            probe_tempo(env, checks=2, check_ms=1, abort=_RaisingAbort())


if __name__ == "__main__":
    unittest.main()
