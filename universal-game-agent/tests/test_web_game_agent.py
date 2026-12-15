"""Unit tests for the generic external web-game adapter (Slice 3B)."""

try:
    from . import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect
except ImportError:  # run as script or discovered top-level: no package context
    import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect

try:
    from ._http_fixture import LocalWebServer
except ImportError:  # run as a top-level module from the tests directory
    from _http_fixture import LocalWebServer

import base64
import json
import os
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

import numpy as np

from agent.slow_planner import MoveModelError, PlanContext, SlowPlannerAgent
from agent.web_game_agent import (
    CANVAS_GRID,
    MAX_CANDIDATES,
    WEB_KEYS,
    HeuristicMoveModel,
    MultimodalMoveModel,
    ScriptedMoveModel,
    build_multimodal_model,
    candidate_tokens,
    extract_candidate,
    frame_to_data_url,
    web_context,
    web_encoder,
    web_fallback,
)
from environment.browser_env import (
    DEFAULT_DOM_EXTRACTOR,
    BrowserGameEnv,
    BrowserUnavailableError,
    Click,
    ClickSequence,
    KeyAction,
    Observation,
    browser_available,
    decode_png_numpy,
    encode_png,
)

PRODUCT_ROOT = Path(__file__).resolve().parents[1]
MIRROR_2048 = PRODUCT_ROOT / "games" / "web" / "external" / "2048"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
DATA_URL_PREFIX = "data:image/png;base64,"
HAS_BROWSER = browser_available()
LIVE_WEB_ENABLED = bool(os.environ.get("UGA_LIVE_WEB"))


def sample_frame() -> np.ndarray:
    return np.array(
        [
            [[255, 0, 0], [0, 255, 0]],
            [[0, 0, 255], [10, 20, 30]],
            [[40, 50, 60], [70, 80, 90]],
        ],
        dtype=np.uint8,
    )


def sample_dom() -> dict:
    return {
        "title": "2048 Test Title",
        "url": "https://example.test/game",
        "text": "Join the numbers and get to the 2048 tile! Score 0",
        "labels": [
            {"text": "Score", "x": 0.5, "y": 0.1},
            {"text": "Best", "x": 0.7, "y": 0.1},
        ],
        "elements": [
            {
                "tag": "button",
                "role": "",
                "text": "New Game",
                "id": "new-game",
                "x": 0.25,
                "y": 0.75,
            },
            {"tag": "a", "role": "link", "text": "Play", "id": "play", "x": 0.5, "y": 0.5},
        ],
        "inputs": [],
        "canvases": [[0.0, 0.0, 0.8, 0.4]],
        "dialogs": [{"text": "Accept cookies to continue", "selector": "#cookie"}],
    }


def make_obs(dom_state, frame=None, url="https://example.test/game") -> Observation:
    return Observation(frame=frame, dom_state=dom_state, url=url)


class FakeDriver:
    """Fake browser driver in the style of tests/test_browser_env.py.

    ``evaluate`` distinguishes the focus check (which mentions
    ``activeElement``) from DOM extraction, so one fake can serve both.
    """

    def __init__(
        self, frame=None, dom=None, boxes=None, url="https://example.test/game", focus_needed=False
    ):
        self.frame = np.zeros((40, 60, 3), dtype=np.uint8) if frame is None else frame
        self.dom = {"ok": True} if dom is None else dom
        self.boxes = boxes or {}
        self.focus_needed = focus_needed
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
        if "activeElement" in expression:
            return self.focus_needed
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


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class RecordingContextModel:
    """Model exposing both hooks; records which one the planner called."""

    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.context_calls = []
        self.propose_calls = []

    def propose(self, prompt, candidates, attempt):
        self.propose_calls.append((prompt, candidates, attempt))
        return "key:ArrowRight"

    def propose_context(self, context, attempt):
        self.context_calls.append((context, attempt))
        return self.outputs.pop(0) if self.outputs else None


