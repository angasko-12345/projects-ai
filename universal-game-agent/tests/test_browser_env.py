"""Unit tests for the shared browser bridge (no real browser needed)."""

try:
    from . import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect
except ImportError:  # run as script or discovered top-level: no package context
    import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect

import struct
import unittest
import zlib
from unittest.mock import patch

import numpy as np

from environment.browser_env import (
    BrowserGameEnv,
    BrowserStateError,
    BrowserUnavailableError,
    Click,
    ClickSequence,
    KeyAction,
    Observation,
    decode_png,
    decode_png_numpy,
    launch_attempts,
)


class FakeDriver:
    def __init__(self, frame=None, dom=None, boxes=None, url="file:///game.html"):
        self.frame = np.zeros((40, 60, 3), dtype=np.uint8) if frame is None else frame
        self.dom = {"ok": True} if dom is None else dom
        self.boxes = boxes or {}
        self._url = url
        self.calls = []
        self.closed = False

    @property
    def url(self):
        return self._url

    def goto(self, url):
        self.calls.append(("goto", url))
        self._url = url

    def screenshot(self):
        self.calls.append(("screenshot",))
        return self.frame.copy()

    def evaluate(self, expression):
        self.calls.append(("evaluate", expression))
        return self.dom

    def click(self, x, y, button="left"):
        self.calls.append(("click", x, y, button))

    def key_down(self, key):
        self.calls.append(("key_down", key))

    def key_up(self, key):
        self.calls.append(("key_up", key))

    def wait(self, milliseconds):
        self.calls.append(("wait", milliseconds))

    def bounding_box(self, selector):
        self.calls.append(("bounding_box", selector))
        return self.boxes.get(selector)

    def close(self):
        self.closed = True


class TestObservation(unittest.TestCase):
    def test_valid_observation(self):
        obs = Observation(
            frame=np.zeros((8, 9, 3), dtype=np.uint8),
            dom_state={"a": 1},
            url="file:///x.html",
            step=2,
            ts_ms=12.5,
        )
        self.assertEqual(obs.frame.shape, (8, 9, 3))
        self.assertEqual(obs.dom_state, {"a": 1})

    def test_bad_frame_rejected(self):
        for frame in (
            np.zeros((8, 9), dtype=np.uint8),
            np.zeros((8, 9, 3), dtype=np.float32),
            np.zeros((8, 9, 4), dtype=np.uint8),
            "pixels",
        ):
            with self.assertRaises(ValueError, msg=repr(frame)):
                Observation(frame=frame)

    def test_bad_scalars_rejected(self):
        with self.assertRaises(ValueError):
            Observation(step=-1)
        with self.assertRaises(ValueError):
            Observation(step=True)
        with self.assertRaises(ValueError):
            Observation(ts_ms=-0.5)
        with self.assertRaises(ValueError):
            Observation(ts_ms=True)
        with self.assertRaises(ValueError):
            Observation(dom_state=["not", "a", "mapping"])


class TestActions(unittest.TestCase):
    def test_click_validation(self):
        self.assertEqual(Click(0.5, 0.25), Click(0.5, 0.25))
        for kwargs in (
            {"x": -0.1, "y": 0.5},
            {"x": 0.5, "y": 1.1},
            {"x": True, "y": 0.5},
            {"x": 0.5, "y": "0.5"},
        ):
            with self.assertRaises(ValueError, msg=repr(kwargs)):
                Click(**kwargs)
        with self.assertRaises(ValueError):
            Click(0.5, 0.5, button="wheel")
        with self.assertRaises(ValueError):
            Click(0.5, 0.5, delay_ms=-1)

    def test_click_sequence_normalizes(self):
        seq = ClickSequence(clicks=[Click(0.1, 0.2), Click(0.3, 0.4)], settle_ms=5)
        self.assertIsInstance(seq.clicks, tuple)
        self.assertEqual(len(seq.clicks), 2)
        with self.assertRaises(ValueError):
            ClickSequence(clicks=[(0.1, 0.2)])
        with self.assertRaises(ValueError):
            ClickSequence(settle_ms=-1)

    def test_key_action_empty_is_noop(self):
        self.assertEqual(KeyAction().keys, ())
        self.assertEqual(KeyAction(keys=[]).keys, ())
        self.assertEqual(KeyAction(keys=(), hold_ms=0).hold_ms, 0)

    def test_key_action_validation(self):
        with self.assertRaises(ValueError):
            KeyAction(keys=("a", ""))
        with self.assertRaises(ValueError):
            KeyAction(keys=(1,))
        with self.assertRaises(ValueError):
            KeyAction(keys=("a",), hold_ms=-1)


