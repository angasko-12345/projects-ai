"""Unit tests for the expanded browser Action space."""

try:
    from . import _bootstrap  # noqa: F401 - sys.path bootstrap side effect
except ImportError:
    import _bootstrap  # noqa: F401

import unittest

import numpy as np

from environment.browser_env import (
    BrowserGameEnv,
    Click,
    ClickSequence,
    KeyAction,
    MouseDrag,
    ScrollAction,
)


class FakeDriver:
    def __init__(self):
        self.calls = []
        self._url = "https://example.test/game"

    @property
    def url(self):
        return self._url

    def goto(self, url):
        self._url = url

    def screenshot(self):
        return np.zeros((50, 100, 3), dtype=np.uint8)

    def evaluate(self, expression):
        return {}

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
        return None

    def expose_function(self, name, callback):
        pass

    def add_init_script(self, script):
        pass

    def close(self):
        pass


def make_env():
    driver = FakeDriver()
    env = BrowserGameEnv(
        "https://example.test/game",
        viewport=(100, 50),
        driver=driver,
        capture_pixels=False,
        capture_dom=True,
        dom_extractor=lambda source: {},
    )
    return env, driver


class TestMouseDrag(unittest.TestCase):
    def test_validation(self):
        for kwargs in (
            {"start_x": -0.1, "start_y": 0.0, "end_x": 1.0, "end_y": 1.0},
            {"start_x": 0.0, "start_y": 0.0, "end_x": 1.1, "end_y": 1.0},
            {"start_x": 0.0, "start_y": 0.0, "end_x": 1.0, "end_y": 1.0, "button": "wheel"},
            {"start_x": 0.0, "start_y": 0.0, "end_x": 1.0, "end_y": 1.0, "steps": 0},
            {"start_x": 0.0, "start_y": 0.0, "end_x": 1.0, "end_y": 1.0, "hold_ms": -1},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    MouseDrag(**kwargs)

    def test_execute_order_and_hold(self):
        env, driver = make_env()
        env.execute(MouseDrag(0.0, 0.0, 1.0, 1.0, button="right", steps=3, hold_ms=7))
        self.assertEqual(
            driver.calls,
            [
                ("mouse_down", 0, 0, "right"),
                ("wait", 7),
                ("mouse_move", 99, 49, 3),
                ("mouse_up", "right"),
            ],
        )

    def test_release_even_when_move_fails(self):
        env, driver = make_env()

        def boom(*args, **kwargs):
            raise RuntimeError("move failed")

        driver.mouse_move = boom
        with self.assertRaises(RuntimeError):
            env.execute(MouseDrag(0.0, 0.0, 1.0, 1.0))
        self.assertEqual(driver.calls[-1], ("mouse_up", "left"))


class TestScrollAction(unittest.TestCase):
    def test_validation(self):
        for kwargs in (
            {"dx": 1.5},
            {"dy": True},
            {"dx": 0, "dy": 0, "x": 0.5},
            {"x": 0.5, "y": 1.5},
            {"x": -0.1, "y": 0.5},
            {"settle_ms": -1},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    ScrollAction(**kwargs)

    def test_execute_moves_then_wheels_then_settles(self):
        env, driver = make_env()
        env.execute(ScrollAction(dx=0, dy=-120, x=0.5, y=0.5, settle_ms=5))
        self.assertEqual(
            driver.calls,
            [("mouse_move", 50, 25, 1), ("wheel", 0, -120), ("wait", 5)],
        )

    def test_execute_without_point(self):
        env, driver = make_env()
        env.execute(ScrollAction(dx=10, dy=20))
        self.assertEqual(driver.calls, [("wheel", 10, 20)])


class TestExistingActionExtensions(unittest.TestCase):
    def test_click_supports_right_button(self):
        env, driver = make_env()
        env.execute(ClickSequence(clicks=(Click(0.5, 0.5, button="right"),)))
        self.assertEqual(driver.calls, [("click", 50, 25, "right")])

    def test_key_hold_waits_between_press_and_release(self):
        env, driver = make_env()
        env.execute(KeyAction(keys=("ArrowLeft",), hold_ms=5))
        self.assertEqual(
            driver.calls,
            [("key_down", "ArrowLeft"), ("wait", 5), ("key_up", "ArrowLeft")],
        )


if __name__ == "__main__":
    unittest.main()