class TestDefaultDomExtractor(unittest.TestCase):
    def test_extractor_shape(self):
        self.assertIsInstance(DEFAULT_DOM_EXTRACTOR, str)
        self.assertTrue(DEFAULT_DOM_EXTRACTOR.strip())
        self.assertNotIn("__uga", DEFAULT_DOM_EXTRACTOR)
        self.assertTrue(DEFAULT_DOM_EXTRACTOR.strip().startswith("() =>"))


class TestEncodePng(unittest.TestCase):
    def test_png_signature_and_round_trip(self):
        for frame in (
            sample_frame(),
            np.zeros((1, 1, 3), dtype=np.uint8),
            np.arange(4 * 5 * 3, dtype=np.uint8).reshape(4, 5, 3),
        ):
            with self.subTest(shape=frame.shape):
                encoded = encode_png(frame)
                self.assertTrue(encoded.startswith(PNG_SIGNATURE))
                np.testing.assert_array_equal(decode_png_numpy(encoded), frame)

    def test_rejects_bad_frame(self):
        for frame in (
            None,
            "pixels",
            np.zeros((4, 4), dtype=np.uint8),
            np.zeros((4, 4, 4), dtype=np.uint8),
            np.zeros((4, 4, 3), dtype=np.float32),
            np.zeros((0, 4, 3), dtype=np.uint8),
        ):
            with self.assertRaises(ValueError, msg=repr(frame)):
                encode_png(frame)


class TestBrowserGameEnvNewBehaviour(unittest.TestCase):
    def _env(self, driver=None, **kwargs):
        driver = driver or FakeDriver()
        options = dict(viewport=(100, 50), driver=driver, capture_dom=False)
        options.update(kwargs)
        return BrowserGameEnv("https://example.test/game", **options), driver

    @staticmethod
    def _clicks(driver):
        return [call for call in driver.calls if call[0] == "click"]

    @staticmethod
    def _waits(driver):
        return [call[1] for call in driver.calls if call[0] == "wait"]

    def test_focus_clicks_once_on_reset_when_needed_and_never_on_key_step(self):
        driver = FakeDriver(boxes={"#board": (10, 5, 20, 10)}, focus_needed=True)
        env, _ = self._env(driver=driver, focus_selector="#board")
        obs = env.reset()
        self.assertEqual(obs.step, 0)
        # Box centre: (10 + 20 / 2, 5 + 10 / 2) == (20, 10); exactly one click.
        self.assertEqual(self._clicks(driver), [("click", 20, 10, "left")])
        focus_expressions = [
            call[1] for call in driver.calls if call[0] == "evaluate" and "activeElement" in call[1]
        ]
        self.assertEqual(len(focus_expressions), 1)
        self.assertIn('"#board"', focus_expressions[0])

        driver.calls.clear()
        obs = env.step(KeyAction(keys=("ArrowLeft",), hold_ms=0))
        self.assertEqual(obs.step, 1)
        self.assertEqual(self._clicks(driver), [])
        self.assertIn(("key_down", "ArrowLeft"), driver.calls)
        self.assertIn(("key_up", "ArrowLeft"), driver.calls)
        self.assertFalse(
            any(call[0] == "evaluate" and "activeElement" in call[1] for call in driver.calls)
        )

    def test_no_focus_click_when_check_returns_false(self):
        driver = FakeDriver(boxes={"#board": (10, 5, 20, 10)}, focus_needed=False)
        env, _ = self._env(driver=driver, focus_selector="#board")
        env.reset()
        self.assertEqual(self._clicks(driver), [])
        self.assertNotIn(("bounding_box", "#board"), driver.calls)
        self.assertEqual(self._waits(driver), [])

    def test_dismiss_selectors_click_box_centres(self):
        driver = FakeDriver(
            boxes={
                "#cookie": (10, 10, 20, 10),
                "#modal-close": (40, 0, 20, 20),
                "#missing": None,
            }
        )
        env, _ = self._env(driver=driver, dismiss_selectors=("#cookie", "#missing", "#modal-close"))
        env.reset()
        self.assertEqual(
            self._clicks(driver),
            [("click", 20, 15, "left"), ("click", 50, 10, "left")],
        )

    def test_dismiss_centre_clamped_to_viewport(self):
        driver = FakeDriver(boxes={"#offscreen": (90, 40, 50, 50)})
        env, _ = self._env(driver=driver, dismiss_selectors=("#offscreen",))
        env.reset()
        # Unclamped centre would be (115, 65); viewport is 100x50.
        self.assertEqual(self._clicks(driver), [("click", 99, 49, "left")])

    def test_reset_and_step_settle_waits_without_dismiss(self):
        env, driver = self._env(reset_settle_ms=11, settle_ms=7)
        env.reset()
        self.assertEqual(
            driver.calls,
            [("goto", "https://example.test/game"), ("wait", 11), ("screenshot",)],
        )
        driver.calls.clear()
        obs = env.step(KeyAction(keys=("ArrowLeft",), hold_ms=0))
        self.assertEqual(obs.step, 1)
        self.assertEqual(
            driver.calls,
            [
                ("key_down", "ArrowLeft"),
                ("key_up", "ArrowLeft"),
                ("wait", 7),
                ("screenshot",),
            ],
        )

    def test_dismiss_triggers_one_settle_wait_on_reset(self):
        driver = FakeDriver(boxes={"#cookie": (10, 10, 20, 10)})
        env, _ = self._env(
            driver=driver, dismiss_selectors=("#cookie",), reset_settle_ms=11, settle_ms=7
        )
        env.reset()
        self.assertEqual(self._clicks(driver), [("click", 20, 15, "left")])
        self.assertEqual(self._waits(driver), [11, 7])
        click_index = driver.calls.index(("click", 20, 15, "left"))
        settle_index = driver.calls.index(("wait", 7))
        self.assertGreater(settle_index, click_index)

    def test_new_kwargs_validation(self):
        driver = FakeDriver()
        bad_options = (
            {"focus_selector": ""},
            {"focus_selector": 3},
            {"dismiss_selectors": "#cookie"},
            {"dismiss_selectors": ("#ok", "")},
            {"dismiss_selectors": (3,)},
            {"settle_ms": -1},
            {"settle_ms": True},
            {"reset_settle_ms": -1},
            {"reset_settle_ms": 1.5},
        )
        for options in bad_options:
            with self.subTest(options=options):
                with self.assertRaises(ValueError):
                    self._env(driver=driver, **options)