class TestBrowserGameEnv(unittest.TestCase):
    def _env(self, driver=None, **kwargs):
        driver = driver or FakeDriver()
        options = dict(viewport=(100, 50), driver=driver, capture_dom=False)
        options.update(kwargs)
        return BrowserGameEnv("file:///game.html", **options), driver

    def test_default_viewport_is_desktop(self):
        env = BrowserGameEnv("file:///game.html", driver=FakeDriver(), capture_dom=False)
        self.assertEqual(env.viewport, (1280, 900))

    def test_reset_scrolls_selector_into_view(self):
        driver = FakeDriver(boxes={"#board": (0, 0, 200, 200)})
        env, _ = self._env(
            driver=driver,
            selector="#board",
            capture_dom=True,
            dom_extractor="() => ({})",
        )
        env.reset()
        scrolls = [
            call for call in driver.calls if call[0] == "evaluate" and "scrollIntoView" in call[1]
        ]
        self.assertEqual(len(scrolls), 1)
        self.assertIn("{block: 'center'", scrolls[0][1])

    def test_reset_and_step(self):
        env, driver = self._env()
        obs = env.reset()
        self.assertEqual(obs.step, 0)
        self.assertEqual(obs.frame.shape, (40, 60, 3))
        self.assertIsNone(obs.dom_state)
        self.assertEqual(driver.calls[0], ("goto", "file:///game.html"))
        obs = env.step(ClickSequence(clicks=(Click(0.5, 0.5),)))
        self.assertEqual(obs.step, 1)
        self.assertIn(("click", 50, 25, "left"), driver.calls)

    def test_seed_is_appended_to_url(self):
        env, driver = self._env()
        env.reset(seed=7)
        self.assertEqual(driver.calls[0], ("goto", "file:///game.html?seed=7"))

    def test_click_clamped_to_viewport(self):
        env, driver = self._env()
        env.execute(ClickSequence(clicks=(Click(1.0, 1.0),)))
        self.assertIn(("click", 99, 49, "left"), driver.calls)

    def test_selector_crops_frame_and_resolves_clicks(self):
        frame = np.arange(40 * 60 * 3, dtype=np.uint8).reshape(40, 60, 3)
        driver = FakeDriver(frame=frame, boxes={"#board": (10, 5, 20, 10)})
        env, _ = self._env(driver=driver, selector="#board")
        obs = env.observe()
        self.assertEqual(obs.frame.shape, (10, 20, 3))
        np.testing.assert_array_equal(obs.frame, frame[5:15, 10:30])
        env.execute(ClickSequence(clicks=(Click(0.5, 0.5),)))
        self.assertIn(("click", 20, 10, "left"), driver.calls)

    def test_missing_selector_raises(self):
        env, _ = self._env(selector="#board")
        with self.assertRaises(BrowserStateError):
            env.observe()
        with self.assertRaises(BrowserStateError):
            env.execute(ClickSequence(clicks=(Click(0.5, 0.5),)))

    def test_capture_switches(self):
        driver = FakeDriver(frame=np.zeros((10, 10, 3), dtype=np.uint8), dom={"value": 3})
        env, _ = self._env(
            driver=driver,
            capture_pixels=False,
            capture_dom=True,
            dom_extractor="() => ({value: 3})",
        )
        obs = env.observe()
        self.assertIsNone(obs.frame)
        self.assertEqual(obs.dom_state, {"value": 3})
        self.assertIn(("evaluate", "() => ({value: 3})"), driver.calls)
        with self.assertRaises(ValueError):
            BrowserGameEnv("file:///x.html", driver=driver, capture_pixels=False, capture_dom=False)

    def test_callable_dom_extractor(self):
        env, driver = self._env(capture_dom=True, dom_extractor=lambda d: {"url": d.url})
        self.assertEqual(env.observe().dom_state, {"url": "file:///game.html"})

    def test_non_mapping_dom_state_rejected(self):
        env, _ = self._env(capture_dom=True, dom_extractor=lambda d: ["not", "a", "mapping"])
        with self.assertRaises(BrowserStateError):
            env.observe()

    def test_key_action_down_hold_up(self):
        env, driver = self._env()
        env.execute(KeyAction(keys=("Control", "a"), hold_ms=5))
        self.assertEqual(
            driver.calls,
            [
                ("key_down", "Control"),
                ("key_down", "a"),
                ("wait", 5),
                ("key_up", "a"),
                ("key_up", "Control"),
            ],
        )
        driver.calls.clear()
        env.execute(KeyAction(keys=()))
        self.assertEqual(driver.calls, [])

    def test_click_delays_and_settle(self):
        env, driver = self._env()
        env.execute(
            ClickSequence(clicks=(Click(0.1, 0.2, delay_ms=3), Click(0.3, 0.4)), settle_ms=7)
        )
        self.assertEqual(
            driver.calls,
            [
                ("click", 10, 10, "left"),
                ("wait", 3),
                ("click", 30, 20, "left"),
                ("wait", 7),
            ],
        )

    def test_bad_action_rejected(self):
        env, _ = self._env()
        with self.assertRaises(ValueError):
            env.execute("click e2")
        with self.assertRaises(ValueError):
            env.execute(ClickSequence(clicks=(Click(0.5, 0.5),)).clicks[0])

    def test_close_is_idempotent(self):
        env, driver = self._env()
        env.close()
        self.assertTrue(driver.closed)
        env.close()
        with self.assertRaises(BrowserStateError):
            env.observe()

    def test_context_manager(self):
        driver = FakeDriver()
        with BrowserGameEnv("file:///game.html", driver=driver, capture_dom=False) as env:
            env.reset()
        self.assertTrue(driver.closed)

    def test_missing_playwright_raises_at_construction(self):
        with patch(
            "environment.browser_env._load_playwright",
            side_effect=BrowserUnavailableError("Playwright is not installed"),
        ):
            env = BrowserGameEnv("file:///game.html")
            with self.assertRaises(BrowserUnavailableError):
                env.observe()


