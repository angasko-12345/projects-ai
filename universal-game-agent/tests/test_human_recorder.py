"""Tests for the browser-scoped human recorder and episode format."""

try:
    from . import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect
except ImportError:  # run as script or discovered top-level: no package context
    import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from environment.browser_env import BrowserGameEnv
from environment.browser_tetris import ACTION_NAMES, tetris_action_index
from environment.human_recorder import (
    CAPTURE_INIT_SCRIPT,
    HumanRecorder,
    RecordedStep,
    load_episodes,
    save_episode,
)


def rgb_frame(value=128, shape=(100, 100, 3)):
    frame = np.zeros(shape, dtype=np.uint8)
    frame[:, :] = value
    return frame


class RecordingDriver:
    """Fake driver with the browser input hooks the recorder uses."""

    def __init__(self, frames=None):
        self.frames = list(frames or [rgb_frame()])
        self.boxes = {"#board": (0, 0, 100, 100)}
        self.calls = []
        self.exposed = {}
        self.init_scripts = []
        self.drains = []
        self.closed = False
        self._url = "file:///tetris.html"
        self._frame_index = 0

    @property
    def url(self):
        return self._url

    def goto(self, url):
        self.calls.append(("goto", url))
        self._url = url

    def screenshot(self):
        frame = self.frames[min(self._frame_index, len(self.frames) - 1)]
        self._frame_index += 1
        return frame.copy()

    def evaluate(self, expression):
        self.calls.append(("evaluate", expression))
        if "drain" in expression:
            return self.drains.pop(0) if self.drains else {"held": [], "tapped": [], "events": []}
        if "__ugaInput" in expression:
            return True
        return None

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
        self.exposed[name] = callback

    def add_init_script(self, script):
        self.calls.append(("add_init_script",))
        self.init_scripts.append(script)

    def close(self):
        self.closed = True


def make_env(driver):
    return BrowserGameEnv(
        "file:///tetris.html",
        viewport=(100, 100),
        selector="#board",
        driver=driver,
        capture_dom=False,
    )


class TestRecordedStep(unittest.TestCase):
    def test_valid_step(self):
        step = RecordedStep(np.zeros((84, 84), dtype=np.uint8), 12.5, ("ArrowLeft",), 1)
        self.assertEqual(step.key_action.keys, ("ArrowLeft",))

    def test_invalid_steps_rejected(self):
        frame = np.zeros((84, 84), dtype=np.uint8)
        with self.assertRaises(ValueError):
            RecordedStep(np.zeros((84, 84), dtype=np.float32), 0.0)
        with self.assertRaises(ValueError):
            RecordedStep(frame, -1.0)
        with self.assertRaises(ValueError):
            RecordedStep(frame, 0.0, ("",), 0)
        with self.assertRaises(ValueError):
            RecordedStep(frame, 0.0, (), -1)
        with self.assertRaises(ValueError):
            RecordedStep(frame, 0.0, (), 200)