class TestCandidateTokens(unittest.TestCase):
    def test_elements_canvas_grid_and_keys(self):
        tokens = candidate_tokens(sample_dom())
        self.assertEqual(tokens[:2], ("click:0", "click:1"))
        canvas_tokens = tokens[2 : 2 + CANVAS_GRID * CANVAS_GRID]
        self.assertEqual(len(canvas_tokens), 16)
        self.assertEqual(canvas_tokens[0], "click:0.1000,0.0500")
        self.assertEqual(canvas_tokens[1], "click:0.3000,0.0500")
        self.assertEqual(canvas_tokens[4], "click:0.1000,0.1500")
        self.assertEqual(canvas_tokens[-1], "click:0.7000,0.3500")
        self.assertEqual(tokens[2 + 16 :], tuple(f"key:{name}" for name in WEB_KEYS))
        self.assertEqual(len(tokens), 2 + 16 + len(WEB_KEYS))

    def test_none_dom_and_custom_keys(self):
        self.assertEqual(candidate_tokens(None), tuple(f"key:{name}" for name in WEB_KEYS))
        self.assertEqual(candidate_tokens({}, keys=("Enter",)), ("key:Enter",))
        self.assertEqual(candidate_tokens({}, keys=()), ())

    def test_dedupe_and_cap(self):
        dom = {"elements": [], "canvases": [[0.0, 0.0, 1.0, 1.0], [0.0, 0.0, 1.0, 1.0]]}
        tokens = candidate_tokens(dom, keys=("Enter", "Enter", "Space"))
        self.assertEqual(len(tokens), 16 + 2)
        self.assertEqual(len(set(tokens)), len(tokens))

        many = {"elements": [{} for _ in range(200)], "canvases": [[0.0, 0.0, 1.0, 1.0]]}
        capped = candidate_tokens(many)
        self.assertEqual(len(capped), MAX_CANDIDATES)
        self.assertEqual(capped[0], "click:0")
        self.assertEqual(capped[-1], "click:95")

    def test_invalid_canvas_entries_ignored(self):
        dom = {
            "canvases": [
                "bad",
                [0.0, 0.0, 1.0],
                [0.0, 0.0, True, 1.0],
                None,
                [0.0, 0.0, 0.5, 0.5],
            ]
        }
        tokens = candidate_tokens(dom, keys=())
        self.assertEqual(len(tokens), 16)
        self.assertEqual(tokens[0], "click:0.0625,0.0625")

    def test_non_mapping_dom_rejected(self):
        with self.assertRaises(ValueError):
            candidate_tokens(["not-a-mapping"])