class TestLaunchAttempts(unittest.TestCase):
    def test_falls_back_to_channels_without_chromium(self):
        self.assertEqual(
            launch_attempts(chromium_exists=False), [{"channel": "msedge"}, {"channel": "chrome"}]
        )

    def test_bundled_chromium_first_when_present(self):
        attempts = launch_attempts(chromium_exists=True)
        self.assertEqual(attempts[0], {})
        self.assertEqual(attempts[1:], [{"channel": "msedge"}, {"channel": "chrome"}])

    def test_explicit_options_come_first_and_dedupe(self):
        attempts = launch_attempts(
            chromium_exists=True, channel="chrome", executable_path="C:/edge.exe"
        )
        self.assertEqual(attempts[0], {"executable_path": "C:/edge.exe"})
        self.assertEqual(attempts[1], {"channel": "chrome"})
        self.assertNotIn({"channel": "chrome"}, attempts[2:])
        self.assertIn({"channel": "msedge"}, attempts)


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _encode_png(width, height, rows, filter_type=0, bpp=3):
    encoded = []
    previous = bytes(width * bpp)
    for row in rows:
        if filter_type == 0:
            filtered = row
        elif filter_type == 1:
            filtered = bytes(
                (row[i] - (row[i - bpp] if i >= bpp else 0)) & 0xFF for i in range(len(row))
            )
        elif filter_type == 4:
            filtered = bytes(
                (
                    row[i]
                    - _paeth(
                        row[i - bpp] if i >= bpp else 0,
                        previous[i],
                        previous[i - bpp] if i >= bpp else 0,
                    )
                )
                & 0xFF
                for i in range(len(row))
            )
        else:
            raise ValueError(filter_type)
        encoded.append(bytes([filter_type]) + filtered)
        previous = row
    raw = b"".join(encoded)

    def chunk(kind, data):
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


class TestPngDecoding(unittest.TestCase):
    ROWS = [bytes([255, 0, 0, 0, 255, 0, 0, 0, 255]), bytes([10, 20, 30, 40, 50, 60, 70, 80, 90])]

    def _expected(self):
        return np.array([list(self.ROWS[0]), list(self.ROWS[1])], dtype=np.uint8).reshape(2, 3, 3)

    def test_decoders_agree_on_plain_rows(self):
        data = _encode_png(3, 2, self.ROWS, filter_type=0)
        expected = self._expected()
        np.testing.assert_array_equal(decode_png_numpy(data), expected)
        np.testing.assert_array_equal(decode_png(data), expected)

    def test_numpy_decoder_handles_sub_and_paeth_filters(self):
        expected = self._expected()
        for filter_type in (1, 4):
            with self.subTest(filter_type=filter_type):
                data = _encode_png(3, 2, self.ROWS, filter_type=filter_type)
                np.testing.assert_array_equal(decode_png_numpy(data), expected)

    def test_rgba_is_flattened_to_rgb(self):
        raw = b"\x00" + bytes([1, 2, 3, 4])

        def chunk(kind, payload):
            return (
                struct.pack(">I", len(payload))
                + kind
                + payload
                + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
            )

        ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
        data = (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b"")
        )
        np.testing.assert_array_equal(
            decode_png_numpy(data), np.array([[[1, 2, 3]]], dtype=np.uint8)
        )

    def test_bad_png_rejected(self):
        with self.assertRaises(ValueError):
            decode_png_numpy(b"not a png")


if __name__ == "__main__":
    unittest.main()