class TestHumanRecorder(unittest.TestCase):
    def _recorder(self, driver=None, **kwargs):
        driver = driver or RecordingDriver()
        env = make_env(driver)
        options = dict(
            out_dir=Path("unused"),
            action_mapper=tetris_action_index,
            action_names=ACTION_NAMES,
            sleep=lambda seconds: None,
        )
        options.update(kwargs)
        return HumanRecorder(env, **options), driver

    def test_start_installs_browser_capture(self):
        recorder, driver = self._recorder()
        recorder.start()
        self.assertIn("__ugaRecordKey", driver.exposed)
        self.assertEqual(driver.init_scripts, [CAPTURE_INIT_SCRIPT])
        self.assertEqual(driver.calls[0], ("expose_function", "__ugaRecordKey"))
        self.assertEqual(driver.calls[1], ("add_init_script",))
        self.assertIn(("goto", "file:///tetris.html"), driver.calls)
        self.assertTrue(recorder.running)

    def test_tick_records_frame_and_noop(self):
        recorder, _ = self._recorder()
        recorder.start()
        step = recorder.tick()
        self.assertEqual(step.keys, ())
        self.assertEqual(step.action, 0)
        self.assertEqual(step.frame.shape, (84, 84))
        self.assertEqual(step.frame.dtype, np.uint8)

    def test_quick_tap_and_held_key_both_survive(self):
        driver = RecordingDriver()
        driver.drains = [
            {"held": [], "tapped": ["z"], "events": []},  # tap released before the tick
            {"held": ["ArrowDown"], "tapped": [], "events": []},
            {"held": ["ArrowDown"], "tapped": [], "events": []},  # sustained hold
        ]
        recorder, _ = self._recorder(driver)
        recorder.start()
        self.assertEqual(recorder.tick().action, tetris_action_index(("z",)))
        self.assertEqual(recorder.tick().action, tetris_action_index(("ArrowDown",)))
        self.assertEqual(recorder.tick().action, tetris_action_index(("ArrowDown",)))

    def test_tapped_wins_over_held_in_one_tick(self):
        driver = RecordingDriver()
        driver.drains = [{"held": ["ArrowDown"], "tapped": ["ArrowLeft"], "events": []}]
        recorder, _ = self._recorder(driver)
        recorder.start()
        step = recorder.tick()
        self.assertEqual(step.keys, ("ArrowLeft", "ArrowDown"))
        self.assertEqual(step.action, tetris_action_index(("ArrowLeft", "ArrowDown")))

    def test_run_step_cap(self):
        recorder, _ = self._recorder()
        recorder.start()
        self.assertEqual(recorder.run(steps=3), 3)
        self.assertEqual(len(recorder.steps), 3)

    def test_stop_saves_loadable_episode(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder, _ = self._recorder(out_dir=Path(tmp))
            recorder.start()
            recorder.run(steps=4)
            path = recorder.stop()
            self.assertTrue(path.is_file())
            episodes = load_episodes(Path(tmp), size=84)
            self.assertEqual(len(episodes), 1)
            episode = episodes[0]
            self.assertEqual(episode.length, 4)
            self.assertEqual(episode.frames.shape, (4, 84, 84))
            self.assertEqual(episode.actions.shape, (4,))
            self.assertEqual(len(episode.keys), 4)
            self.assertEqual(episode.ts_ms.shape, (4,))
            self.assertEqual(episode.meta["tick_ms"], 50)
            self.assertEqual(episode.meta["action_names"], list(ACTION_NAMES))

    def test_key_events_callback(self):
        recorder, driver = self._recorder()
        recorder.start()
        driver.exposed["__ugaRecordKey"]({"type": "down", "key": "a", "ts": 1.0})
        self.assertEqual(recorder.key_events()[0]["key"], "a")

    def test_requires_pixel_capture(self):
        driver = RecordingDriver()
        env = BrowserGameEnv(
            "file:///x.html",
            driver=driver,
            capture_pixels=False,
            capture_dom=True,
            dom_extractor="() => ({})",
        )
        with self.assertRaises(ValueError):
            HumanRecorder(env)

    def test_lifecycle_errors(self):
        recorder, _ = self._recorder()
        with self.assertRaises(RuntimeError):
            recorder.tick()
        with self.assertRaises(RuntimeError):
            recorder.stop()
        recorder.start()
        with self.assertRaises(ValueError):
            recorder.run()

    def test_invalid_options(self):
        driver = RecordingDriver()
        env = make_env(driver)
        with self.assertRaises(ValueError):
            HumanRecorder(env, tick_ms=0)
        with self.assertRaises(ValueError):
            HumanRecorder(env, size=0)
        with self.assertRaises(ValueError):
            HumanRecorder(env, action_mapper="not callable")


class TestEpisodeFormat(unittest.TestCase):
    def _steps(self, count=3, shape=(84, 84)):
        return [
            RecordedStep(
                np.full(shape, index, dtype=np.uint8),
                index * 10.0,
                ("ArrowLeft",) if index % 2 else (),
                index % 7,
            )
            for index in range(count)
        ]

    def test_roundtrip_and_meta(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = save_episode(Path(tmp) / "episode.npz", self._steps(3), {"seed": 7})
            with np.load(path, allow_pickle=False) as data:
                self.assertEqual(json.loads(str(data["meta"].item()))["seed"], 7)
            episode = load_episodes(Path(tmp))[0]
            self.assertEqual(episode.length, 3)
            self.assertEqual(episode.keys[1], ("ArrowLeft",))
            self.assertEqual(episode.actions.tolist(), [0, 1, 2])

    def test_empty_and_mixed_episodes_rejected(self):
        with self.assertRaises(ValueError):
            save_episode("unused.npz", [])
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                save_episode(
                    Path(tmp) / "bad.npz",
                    [
                        RecordedStep(np.zeros((84, 84), dtype=np.uint8), 0.0),
                        RecordedStep(np.zeros((64, 64), dtype=np.uint8), 0.0),
                    ],
                )

    def test_malformed_file_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "broken.npz"
            np.savez_compressed(
                path,
                frames=np.zeros((2, 84, 84), dtype=np.uint8),
                actions=np.zeros(3, dtype=np.int8),  # wrong length
                keys=np.array(["[]", "[]"]),
                ts_ms=np.zeros(2),
                meta=np.array("{}"),
            )
            with self.assertRaises(ValueError):
                load_episodes(Path(tmp))

    def test_missing_directory(self):
        with self.assertRaises(FileNotFoundError):
            load_episodes(Path(tempfile.gettempdir()) / "uga-definitely-missing-demos-dir")

    def test_size_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_episode(Path(tmp) / "episode.npz", self._steps(2))
            with self.assertRaises(ValueError):
                load_episodes(Path(tmp), size=64)


if __name__ == "__main__":
    unittest.main()