class TestWebEncoder(unittest.TestCase):
    def test_element_click_token(self):
        obs = make_obs(sample_dom())
        self.assertEqual(
            web_encoder(obs, "click:1"),
            ClickSequence(clicks=(Click(0.5, 0.5),)),
        )
        self.assertEqual(
            web_encoder(obs, "click:0"),
            ClickSequence(clicks=(Click(0.25, 0.75),)),
        )

    def test_coordinate_click_token(self):
        obs = make_obs(sample_dom())
        self.assertEqual(
            web_encoder(obs, "click:0.5,0.25"),
            ClickSequence(clicks=(Click(0.5, 0.25),)),
        )
        self.assertEqual(
            web_encoder(obs, "click:0,1"),
            ClickSequence(clicks=(Click(0.0, 1.0),)),
        )

    def test_key_token(self):
        obs = make_obs(sample_dom())
        for name in ("ArrowLeft", "ArrowUp", "Enter", "Space"):
            with self.subTest(name=name):
                self.assertEqual(
                    web_encoder(obs, f"key:{name}"),
                    KeyAction(keys=(name,), hold_ms=0),
                )

    def test_malformed_and_out_of_range_rejected(self):
        obs = make_obs(sample_dom())
        bad_tokens = (
            "",
            " ",
            "ArrowLeft",
            "foo:0",
            "key:",
            "key: ArrowLeft",
            "key:ArrowLeft ",
            "key:Arrow Left",
            "key:Arrow,Left",
            "click:",
            "click:abc",
            "click:-1",
            "click:1.5",
            "click:0.5",
            "click: 0",
            "click:0 ",
            "click:2",
            "click:999",
            "click:0.5,0.5,0.5",
            "click:0.5,",
            "click:,0.5",
            "click:-0.1,0.5",
            "click:0.5,1.0001",
            "click:2,0.5",
            "click:nan,0.5",
            "click:0.5,0.5x",
            None,
            123,
        )
        for token in bad_tokens:
            with self.subTest(token=token):
                with self.assertRaises(ValueError):
                    web_encoder(obs, token)

    def test_element_click_requires_mapping_dom_and_centre(self):
        cases = (
            make_obs(None),
            make_obs({"elements": [{"text": "no centre"}]}),
            make_obs({"elements": [{"x": "0.5", "y": 0.5}]}),
            make_obs({"elements": ["not-a-mapping"]}),
        )
        for obs in cases:
            with self.subTest(dom_state=obs.dom_state):
                with self.assertRaises(ValueError):
                    web_encoder(obs, "click:0")


class TestWebContext(unittest.TestCase):
    def test_prompt_and_metadata(self):
        dom = sample_dom()
        frame = sample_frame()
        obs = make_obs(dom, frame=frame, url="https://example.test/game")
        context = web_context(obs)
        self.assertIn("2048 Test Title", context.prompt)
        self.assertIn("Join the numbers and get to the 2048 tile! Score 0", context.prompt)
        self.assertIn("https://example.test/game", context.prompt)
        self.assertIn("Score", context.prompt)
        self.assertIn("click:0", context.prompt)
        self.assertIn("New Game", context.prompt)
        self.assertIn("Accept cookies to continue", context.prompt)
        self.assertEqual(context.candidates, candidate_tokens(dom))
        self.assertEqual(context.metadata["dom_state"], dom)
        self.assertIsNot(context.metadata["dom_state"], dom)
        self.assertIs(context.metadata["frame"], frame)
        self.assertEqual(context.metadata["url"], "https://example.test/game")

    def test_non_mapping_dom_state_rejected(self):
        with self.assertRaises(ValueError):
            web_context(make_obs(None))
        obs = make_obs({"title": "x"})
        object.__setattr__(obs, "dom_state", ["not-a-mapping"])
        with self.assertRaises(ValueError):
            web_context(obs)


