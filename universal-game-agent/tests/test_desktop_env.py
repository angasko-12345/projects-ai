"""Unit tests for the native desktop bridge (fake driver, no real window)."""

try:
    from . import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect
except ImportError:  # run as script or discovered top-level: no package context
    import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect

import sys
import types
import unittest
import unittest.mock
from types import SimpleNamespace

import numpy as np

from agent.web_game_agent import TurnMemory
from environment.browser_env import (
    Click,
    ClickSequence,
    KeyAction,
    MouseDelta,
    MouseDrag,
    Observation,
    ScrollAction,
)
from environment.desktop_env import (
    DesktopDriver,
    DesktopGameEnv,
    DesktopUnavailableError,
    DesktopWindowNotFoundError,
    ForegroundLostError,
    absolute_mouse_coords,
    bgra_buffer_to_rgb,
    client_rect_to_screen,
    desktop_available,
    dib_header_args,
    scancode_for,
    select_window,
)
from environment.onboarding import ActionFamily, onboard


class FakeDesktopDriver:
    """Recording fake for the ``DesktopDriver`` surface.

    Guarded emissions raise :class:`ForegroundLostError` before recording
    anything when ``foreground`` is False, mirroring the real driver's
    foreground lock. Unguarded cleanup releases (``key_up`` /
    ``mouse_button(..., guarded=False)``) still record. There is
    deliberately no ``evaluate`` method: a desktop env has no DOM probe.
    """

    def __init__(
        self,
        frame=None,
        *,
        frames=None,
        rect=(100, 50, 800, 600),
        foreground=True,
        focus_result=True,
    ):
        self.frame = np.zeros((48, 64, 3), dtype=np.uint8) if frame is None else frame
        self._frames = list(frames) if frames is not None else None
        self._rect = tuple(rect)
        self.foreground = foreground
        self.focus_result = focus_result
        self.calls = []
        self.hwnd = None
        self.closed = False
        self.held_keys = []
        self.held_buttons = []

    def _check_foreground(self):
        if not self.foreground:
            raise ForegroundLostError("fake window is not the foreground window")

    def attach(self):
        self.calls.append(("attach",))
        self.hwnd = 4242
        return self.hwnd

    def focus(self):
        self.calls.append(("focus",))
        return self.focus_result

    def client_rect(self):
        self.calls.append(("client_rect",))
        return self._rect

    def capture(self):
        self.calls.append(("capture",))
        if self._frames:
            if len(self._frames) > 1:
                return self._frames.pop(0)
            return self._frames[0]
        return self.frame

    def wait(self, ms):
        self.calls.append(("wait", ms))

    def key_down(self, key):
        self._check_foreground()
        self.calls.append(("key_down", key))
        if key not in self.held_keys:
            self.held_keys.append(key)

    def key_up(self, key, *, guarded=True):
        if guarded:
            self._check_foreground()
        self.calls.append(("key_up", key, guarded))
        if key in self.held_keys:
            self.held_keys.remove(key)

    def mouse_move_relative(self, dx, dy):
        self._check_foreground()
        self.calls.append(("mouse_move_relative", dx, dy))

    def mouse_move_absolute(self, x, y):
        self._check_foreground()
        self.calls.append(("mouse_move_absolute", x, y))

    def mouse_button(self, button, down, *, guarded=True):
        if guarded:
            self._check_foreground()
        elif down:
            raise ValueError("guarded=False can never press a button")
        self.calls.append(("mouse_button", button, down, guarded))
        if down:
            if button not in self.held_buttons:
                self.held_buttons.append(button)
        elif button in self.held_buttons:
            self.held_buttons.remove(button)

    def release_all(self):
        self.calls.append(("release_all",))
        for key in reversed(list(self.held_keys)):
            self.key_up(key, guarded=False)
        for button in reversed(list(self.held_buttons)):
            self.mouse_button(button, False, guarded=False)

    def mouse_click(self, x, y, button="left"):
        self._check_foreground()
        self.calls.append(("mouse_click", x, y, button))

    def mouse_wheel(self, dx, dy):
        if not dx and not dy:
            return
        self._check_foreground()
        self.calls.append(("mouse_wheel", dx, dy))

    def close(self):
        self.calls.append(("close",))
        self.hwnd = None
        self.closed = True


