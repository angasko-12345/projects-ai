"""Tests for the Tetris browser adapter and its action space."""

try:
    from . import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect
except ImportError:  # run as script or discovered top-level: no package context
    import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect

import unittest

import numpy as np

from environment.browser_env import (
    BrowserUnavailableError,
    KeyAction,
    browser_available,
)
from environment.browser_tetris import (
    ACTION_KEYS,
    ACTION_NAMES,
    DEFAULT_TETRIS_HTML,
    NOOP_ACTION,
    TetrisBrowserEnv,
    TetrisState,
    tetris_action_index,
    tetris_key_action,
)


class TetrisDriver:
    def __init__(self, states):
        self.states = list(states)
        self.frame = np.zeros((460, 260, 3), dtype=np.uint8)
        self.boxes = {"#board": (10, 10, 200, 400)}
        self.calls = []
        self.closed = False
        self._url = "file:///tetris.html"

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
        if "__uga.step" in expression:
            return {"stepped": True}
        if "__uga.state" in expression:
            return {"matrix": [[0] * 10 for _ in range(20)], "score": 0}
        if len(self.states) > 1:
            return self.states.pop(0)
        return self.states[0]

    def click(self, x, y, button="left"):
        self.calls.append(("click", x, y, button))

    def key_down(self, key):
        self.calls.append(("key_down", key))

    def key_up(self, key):
        self.calls.append(("key_up", key))

    def wait(self, milliseconds):
        self.calls.append(("wait", milliseconds))

    def bounding_box(self, selector):
        return self.boxes.get(selector)

    def expose_function(self, name, callback):
        self.calls.append(("expose_function", name))

    def add_init_script(self, script):
        self.calls.append(("add_init_script",))

    def close(self):
        self.closed = True


def hud(score=0, lines=0, level=1, game_over=False):
    return {"score": score, "lines": lines, "level": level, "gameOver": game_over}


class TestActionSpace(unittest.TestCase):
    def test_seven_actions_and_noop(self):
        self.assertEqual(len(ACTION_NAMES), 7)
        self.assertEqual(len(ACTION_KEYS), 7)
        self.assertEqual(tetris_key_action(NOOP_ACTION), KeyAction(keys=()))
        for index, keys in enumerate(ACTION_KEYS):
            self.assertEqual(tetris_key_action(index).keys, keys)

    def test_invalid_indices(self):
        for bad in (-1, 7, True, 1.5, "1"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                tetris_key_action(bad)

    def test_index_mapping_last_recognized_wins(self):
        self.assertEqual(tetris_action_index(KeyAction()), 0)
        self.assertEqual(tetris_action_index(("ArrowLeft",)), 1)
        self.assertEqual(tetris_action_index(("ArrowLeft", "ArrowDown")), 5)
        self.assertEqual(tetris_action_index(("z",)), 4)
        self.assertEqual(tetris_action_index(("Z",)), 4)
        self.assertEqual(tetris_action_index((" ",)), 6)
        self.assertEqual(tetris_action_index(("Space",)), 6)
        self.assertEqual(tetris_action_index(("q",)), 0)


class TestTetrisState(unittest.TestCase):
    def test_valid(self):
        state = TetrisState.from_dom(hud(score=10, lines=2, level=3, game_over=True))
        self.assertEqual((state.score, state.lines, state.level, state.game_over), (10, 2, 3, True))

    def test_invalid(self):
        with self.assertRaises(ValueError):
            TetrisState.from_dom(None)
        with self.assertRaises(ValueError):
            TetrisState.from_dom({"score": 0})
        with self.assertRaises(ValueError):
            TetrisState(-1, 0, 1, False)
        with self.assertRaises(ValueError):
            TetrisState(0, 0, 1, "yes")


class TestTetrisBrowserEnv(unittest.TestCase):
    def _env(self, states, **kwargs):
        driver = TetrisDriver(states)
        options = dict(driver=driver, viewport=(260, 460), paused=True)
        options.update(kwargs)
        return TetrisBrowserEnv(html_path=DEFAULT_TETRIS_HTML, **options), driver

    def test_reset_and_step(self):
        env, driver = self._env([hud(score=0), hud(score=50, lines=1)])
        try:
            obs, info = env.reset()
            self.assertEqual(obs.frame.shape, (400, 200, 3))
            self.assertEqual(info["score"], 0)
            _, reward, terminated, truncated, info = env.step(6)
            self.assertEqual(reward, 50.0)
            self.assertFalse(terminated or truncated)
            self.assertEqual(info["keys"], (" ",))
            self.assertIn(("key_down", " "), driver.calls)
            self.assertIn(("key_up", " "), driver.calls)
        finally:
            env.close()

    def test_game_over_terminates(self):
        env, _ = self._env([hud(), hud(game_over=True)])
        try:
            env.reset()
            _, _, terminated, truncated, info = env.step(0)
            self.assertTrue(terminated)
            self.assertFalse(truncated)
            self.assertTrue(info["game_over"])
        finally:
            env.close()

    def test_step_cap_truncates(self):
        env, _ = self._env([hud(), hud(score=1)], max_steps=1)
        try:
            env.reset()
            _, _, terminated, truncated, _ = env.step(0)
            self.assertFalse(terminated)
            self.assertTrue(truncated)
        finally:
            env.close()

    def test_invalid_action_rejected_before_driver_use(self):
        env, driver = self._env([hud()])
        try:
            env.reset()
            calls = len(driver.calls)
            with self.assertRaises(ValueError):
                env.step(99)
            self.assertEqual(len(driver.calls), calls)
        finally:
            env.close()

    def test_advance_and_page_state(self):
        env, driver = self._env([hud()])
        try:
            env.reset()
            self.assertEqual(env.advance(5), {"stepped": True})
            self.assertIn(("evaluate", "() => window.__uga.step(5)"), driver.calls)
            self.assertIn("matrix", env.page_state())
            with self.assertRaises(ValueError):
                env.advance(0)
        finally:
            env.close()


@unittest.skipUnless(browser_available(), "Playwright with a usable browser is not installed")
class TestLiveTetrisPage(unittest.TestCase):
    def test_live_page_accepts_agent_keys(self):
        env = TetrisBrowserEnv(
            html_path=DEFAULT_TETRIS_HTML,
            seed=0,
            bot=False,
            paused=True,
            viewport=(500, 460),
            headless=True,
        )
        try:
            try:
                obs, info = env.reset()
            except BrowserUnavailableError as exc:
                self.skipTest(str(exc))
            self.assertEqual(obs.frame.shape, (400, 200, 3))
            self.assertEqual(info["score"], 0)
            before = env.page_state()["current"]
            env.step(1)  # LEFT
            after = env.page_state()["current"]
            self.assertNotEqual((before["x"], before["y"]), (after["x"], after["y"]))
            advanced = env.advance(5)
            self.assertFalse(advanced["gameOver"])
            self.assertEqual(len(advanced["matrix"]), 20)
            self.assertEqual(len(advanced["matrix"][0]), 10)
        finally:
            env.close()


if __name__ == "__main__":
    unittest.main()