class TestFrameToDataUrl(unittest.TestCase):
    def test_data_url_decodes_to_png(self):
        frame = sample_frame()
        url = frame_to_data_url(frame)
        self.assertTrue(url.startswith(DATA_URL_PREFIX))
        decoded = base64.b64decode(url[len(DATA_URL_PREFIX) :], validate=True)
        self.assertTrue(decoded.startswith(PNG_SIGNATURE))
        np.testing.assert_array_equal(decode_png_numpy(decoded), frame)


class TestMultimodalMoveModel(unittest.TestCase):
    def _context(self, frame, prompt="Pick a move", candidates=("key:ArrowLeft", "click:0")):
        return PlanContext(
            candidates=candidates,
            prompt=prompt,
            metadata={
                "frame": frame,
                "dom_state": sample_dom(),
                "url": "https://example.test/game",
            },
        )

    @staticmethod
    def _capture_model(captured, content):
        def fake_urlopen(request, timeout=None):
            captured["request"] = request
            captured["timeout"] = timeout
            return FakeResponse({"choices": [{"message": {"content": content}}]})

        return fake_urlopen

    def test_propose_context_sends_png_image_part(self):
        frame = sample_frame()
        captured = {}
        model = MultimodalMoveModel(
            api_base="http://localhost:1234/v1",
            model="vision-model",
            api_key="secret-key",
            timeout_s=5,
        )
        with patch("urllib.request.urlopen", self._capture_model(captured, "key:ArrowLeft")):
            token = model.propose_context(self._context(frame), 0)
        self.assertEqual(token, "key:ArrowLeft")
        self.assertEqual(captured["timeout"], 5)
        request = captured["request"]
        self.assertEqual(request.full_url, "http://localhost:1234/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer secret-key")
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(body["model"], "vision-model")
        self.assertEqual(
            body["messages"][0]["content"],
            "You are a web-game action selector. Reply with exactly one action token "
            "from the provided list and nothing else.",
        )
        content = body["messages"][-1]["content"]
        self.assertIsInstance(content, list)
        self.assertEqual(len(content), 2)
        self.assertEqual(content[0], {"type": "text", "text": "Pick a move"})
        self.assertEqual(content[1]["type"], "image_url")
        image_url = content[1]["image_url"]["url"]
        self.assertTrue(image_url.startswith(DATA_URL_PREFIX))
        decoded = base64.b64decode(image_url[len(DATA_URL_PREFIX) :], validate=True)
        self.assertTrue(decoded.startswith(PNG_SIGNATURE))
        np.testing.assert_array_equal(decode_png_numpy(decoded), frame)

    def test_text_only_when_image_disabled_or_frame_missing(self):
        frame = sample_frame()
        scenarios = (
            ("include_image=False", True, False, frame),
            ("frame is None", True, True, None),
        )
        for label, _include_image, model_include_image, context_frame in scenarios:
            with self.subTest(label=label):
                captured = {}
                model = MultimodalMoveModel(
                    api_base="http://localhost:1234/v1",
                    model="m",
                    include_image=model_include_image,
                )
                with patch("urllib.request.urlopen", self._capture_model(captured, "click:0")):
                    token = model.propose_context(self._context(context_frame), 0)
                self.assertEqual(token, "click:0")
                body = json.loads(captured["request"].data.decode("utf-8"))
                content = body["messages"][-1]["content"]
                self.assertIsInstance(content, str)
                self.assertEqual(content, "Pick a move")

        # A context with no frame entry at all is also text-only.
        captured = {}
        model = MultimodalMoveModel(api_base="http://localhost:1234/v1", model="m")
        context_without_frame = PlanContext(
            candidates=("click:0",), prompt="Pick a move", metadata={}
        )
        with patch("urllib.request.urlopen", self._capture_model(captured, "click:0")):
            self.assertEqual(model.propose_context(context_without_frame, 0), "click:0")
        body = json.loads(captured["request"].data.decode("utf-8"))
        self.assertIsInstance(body["messages"][-1]["content"], str)

        # propose() never attaches an image either.
        captured = {}
        with patch("urllib.request.urlopen", self._capture_model(captured, "click:0")):
            self.assertEqual(model.propose("Pick a move", ("click:0",), 0), "click:0")
        body = json.loads(captured["request"].data.decode("utf-8"))
        self.assertEqual(body["messages"][-1]["content"], "Pick a move")

    def test_transport_error_becomes_move_model_error(self):
        model = MultimodalMoveModel(api_base="http://localhost:1234/v1", model="m")
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            with self.assertRaises(MoveModelError) as raised:
                model.propose_context(self._context(sample_frame()), 0)
        self.assertIn("offline", str(raised.exception))

    def test_malformed_response_becomes_move_model_error(self):
        model = MultimodalMoveModel(api_base="http://localhost:1234/v1", model="m")
        with patch(
            "urllib.request.urlopen", lambda request, timeout=None: FakeResponse({"nope": 1})
        ):
            with self.assertRaises(MoveModelError):
                model.propose_context(self._context(None), 0)

    def test_build_multimodal_model(self):
        self.assertIsNone(build_multimodal_model(None, None))
        with self.assertRaises(ValueError):
            build_multimodal_model("http://localhost:1234/v1", None)
        with self.assertRaises(ValueError):
            build_multimodal_model(None, "m")
        model = build_multimodal_model("http://localhost:1234/v1", "m", include_image=False)
        self.assertIsInstance(model, MultimodalMoveModel)
        self.assertFalse(model.include_image)


