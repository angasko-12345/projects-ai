"""Unit tests for the optional local OCR module (fake engine, no network)."""

try:
    from . import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect
except ImportError:  # run as script or discovered top-level: no package context
    import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect

import contextlib
import io
import sys
import types
import unittest
import unittest.mock

import numpy as np

from environment import ocr
from environment.ocr import OcrRegion, available, click_targets, extract, hud_numbers

_FRAME = np.zeros((20, 30, 3), dtype=np.uint8)


def _region(text, x=0, y=0, w=10, h=10, confidence=0.9):
    return OcrRegion(text=text, x=x, y=y, w=w, h=h, confidence=confidence)


class _FakeEngine:
    """Callable stand-in for a RapidOCR instance."""

    def __init__(self, raw=None, error=None):
        self.raw = raw
        self.error = error
        self.calls = []

    def __call__(self, frame):
        self.calls.append(frame)
        if self.error is not None:
            raise self.error
        return self.raw


class _OcrStateTestCase(unittest.TestCase):
    """Reset the module-level engine/warning caches around every test."""

    def setUp(self):
        self._saved = (ocr._engine, ocr._engine_failed, ocr._warned)
        ocr._engine = None
        ocr._engine_failed = False
        ocr._warned = False

    def tearDown(self):
        ocr._engine, ocr._engine_failed, ocr._warned = self._saved


class TestOcrRegion(unittest.TestCase):
    def test_center(self):
        self.assertEqual(_region("hi", x=10, y=20, w=30, h=40).center(), (25, 40))
        self.assertEqual(_region("hi", x=0, y=0, w=1, h=1).center(), (0, 0))
        self.assertEqual(_region("hi", x=5, y=7, w=0, h=0).center(), (5, 7))