def _solid(value):
    return np.full((48, 64, 3), value, dtype=np.uint8)


def _make_env(driver=None, title="Fake Window", **kwargs):
    driver = driver if driver is not None else FakeDesktopDriver()
    return DesktopGameEnv(title, driver=driver, **kwargs), driver


class TestPureHelpers(unittest.TestCase):
    def test_bgra_buffer_to_rgb_channel_order_and_rows(self):
        # 2x2 top-down BGRA: row0 = top-left (B10 G20 R30), top-right (1,2,3);
        # row1 = bottom-left (B200 G100 R50), bottom-right black.
        buffer = bytes(
            [
                10,
                20,
                30,
                255,
                1,
                2,
                3,
                4,
                200,
                100,
                50,
                255,
                0,
                0,
                0,
                255,
            ]
        )
        rgb = bgra_buffer_to_rgb(buffer, 2, 2)
        self.assertEqual(rgb.shape, (2, 2, 3))
        self.assertEqual(rgb.dtype, np.uint8)
        # BGRA -> RGB: channels reversed, alpha dropped.
        self.assertEqual(tuple(rgb[0, 0]), (30, 20, 10))
        self.assertEqual(tuple(rgb[0, 1]), (3, 2, 1))
        # Rows are top-down as stored: the bottom-left pixel stays at [1, 0].
        self.assertEqual(tuple(rgb[1, 0]), (50, 100, 200))
        self.assertEqual(tuple(rgb[1, 1]), (0, 0, 0))

    def test_dib_header_args_negative_height_is_top_down(self):
        self.assertEqual(dib_header_args(800, 600), (800, -600, 32, 0))

    def test_client_rect_to_screen(self):
        self.assertEqual(client_rect_to_screen((0, 0, 800, 600), (100, 50)), (100, 50, 800, 600))
        # Non-zero left/top shrink the reported size; origin is the screen point.
        self.assertEqual(client_rect_to_screen((10, 20, 810, 620), (100, 50)), (100, 50, 800, 600))
        self.assertEqual(client_rect_to_screen((5, 7, 105, 57), (200, 300)), (200, 300, 100, 50))

    def test_absolute_mouse_coords_multi_monitor_origin(self):
        desk = (-1920, 0, 3840, 1080)
        rect = (0, 0, 1920, 1080)  # right-hand monitor starting at x=0
        x, y = absolute_mouse_coords(0.0, 0.0, rect, desk)
        # Screen x=0 is halfway across the virtual desktop, not zero.
        self.assertAlmostEqual(x, 32768, delta=16)
        self.assertEqual(y, 0)
        self.assertNotEqual(x, 0)
        x1, y1 = absolute_mouse_coords(1.0, 1.0, rect, desk)
        self.assertTrue(0 <= x1 <= 65535)
        self.assertTrue(0 <= y1 <= 65535)
        self.assertEqual((x1, y1), (65535, 65535))

    def test_absolute_mouse_coords_clamps_and_stays_in_range(self):
        desk = (-1920, 0, 3840, 1080)
        rect = (0, 0, 1920, 1080)
        for point in ((0.0, 0.0), (1.0, 1.0), (0.5, 0.5), (-0.5, 1.5), (1.5, -0.25)):
            with self.subTest(point=point):
                x, y = absolute_mouse_coords(point[0], point[1], rect, desk)
                self.assertTrue(0 <= x <= 65535)
                self.assertTrue(0 <= y <= 65535)
        # Out-of-range inputs clamp to the same result as the nearest corner.
        self.assertEqual(
            absolute_mouse_coords(-1.0, 2.0, rect, desk),
            absolute_mouse_coords(0.0, 1.0, rect, desk),
        )
        self.assertEqual(
            absolute_mouse_coords(2.0, -1.0, rect, desk),
            absolute_mouse_coords(1.0, 0.0, rect, desk),
        )

    def test_absolute_mouse_coords_single_monitor(self):
        desk = (0, 0, 1920, 1080)
        rect = (0, 0, 1920, 1080)
        self.assertEqual(absolute_mouse_coords(0.0, 0.0, rect, desk), (0, 0))
        self.assertEqual(absolute_mouse_coords(1.0, 1.0, rect, desk), (65535, 65535))
        x, y = absolute_mouse_coords(0.5, 0.5, rect, desk)
        self.assertAlmostEqual(x, 32768, delta=1)
        self.assertAlmostEqual(y, 32768, delta=1)

    def test_absolute_mouse_coords_degenerate_rect_never_divides_by_zero(self):
        desk = (0, 0, 1920, 1080)
        # Width 1: x collapses to the single column for every normalized x.
        left = absolute_mouse_coords(0.0, 0.5, (100, 50, 1, 600), desk)
        right = absolute_mouse_coords(1.0, 0.5, (100, 50, 1, 600), desk)
        self.assertEqual(left[0], right[0])
        self.assertTrue(0 <= left[0] <= 65535)
        # Height 1 and a zero-size rect collapse the same way.
        top = absolute_mouse_coords(0.5, 0.0, (100, 50, 600, 1), desk)
        bottom = absolute_mouse_coords(0.5, 1.0, (100, 50, 600, 1), desk)
        self.assertEqual(top[1], bottom[1])
        for x, y in (absolute_mouse_coords(0.5, 0.5, (100, 50, 0, 0), desk),):
            self.assertTrue(0 <= x <= 65535)
            self.assertTrue(0 <= y <= 65535)

    def test_scancode_for(self):
        self.assertEqual(scancode_for("ArrowLeft"), (0x4B, True))
        self.assertEqual(scancode_for("a"), (0x1E, False))
        self.assertEqual(scancode_for("A"), (0x1E, False))
        self.assertEqual(scancode_for(" "), (0x39, False))
        self.assertEqual(scancode_for("Enter"), (0x1C, False))
        self.assertEqual(scancode_for("Space"), (0x39, False))
        with self.assertRaises(ValueError):
            scancode_for("NotAKey")

    def test_select_window_exact_wins_over_substring(self):
        candidates = [(1, "Pong"), (2, "Pong Deluxe")]
        self.assertEqual(select_window(candidates, "Pong"), 1)

    def test_select_window_unique_case_insensitive_substring(self):
        candidates = [(1, "My Game Window"), (2, "Something Else")]
        self.assertEqual(select_window(candidates, "game window"), 1)
        self.assertEqual(select_window(candidates, "GAME"), 1)

    def test_select_window_no_match_lists_visible_titles(self):
        candidates = [(1, "Alpha"), (2, "Beta")]
        with self.assertRaises(DesktopWindowNotFoundError) as caught:
            select_window(candidates, "Gamma")
        message = str(caught.exception)
        self.assertIn("Gamma", message)
        self.assertIn("Alpha", message)

    def test_select_window_multiple_matches_lists_every_title(self):
        candidates = [(1, "Pong One"), (2, "Pong Two"), (3, "Other")]
        with self.assertRaises(DesktopWindowNotFoundError) as caught:
            select_window(candidates, "Pong")
        message = str(caught.exception)
        self.assertIn("Pong One", message)
        self.assertIn("Pong Two", message)

    def test_select_window_empty_needle(self):
        with self.assertRaises(ValueError):
            select_window([(1, "Pong")], "")