class TestExtractCandidate(unittest.TestCase):
    def test_containment_and_longest_first(self):
        self.assertEqual(
            extract_candidate("I choose key:ArrowLeft now", ("key:ArrowLeft", "key:ArrowRight")),
            "key:ArrowLeft",
        )
        self.assertEqual(
            extract_candidate("click:10", ("click:1", "click:10")),
            "click:10",
        )
        self.assertEqual(
            extract_candidate("please click:0", ("click:0", "click:0.5000,0.5000")),
            "click:0",
        )

    def test_coordinate_normalisation(self):
        candidates = ("click:0.5000,0.2500", "key:ArrowLeft")
        self.assertEqual(extract_candidate("go click:0.5,0.25", candidates), "click:0.5000,0.2500")
        self.assertEqual(
            extract_candidate("go click: 0.5, 0.25", candidates), "click:0.5000,0.2500"
        )
        self.assertEqual(
            extract_candidate("click:0.5000,0.2500", candidates), "click:0.5000,0.2500"
        )

    def test_click_zero_vs_coordinate_boundary(self):
        candidates = ("click:0", "click:0.5000,0.5000")
        self.assertEqual(
            extract_candidate("click:0.5000,0.5000", candidates),
            "click:0.5000,0.5000",
        )
        # The index token must not match as a prefix of a longer token.
        self.assertIsNone(extract_candidate("click:0.5000,0.5000", ("click:0",)))
        self.assertIsNone(extract_candidate("click:10", ("click:1",)))
        self.assertEqual(extract_candidate("click:0 ", ("click:0",)), "click:0")

    def test_no_match_and_non_string(self):
        candidates = ("key:ArrowLeft", "click:0")
        self.assertIsNone(extract_candidate("nothing legal here", candidates))
        self.assertIsNone(extract_candidate("key:ArrowLeft", ()))
        self.assertIsNone(extract_candidate("click:1.5,0.5", ("click:0.5000,0.5000",)))
        for text in (None, 123, b"key:ArrowLeft"):
            with self.subTest(text=text):
                self.assertIsNone(extract_candidate(text, candidates))