class TestHudNumbers(unittest.TestCase):
    def test_parsing_table(self):
        cases = [
            ("Score: 1,200", {"score": 1200.0}),
            ("Health 75%", {"health": 75.0}),
            ("1200", {"n0": 1200.0}),
            ("Level 3", {"level": 3.0}),
            ("Combo x3", {"combo": 3.0}),
            ("Speed 12.5", {"speed": 12.5}),
            ("Moves: 0", {"moves": 0.0}),
            ("no numbers here", {}),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(hud_numbers([_region(text)]), expected)

    def test_bare_numbers_numbered_in_reading_order(self):
        regions = [
            _region("300", x=0, y=20),
            _region("100", x=50, y=0),
            _region("200", x=0, y=0),
        ]
        self.assertEqual(hud_numbers(regions), {"n0": 200.0, "n1": 100.0, "n2": 300.0})

    def test_duplicate_labels_are_preserved_with_suffixes(self):
        regions = [
            _region("Score 10", x=0, y=0),
            _region("Score 20", x=0, y=10),
        ]
        self.assertEqual(hud_numbers(regions), {"score": 10.0, "score2": 20.0})

    def test_every_token_in_a_region_is_pulled(self):
        self.assertEqual(hud_numbers([_region("10x20")]), {"n0": 10.0, "n1": 20.0})
        self.assertEqual(
            hud_numbers([_region("Score 10 Lives 3")]),
            {"score": 10.0, "score2": 3.0},
        )

    def test_empty_regions(self):
        self.assertEqual(hud_numbers([]), {})


class TestClickTargets(unittest.TestCase):
    def setUp(self):
        self.regions = [
            _region("Play", x=1, y=2, w=30, h=10, confidence=0.7),
            _region("Play again", x=4, y=5, w=20, h=10, confidence=0.95),
            _region("Quit", x=7, y=8, w=10, h=10, confidence=0.99),
            _region("   ", x=0, y=0, w=5, h=5, confidence=1.0),
        ]

    def test_empty_keywords_returns_all_non_empty_by_confidence(self):
        targets = click_targets(self.regions)
        self.assertEqual([target["text"] for target in targets], ["Quit", "Play again", "Play"])
        self.assertEqual(targets[0], {"text": "Quit", "x": 7, "y": 8, "w": 10, "h": 10})

    def test_keyword_filter_is_case_insensitive_substring(self):
        targets = click_targets(self.regions, keywords=("PLAY",))
        self.assertEqual([target["text"] for target in targets], ["Play again", "Play"])
        self.assertEqual(click_targets(self.regions, keywords=("missing",)), [])

    def test_multiple_keywords_match_any(self):
        targets = click_targets(self.regions, keywords=("quit", "play"))
        self.assertEqual(len(targets), 3)


class TestExtractMissingPackage(_OcrStateTestCase):
    def test_missing_package_returns_none_and_warns_once(self):
        stderr = io.StringIO()
        with unittest.mock.patch.dict(sys.modules, {"rapidocr_onnxruntime": None}):
            with contextlib.redirect_stderr(stderr):
                self.assertIsNone(extract(_FRAME))
                self.assertIsNone(extract(_FRAME))
        message = stderr.getvalue()
        self.assertEqual(message.count("rapidocr-onnxruntime not installed"), 1)
        self.assertIn("requirements-desktop-smart.txt", message)
        self.assertFalse(available())

    def test_invalid_frames_return_none_without_engine(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            self.assertIsNone(extract(None))
            self.assertIsNone(extract(np.zeros((5, 5), dtype=np.uint8)))
            self.assertIsNone(extract("not a frame"))
        self.assertEqual(stderr.getvalue(), "")


class TestExtractWithFakeEngine(_OcrStateTestCase):
    def test_tuple_results_converted_and_filtered(self):
        raw_results = [
            [[[10, 20], [50, 20], [50, 40], [10, 40]], "Score 10", 0.9],
            [np.array([[0, 0], [8, 0], [8, 4], [0, 4]]), "Low", 0.4],
            ["garbage", "Skip me", 0.99],
            [[[1, 1], [3, 1], [3, 3], [1, 3]], "weak score", "not-a-float"],
        ]
        engine = _FakeEngine(raw=(raw_results, [0.1, 0.2]))
        ocr._engine = engine
        regions = extract(_FRAME)
        self.assertEqual(engine.calls, [_FRAME])
        self.assertEqual(regions, [_region("Score 10", x=10, y=20, w=40, h=20, confidence=0.9)])
        self.assertTrue(available())

    def test_bare_list_results_and_caps(self):
        def box(x, y):
            return [[x, y], [x + 4, y], [x + 4, y + 4], [x, y + 4]]

        raw = [
            [box(0, 0), "One", 0.9],
            [box(5, 5), "Two", 0.8],
            [box(9, 9), "Three", 0.7],
        ]
        ocr._engine = _FakeEngine(raw=raw)
        self.assertEqual(
            [region.text for region in extract(_FRAME, max_regions=2)],
            ["One", "Two"],
        )
        ocr._engine = _FakeEngine(raw=raw)
        self.assertEqual(
            [region.text for region in extract(_FRAME, min_confidence=0.85)],
            ["One"],
        )

    def test_no_text_detected_returns_empty_list(self):
        ocr._engine = _FakeEngine(raw=(None, [0.1]))
        self.assertEqual(extract(_FRAME), [])

    def test_inference_failure_returns_none_and_warns_once(self):
        ocr._engine = _FakeEngine(error=RuntimeError("boom"))
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            self.assertIsNone(extract(_FRAME))
            self.assertIsNone(extract(_FRAME))
        self.assertEqual(stderr.getvalue().count("ocr:"), 1)


class TestAvailableWithFakeModule(_OcrStateTestCase):
    def test_available_does_not_instantiate_and_extract_does(self):
        instances = []

        class FakeRapidOCR:
            def __init__(self):
                instances.append(self)

            def __call__(self, frame):
                return ([[[[0, 0], [4, 0], [4, 4], [0, 4]], "Hello", 0.99]], [0.1])

        module = types.ModuleType("rapidocr_onnxruntime")
        module.RapidOCR = FakeRapidOCR
        with unittest.mock.patch.dict(sys.modules, {"rapidocr_onnxruntime": module}):
            self.assertTrue(available())
            self.assertEqual(instances, [])
            regions = extract(_FRAME)
            self.assertEqual(len(instances), 1)
            self.assertEqual(regions, [_region("Hello", x=0, y=0, w=4, h=4, confidence=0.99)])


if __name__ == "__main__":
    unittest.main()
