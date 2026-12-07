"""Sample-sheet printing must survive legacy Windows console encodings.

A sampled generation can contain U+FFFD (undecodable bytes decoded with
replacement) or other non-cp1252 characters. On a cp1252 console a plain
print of that raised UnicodeEncodeError after all scoring was done, which
also killed the kaggle-recipe end-to-end test with no summary. The print
path now reconfigures stdout to UTF-8/replace first.
"""

import contextlib
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.evaluate import _print_samples

ROWS = [
    {
        "prompt": "Once upon a time \ufffd",
        "greedy": "there was a \ufffd dragon \u2603",
        "greedy_repetition": 0.0,
        "sampled": "a \ufffd generated \u2603 story",
        "sampled_repetition": 0.5,
        "sampled_ended_with_eos": False,
    }
]


class TestPrintSamplesSurvivesCp1252(unittest.TestCase):
    def test_cp1252_stdout_does_not_raise(self):
        raw = io.BytesIO()
        wrapper = io.TextIOWrapper(raw, encoding="cp1252")
        real_stdout = sys.stdout
        try:
            sys.stdout = wrapper
            _print_samples(ROWS)  # must not raise UnicodeEncodeError
            wrapper.flush()
        finally:
            sys.stdout = real_stdout
            wrapper.detach()
        text = raw.getvalue().decode("utf-8")
        self.assertIn("\ufffd", text)
        self.assertIn("\u2603", text)
        self.assertIn("[sampled]", text)

    def test_stringio_capture_still_works(self):
        # Streams without reconfigure (test capture) are left alone.
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            _print_samples(ROWS)
        self.assertIn("[greedy]", out.getvalue())


if __name__ == "__main__":
    unittest.main()