class TestScriptedAndHeuristicModels(unittest.TestCase):
    def test_scripted_replay_is_deterministic(self):
        candidates = ("key:ArrowLeft", "click:0", "key:Enter")

        def replay(model):
            # Each propose call consumes one scripted token, in order.
            return [model.propose("any prompt", candidates, 0) for _ in range(3)]

        expected = ["key:ArrowLeft", "click:0", None]
        self.assertEqual(replay(ScriptedMoveModel(("key:ArrowLeft", "click:0"))), expected)
        self.assertEqual(replay(ScriptedMoveModel(("key:ArrowLeft", "click:0"))), expected)
        model = ScriptedMoveModel(("key:ArrowLeft", "click:0"))
        self.assertEqual(replay(model), expected)
        model.reset()
        self.assertEqual(replay(model), expected)
        self.assertEqual(ScriptedMoveModel(["key:Enter"]).tokens, ("key:Enter",))
        self.assertEqual(
            ScriptedMoveModel(("key:Enter",)).propose("p", candidates, 0),
            "key:Enter",
        )

    def test_scripted_rejects_non_candidate_and_bad_tokens(self):
        model = ScriptedMoveModel(("not-a-candidate", "key:ArrowLeft"))
        # A non-candidate entry is consumed and reported as None.
        self.assertIsNone(model.propose("p", ("key:ArrowLeft",), 0))
        self.assertEqual(model.propose("p", ("key:ArrowLeft",), 1), "key:ArrowLeft")
        for tokens in ("key:ArrowLeft", ("",), (123,), None):
            with self.subTest(tokens=tokens):
                with self.assertRaises(ValueError):
                    ScriptedMoveModel(tokens)

    def test_heuristic_is_deterministic(self):
        model = HeuristicMoveModel()
        cases = (
            ("pick a move", ("click:0", "key:ArrowLeft"), "key:ArrowLeft"),
            ("Cookie consent dialog", ("key:ArrowLeft", "click:0"), "click:0"),
            ("dialog open", ("key:ArrowLeft", "click:0"), "click:0"),
            ("pick a move", ("click:0",), "click:0"),
            ("pick a move", ("click:0.5000,0.5000",), "click:0.5000,0.5000"),
        )
        for _ in range(2):
            for prompt, candidates, expected in cases:
                with self.subTest(prompt=prompt, candidates=candidates):
                    self.assertEqual(model.propose(prompt, candidates, 0), expected)
            self.assertIsNone(model.propose("pick a move", ("key:ArrowLeft",), 1))
            self.assertIsNone(model.propose("pick a move", (), 0))


class TestSlowPlannerProposeContext(unittest.TestCase):
    def _agent(self, model, **kwargs):
        options = dict(
            planner=web_context,
            encoder=web_encoder,
            model=model,
            fallback=web_fallback,
            max_retries=2,
            seed=0,
        )
        options.update(kwargs)
        return SlowPlannerAgent(**options)

    def test_uses_propose_context_when_present(self):
        model = RecordingContextModel(["key:ArrowLeft"])
        agent = self._agent(model)
        obs = make_obs(sample_dom(), frame=sample_frame())
        action = agent.act(obs)
        self.assertEqual(action, KeyAction(keys=("ArrowLeft",), hold_ms=0))
        self.assertEqual(model.propose_calls, [])
        self.assertEqual(len(model.context_calls), 1)
        context, attempt = model.context_calls[0]
        self.assertEqual(attempt, 0)
        self.assertIsInstance(context, PlanContext)
        self.assertIn("2048 Test Title", context.prompt)
        self.assertIs(context.metadata["frame"], obs.frame)
        self.assertEqual(agent.last_trace.source, "model")
        self.assertEqual(agent.last_trace.token, "key:ArrowLeft")
        self.assertEqual(agent.last_trace.model_calls, 1)

    def test_propose_context_retries_with_attempt_numbers(self):
        model = RecordingContextModel(["nope", "key:ArrowLeft"])
        agent = self._agent(model)
        action = agent.act(make_obs(sample_dom()))
        self.assertEqual(action, KeyAction(keys=("ArrowLeft",), hold_ms=0))
        self.assertEqual([attempt for _, attempt in model.context_calls], [0, 1])
        self.assertEqual(agent.last_trace.rejected, ("nope",))
        self.assertEqual(model.propose_calls, [])

    def test_falls_back_to_propose_without_context_hook(self):
        agent = self._agent(ScriptedMoveModel(("key:ArrowLeft",)))
        action = agent.act(make_obs(sample_dom()))
        self.assertEqual(action, KeyAction(keys=("ArrowLeft",), hold_ms=0))
        self.assertEqual(agent.last_trace.source, "model")
        self.assertEqual(agent.last_trace.token, "key:ArrowLeft")

    def test_scripted_miss_uses_web_fallback(self):
        agent = self._agent(ScriptedMoveModel(("stale-token",)))
        # The scripted model only ever offers a non-candidate, so the planner
        # exhausts its attempts and the web fallback picks an arrow key.
        dom = sample_dom()
        dom["dialogs"] = []
        action = agent.act(make_obs(dom))
        self.assertEqual(agent.last_trace.source, "fallback")
        self.assertEqual(agent.last_trace.token, "key:ArrowUp")
        self.assertEqual(action, KeyAction(keys=("ArrowUp",), hold_ms=0))