class TestOffWindowsGuard(unittest.TestCase):
    def test_desktop_unavailable_when_platform_is_not_win32(self):
        with unittest.mock.patch.object(sys, "platform", "linux"):
            self.assertFalse(desktop_available())
            with self.assertRaises(DesktopUnavailableError):
                DesktopDriver("x")
            # DesktopGameEnv creates its real driver lazily, so the guard
            # fires when the env first needs the driver (reset/driver).
            env = DesktopGameEnv("x")
            with self.assertRaises(DesktopUnavailableError):
                env.reset()


class TestDesktopGameEnvObservation(unittest.TestCase):
    def test_observation_shape_and_seed_ignored(self):
        frame = _solid(7)
        env, driver = _make_env(FakeDesktopDriver(frame=frame))
        self.assertFalse(env.supports_dom)
        self.assertEqual(env.url, "window:Fake Window")

        obs = env.reset(seed=123)
        self.assertIsNone(obs.dom_state)
        self.assertEqual(obs.url, "window:Fake Window")
        self.assertIs(obs.frame, frame)
        self.assertEqual(obs.step, 0)

        obs = env.step(KeyAction())
        self.assertEqual(obs.step, 1)
        self.assertIs(obs.frame, frame)
        obs = env.step(KeyAction())
        self.assertEqual(obs.step, 2)

        # Seed is accepted and ignored: step resets, url gains no seed query.
        obs = env.reset(seed=999)
        self.assertEqual(obs.step, 0)
        self.assertEqual(obs.url, "window:Fake Window")
        self.assertEqual(driver.calls.count(("attach",)), 1)

    def test_frame_passthrough_follows_configured_frame(self):
        first, second = _solid(1), _solid(2)
        env, driver = _make_env(FakeDesktopDriver(frame=first))
        self.assertIs(env.reset().frame, first)
        driver.frame = second
        self.assertIs(env.observe().frame, second)


