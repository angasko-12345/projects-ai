"""Regression tests for Qt-free presentation helpers in gui/format.py."""

from __future__ import annotations

import unittest

from agentops.gui.format import format_duration, short_id


class FormatDurationRegressions(unittest.TestCase):
    def test_just_under_a_minute_does_not_print_60_seconds(self):
        # A plain ``value < 60`` check renders 59.96 s as "60.0s", which reads
        # as a minute without being one. It must carry into "1m 00s".
        self.assertEqual(format_duration(59.96), "1m 00s")
        self.assertEqual(format_duration(59.999), "1m 00s")

    def test_ordinary_durations_stay_unchanged(self):
        self.assertEqual(format_duration(None), "-")
        self.assertEqual(format_duration(-1), "-")
        self.assertEqual(format_duration(0), "0.0s")
        self.assertEqual(format_duration(12.34), "12.3s")
        self.assertEqual(format_duration(59.9), "59.9s")
        self.assertEqual(format_duration(60), "1m 00s")
        self.assertEqual(format_duration(125), "2m 05s")
        self.assertEqual(format_duration(3599.4), "59m 59s")
        self.assertEqual(format_duration(3599.6), "1h 00m")
        self.assertEqual(format_duration(3900), "1h 05m")
        self.assertEqual(format_duration("bad"), "bad")


class ShortIdRegressions(unittest.TestCase):
    def test_short_ids_pass_through(self):
        self.assertEqual(short_id("abc123", 8), "abc123")
        self.assertEqual(short_id("", 8), "")

    def test_long_uuid_truncates_to_length(self):
        value = "5a848b1e9c2d4f6a8b1e9c2d4f6a8b1e9"
        self.assertEqual(short_id(value, 8), value[:8])

    def test_prefixed_ids_keep_their_distinguishing_suffix(self):
        # Failure rows carry short sequential ids ("failure-0", ...). Cutting
        # them to the column length left every row reading "failure-", so
        # rows could not be told apart.
        self.assertEqual(short_id("failure-0", 8), "failure-0")
        self.assertEqual(short_id("failure-12", 8), "failure-12")
        self.assertEqual(short_id("failure-1234", 8), "failure-1234")

    def test_far_over_limit_still_truncates(self):
        self.assertEqual(short_id("failure-12345", 8), "failure-")

    def test_tail_mode_keeps_the_distinguishing_suffix(self):
        # ``failure-`` prefixed ids all share a head; the unique part is the
        # tail, so failure tables render the trailing characters instead.
        self.assertEqual(short_id("failure-71f34b4e9d2a", 8, tail=True), "4b4e9d2a")
        self.assertEqual(short_id("abc", 8, tail=True), "abc")
        self.assertEqual(short_id("", 8, tail=True), "")


if __name__ == "__main__":
    unittest.main()