class TestLocalWebServer(unittest.TestCase):
    def test_serves_2048_mirror_over_http(self):
        self.assertTrue(MIRROR_2048.is_dir(), f"2048 mirror is missing: {MIRROR_2048}")
        with LocalWebServer(MIRROR_2048) as server:
            self.assertTrue(server.url.startswith("http://127.0.0.1:"))
            for path in ("/", "/index.html"):
                with self.subTest(path=path):
                    with urllib.request.urlopen(server.url + path, timeout=5) as response:
                        self.assertEqual(response.getcode(), 200)
                        body = response.read().decode("utf-8")
                    self.assertIn("2048", body)


@unittest.skipUnless(HAS_BROWSER, "Playwright with a usable browser is not installed")
class TestLive2048Mirror(unittest.TestCase):
    def test_mirror_reset_and_three_arrow_left_steps(self):
        with LocalWebServer(MIRROR_2048) as server:
            env = BrowserGameEnv(
                server.url + "/",
                viewport=(800, 600),
                capture_dom=True,
                dom_extractor=DEFAULT_DOM_EXTRACTOR,
            )
            agent = SlowPlannerAgent(
                planner=web_context,
                encoder=web_encoder,
                model=ScriptedMoveModel(("key:ArrowLeft", "key:ArrowLeft", "key:ArrowLeft")),
                fallback=web_fallback,
                max_retries=2,
                seed=0,
            )
            try:
                try:
                    obs = env.reset()
                except BrowserUnavailableError as exc:
                    self.skipTest(str(exc))
                dom = obs.dom_state or {}
                title_and_text = f"{dom.get('title') or ''} {dom.get('text') or ''}"
                self.assertIn("2048", title_and_text)
                for _ in range(3):
                    action = agent.act(obs)
                    self.assertIsInstance(action, KeyAction)
                    self.assertEqual(action.keys, ("ArrowLeft",))
                    obs = env.step(action)
                self.assertEqual(obs.step, 3)
                self.assertEqual(agent.last_trace.token, "key:ArrowLeft")
            finally:
                env.close()


@unittest.skipUnless(
    HAS_BROWSER and bool(os.environ.get("UGA_LIVE_WEB")),
    "live external web tests require a browser and UGA_LIVE_WEB",
)
class TestLiveExternalWeb(unittest.TestCase):
    def _assert_page_has_title_or_text(self, url):
        env = BrowserGameEnv(
            url,
            viewport=(800, 600),
            capture_pixels=False,
            capture_dom=True,
            dom_extractor=DEFAULT_DOM_EXTRACTOR,
        )
        try:
            try:
                obs = env.reset()
            except BrowserUnavailableError as exc:
                self.skipTest(str(exc))
            dom = obs.dom_state or {}
            title_or_text = f"{dom.get('title') or ''} {dom.get('text') or ''}".strip()
            self.assertTrue(title_or_text, f"expected a non-empty title/text from {url}")
        finally:
            env.close()

    def test_live_2048_org(self):
        self._assert_page_has_title_or_text("https://www.2048.org/")

    def test_live_chiark_fifteen(self):
        self._assert_page_has_title_or_text(
            "https://www.chiark.greenend.org.uk/~sgtatham/puzzles/html/fifteen.html"
        )


if __name__ == "__main__":
    unittest.main()