class TestActionParity(unittest.TestCase):
    def _primed(self):
        env, driver = _make_env()
        env.reset()
        driver.calls.clear()
        return env, driver

    def test_key_action_down_hold_up_in_reverse(self):
        env, driver = self._primed()
        env.execute(KeyAction(keys=("a", "b"), hold_ms=5))
        self.assertEqual(
            driver.calls,
            [
                ("key_down", "a"),
                ("key_down", "b"),
                ("wait", 5),
                ("key_up", "b", False),
                ("key_up", "a", False),
            ],
        )

    def test_key_action_noop_records_nothing(self):
        env, driver = self._primed()
        env.execute(KeyAction())
        self.assertEqual(driver.calls, [])

    def test_click_sequence_records_clicks_delay_and_settle(self):
        env, driver = self._primed()
        env.execute(
            ClickSequence(
                clicks=(
                    Click(0.1, 0.2, delay_ms=3),
                    Click(0.3, 0.4, button="right"),
                ),
                settle_ms=7,
            )
        )
        self.assertEqual(
            driver.calls,
            [
                ("mouse_click", 0.1, 0.2, "left"),
                ("wait", 3),
                ("mouse_click", 0.3, 0.4, "right"),
                ("wait", 7),
            ],
        )

    def test_mouse_delta_relative_move_only(self):
        env, driver = self._primed()
        env.execute(MouseDelta(5, -3))
        self.assertEqual(driver.calls, [("mouse_move_relative", 5, -3)])

    def test_mouse_delta_with_buttons_down_move_up(self):
        env, driver = self._primed()
        env.execute(MouseDelta(5, -3, buttons=("left", "right"), hold_ms=4))
        self.assertEqual(
            driver.calls,
            [
                ("mouse_button", "left", True, True),
                ("mouse_button", "right", True, True),
                ("mouse_move_relative", 5, -3),
                ("wait", 4),
                ("mouse_button", "right", False, False),
                ("mouse_button", "left", False, False),
            ],
        )

    def test_mouse_drag_absolute_start_down_moves_up(self):
        env, driver = self._primed()
        env.execute(MouseDrag(0.0, 0.0, 1.0, 0.5, button="left", steps=2, hold_ms=2))
        self.assertEqual(
            driver.calls,
            [
                ("mouse_move_absolute", 0.0, 0.0),
                ("mouse_button", "left", True, True),
                ("wait", 2),
                ("mouse_move_absolute", 0.5, 0.25),
                ("mouse_move_absolute", 1.0, 0.5),
                ("mouse_button", "left", False, False),
            ],
        )

    def test_scroll_action_absolute_move_then_wheel(self):
        env, driver = self._primed()
        env.execute(ScrollAction(dx=0, dy=-120, x=0.25, y=0.75, settle_ms=6))
        self.assertEqual(
            driver.calls,
            [
                ("mouse_move_absolute", 0.25, 0.75),
                ("mouse_wheel", 0, -120),
                ("wait", 6),
            ],
        )
        driver.calls.clear()
        env.execute(ScrollAction(dx=3, dy=120))
        self.assertEqual(driver.calls, [("mouse_wheel", 3, 120)])


class TestForegroundLossAndRefocus(unittest.TestCase):
    def test_guarded_calls_raise_and_record_nothing_when_not_foreground(self):
        driver = FakeDesktopDriver(foreground=False)
        guarded_calls = [
            lambda: driver.key_down("a"),
            lambda: driver.key_up("a"),
            lambda: driver.key_up("a", guarded=True),
            lambda: driver.mouse_move_relative(1, 1),
            lambda: driver.mouse_move_absolute(0.5, 0.5),
            lambda: driver.mouse_button("left", True),
            lambda: driver.mouse_button("left", False),
            lambda: driver.mouse_click(0.5, 0.5),
            lambda: driver.mouse_wheel(0, 120),
        ]
        for call in guarded_calls:
            with self.subTest(call=call):
                with self.assertRaises(ForegroundLostError):
                    call()
                self.assertEqual(driver.calls, [])

    def test_unguarded_cleanup_releases_still_record(self):
        driver = FakeDesktopDriver(foreground=False)
        driver.key_up("a", guarded=False)
        driver.mouse_button("left", False, guarded=False)
        self.assertEqual(
            driver.calls,
            [("key_up", "a", False), ("mouse_button", "left", False, False)],
        )
        with self.assertRaises(ValueError):
            driver.mouse_button("left", True, guarded=False)

    def test_execute_key_action_aborts_without_any_emission(self):
        driver = FakeDesktopDriver(foreground=False)
        env, _ = _make_env(driver)
        with self.assertRaises(ForegroundLostError):
            env.execute(KeyAction(keys=("a",)))
        self.assertEqual(driver.calls, [])

    def test_reset_with_refocus_calls_focus_once(self):
        driver = FakeDesktopDriver(focus_result=True)
        env, _ = _make_env(driver, refocus=True)
        env.reset()
        self.assertEqual(driver.calls.count(("focus",)), 1)

    def test_reset_with_refocus_raises_when_focus_returns_false(self):
        driver = FakeDesktopDriver(focus_result=False)
        env, _ = _make_env(driver, refocus=True)
        with self.assertRaises(ForegroundLostError):
            env.reset()
        self.assertEqual(driver.calls.count(("focus",)), 1)

    def test_reset_without_refocus_never_focuses(self):
        env, driver = _make_env(refocus=False)
        env.reset()
        self.assertNotIn(("focus",), driver.calls)

    def test_execute_and_step_never_focus(self):
        driver = FakeDesktopDriver(focus_result=True)
        env, _ = _make_env(driver, refocus=True)
        env.reset()
        driver.calls.clear()
        env.execute(KeyAction(keys=("a",)))
        env.step(KeyAction(keys=("a",)))
        self.assertNotIn(("focus",), driver.calls)


class TestDomFreeOnboarding(unittest.TestCase):
    def test_onboard_desktop_env_skips_dom_probe(self):
        frames = [_solid(0), _solid(255), _solid(0), _solid(255), _solid(0), _solid(255)]
        driver = FakeDesktopDriver(frames=frames)
        self.assertFalse(hasattr(driver, "evaluate"))
        env, _ = _make_env(driver)
        env.reset()
        report = onboard(env, tempo_checks=2, check_ms=1)
        self.assertIsNone(report.playfield)
        self.assertEqual(report.controls.family, ActionFamily.KEYS)
        self.assertEqual(report.tempo.tempo, "real_time")
        self.assertEqual(report.tempo.source, "frame")
        self.assertFalse(hasattr(driver, "evaluate"))


class TestTurnMemoryDesktop(unittest.TestCase):
    def test_same_frame_blocks_and_different_frame_clears(self):
        memory = TurnMemory()
        memory.reset(Observation(frame=_solid(0)))
        same = memory.record("key:a", Observation(frame=_solid(0)))
        self.assertFalse(same.changed)
        self.assertEqual(same.hud_deltas, {})
        self.assertIn("key:a", memory.blocked_actions)

        changed = memory.record("key:b", Observation(frame=_solid(255)))
        self.assertTrue(changed.changed)
        self.assertEqual(changed.hud_deltas, {})
        self.assertEqual(memory.blocked_actions, ())


class _FakeUser32:
    """Minimal ``user32`` surface for bare-driver capture tests."""

    def __init__(self, foreground):
        self._foreground = foreground

    def GetForegroundWindow(self):
        return self._foreground

    def IsIconic(self, hwnd):
        return False

    def IsWindow(self, hwnd):
        return True


def _bare_driver():
    """A ``DesktopDriver`` without ``__init__`` (no real window/DPI work)."""
    driver = DesktopDriver.__new__(DesktopDriver)
    driver._title = "Fake Window"
    driver._capture_backend = "auto"
    driver._hwnd = 4242
    driver._mss = None
    driver._held_keys = []
    driver._held_buttons = []
    return driver


class TestCaptureForegroundFastPath(unittest.TestCase):
    def _capture(self, *, foreground, mss_frame=None, mss_error=None, print_frame=None):
        driver = _bare_driver()
        calls = []
        driver.client_rect = lambda: (0, 0, 64, 48)

        def fake_mss(rect):
            calls.append("mss")
            if mss_error is not None:
                raise mss_error
            return mss_frame

        def fake_printwindow(hwnd, rect):
            calls.append("printwindow")
            return print_frame

        driver._capture_mss = fake_mss
        driver._capture_printwindow = fake_printwindow
        win = SimpleNamespace(user32=_FakeUser32(foreground))
        fake_mss_module = types.ModuleType("mss")
        with unittest.mock.patch.dict(sys.modules, {"mss": fake_mss_module}):
            with unittest.mock.patch("environment.desktop_env._load_win32", return_value=win):
                frame = driver.capture()
        return frame, calls

    def test_fast_path_used_when_foreground_matches(self):
        fast_frame = _solid(9)
        frame, calls = self._capture(foreground=4242, mss_frame=fast_frame, print_frame=_solid(3))
        self.assertIs(frame, fast_frame)
        self.assertEqual(calls, ["mss"])

    def test_falls_back_when_foreground_does_not_match(self):
        print_frame = _solid(3)
        frame, calls = self._capture(foreground=9999, mss_frame=_solid(9), print_frame=print_frame)
        self.assertIs(frame, print_frame)
        self.assertEqual(calls, ["printwindow"])

    def test_falls_back_when_mss_path_raises(self):
        print_frame = _solid(3)
        frame, calls = self._capture(
            foreground=4242,
            mss_error=RuntimeError("mss boom"),
            print_frame=print_frame,
        )
        self.assertIs(frame, print_frame)
        self.assertEqual(calls, ["mss", "printwindow"])

    def test_all_black_fast_frame_falls_through(self):
        print_frame = _solid(3)
        frame, calls = self._capture(foreground=4242, mss_frame=_solid(0), print_frame=print_frame)
        self.assertIs(frame, print_frame)
        self.assertEqual(calls, ["mss", "printwindow"])


class TestReleaseAll(unittest.TestCase):
    def test_env_release_all_releases_held_input_and_is_idempotent(self):
        env, driver = _make_env()
        env.reset()
        driver.calls.clear()
        driver.key_down("a")
        driver.mouse_button("left", True)
        env.release_all()
        self.assertEqual(driver.held_keys, [])
        self.assertEqual(driver.held_buttons, [])
        self.assertIn(("release_all",), driver.calls)
        self.assertIn(("key_up", "a", False), driver.calls)
        self.assertIn(("mouse_button", "left", False, False), driver.calls)

        calls_after_first = list(driver.calls)
        env.release_all()
        self.assertEqual(driver.calls, calls_after_first + [("release_all",)])
        self.assertEqual(driver.held_keys, [])
        self.assertEqual(driver.held_buttons, [])

    def test_env_release_all_without_driver_creates_nothing(self):
        env = DesktopGameEnv("never attached")
        env.release_all()
        env.release_all()
        self.assertIsNone(env._driver)

    @unittest.skipUnless(sys.platform == "win32", "real driver release logic is win32-only")
    def test_driver_release_all_reverse_order_and_idempotent(self):
        driver = _bare_driver()
        driver._held_keys = ["a", "b"]
        driver._held_buttons = ["left"]
        calls = []

        def fake_key_up(key, *, guarded=True):
            calls.append(("key_up", key, guarded))

        def fake_mouse_button(button, down, *, guarded=True):
            calls.append(("mouse_button", button, down, guarded))

        driver.key_up = fake_key_up
        driver.mouse_button = fake_mouse_button
        driver.release_all()
        self.assertEqual(
            calls,
            [
                ("key_up", "b", False),
                ("key_up", "a", False),
                ("mouse_button", "left", False, False),
            ],
        )
        self.assertEqual(driver._held_keys, [])
        self.assertEqual(driver._held_buttons, [])
        driver.release_all()
        self.assertEqual(len(calls), 3)


if __name__ == "__main__":
    unittest.main()
