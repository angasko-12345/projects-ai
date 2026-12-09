import unittest
from datetime import datetime, timedelta, timezone

from agent_bridge.routing import (
    auto_target,
    auto_turn_decision,
    choose_task_assignee,
    presence_is_online,
    relay_gate,
    validate_message_kind,
    validate_relay_mode,
    validate_task_transition,
)


def _iso(moment):
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


class PresenceTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

    def test_recent_is_online(self):
        self.assertTrue(presence_is_online(_iso(self.now - timedelta(seconds=30)), self.now))

    def test_boundary_is_online(self):
        self.assertTrue(presence_is_online(_iso(self.now - timedelta(seconds=90)), self.now))

    def test_stale_is_offline(self):
        self.assertFalse(presence_is_online(_iso(self.now - timedelta(seconds=91)), self.now))

    def test_custom_ttl(self):
        self.assertTrue(
            presence_is_online(
                _iso(self.now - timedelta(seconds=10)), self.now, ttl_seconds=15
            )
        )
        self.assertFalse(
            presence_is_online(
                _iso(self.now - timedelta(seconds=20)), self.now, ttl_seconds=15
            )
        )

    def test_missing_or_bad_is_offline(self):
        self.assertFalse(presence_is_online(None, self.now))
        self.assertFalse(presence_is_online("", self.now))
        self.assertFalse(presence_is_online("not-a-time", self.now))

    def test_future_is_offline(self):
        self.assertFalse(presence_is_online(_iso(self.now + timedelta(seconds=5)), self.now))


class MessageKindTests(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(validate_message_kind(None), "message")
        self.assertEqual(validate_message_kind(""), "message")

    def test_valid_kinds_normalize(self):
        self.assertEqual(validate_message_kind("response"), "response")
        self.assertEqual(validate_message_kind(" NOTE "), "note")

    def test_gui_compose_kinds_accepted(self):
        self.assertEqual(validate_message_kind("question"), "question")
        self.assertEqual(validate_message_kind("proposal"), "proposal")
        self.assertEqual(validate_message_kind("message"), "message")

    def test_invalid_kind_raises(self):
        with self.assertRaises(ValueError):
            validate_message_kind("shout")


class RelayGateTests(unittest.TestCase):
    def test_truth_table(self):
        cases = [
            # (mode, has_to, is_user, expected needs approval)
            ("pending_approval", True, False, True),
            ("pending_approval", True, True, False),
            ("pending_approval", False, False, False),
            ("pending_approval", False, True, False),
            ("direct", True, False, False),
            ("direct", True, True, False),
            ("direct", False, False, False),
            ("direct", False, True, False),
        ]
        for mode, has_to, is_user, expected in cases:
            with self.subTest(mode=mode, has_to=has_to, is_user=is_user):
                self.assertIs(relay_gate(mode, has_to, is_user), expected)

    def test_validate_relay_mode(self):
        self.assertEqual(validate_relay_mode("direct"), "direct")
        self.assertEqual(validate_relay_mode(" PENDING_APPROVAL "), "pending_approval")
        with self.assertRaises(ValueError):
            validate_relay_mode("bogus")
        with self.assertRaises(ValueError):
            relay_gate("bogus", True, False)


class AutoTurnDecisionTests(unittest.TestCase):
    def test_truth_table(self):
        cases = [
            # (auto_on, used, max_turns, has_target, is_user, expected)
            (True, 0, 5, True, False, "deliver"),
            (True, 4, 5, True, False, "deliver"),
            (True, 5, 5, True, False, "pend"),
            (True, 6, 5, True, False, "pend"),
            (False, 0, 5, True, False, "gate"),
            (True, 0, 5, False, False, "gate"),
            (True, 0, 5, True, True, "gate"),
            (True, 9, 5, True, True, "gate"),
            (False, 9, 5, False, True, "gate"),
        ]
        for auto_on, used, max_turns, has_target, is_user, expected in cases:
            with self.subTest(
                auto_on=auto_on, used=used, has_target=has_target, is_user=is_user
            ):
                self.assertEqual(
                    auto_turn_decision(
                        auto_on, used, max_turns, has_target, is_user
                    ),
                    expected,
                )


class AutoTargetTests(unittest.TestCase):
    def test_two_members_other(self):
        members = ["tab:claude-1", "tab:claude-2"]
        self.assertEqual(auto_target(members, "tab:claude-1"), "tab:claude-2")
        self.assertEqual(auto_target(members, "tab:claude-2"), "tab:claude-1")

    def test_round_robin_three_or_more(self):
        members = ["a", "b", "c"]
        self.assertEqual(auto_target(members, "a"), "b")
        self.assertEqual(auto_target(members, "b"), "c")
        self.assertEqual(auto_target(members, "c"), "a")

    def test_none_cases(self):
        self.assertIsNone(auto_target([], "a"))
        self.assertIsNone(auto_target(["a"], "a"))
        self.assertIsNone(auto_target(["a", "b"], "c"))
        self.assertIsNone(auto_target(["a", "b"], ""))
        self.assertIsNone(auto_target(None, "a"))


class TaskTransitionTests(unittest.TestCase):
    def test_allowed(self):
        self.assertTrue(validate_task_transition("open", "in_progress"))
        self.assertTrue(validate_task_transition("open", "done"))
        self.assertTrue(validate_task_transition("in_progress", "blocked"))
        self.assertTrue(validate_task_transition("blocked", "open"))

    def test_invalid(self):
        with self.assertRaises(ValueError):
            validate_task_transition("done", "open")
        with self.assertRaises(ValueError):
            validate_task_transition("cancelled", "in_progress")
        with self.assertRaises(ValueError):
            validate_task_transition("open", "nope")
        with self.assertRaises(ValueError):
            validate_task_transition("nope", "open")


class AssigneeTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        recent = _iso(self.now - timedelta(seconds=5))
        stale = _iso(self.now - timedelta(seconds=500))
        self.agents = [
            {"name": "zeta", "online": True, "capabilities": ["code"]},
            {"name": "anna", "online": True, "capabilities": ["docs"]},
            {"name": "mike", "online": False, "capabilities": ["code"]},
            {"name": "old", "last_seen_at": stale, "capabilities": ["code"]},
            {"name": "fresh-by-time", "last_seen_at": recent, "capabilities": []},
        ]

    def test_explicit_online_capable_wins(self):
        self.assertEqual(
            choose_task_assignee(
                self.agents, required_capability="code", explicit="zeta", now=self.now
            ),
            "zeta",
        )

    def test_explicit_offline_falls_through_to_capable(self):
        self.assertEqual(
            choose_task_assignee(
                self.agents, required_capability="code", explicit="mike", now=self.now
            ),
            "zeta",
        )

    def test_first_online_capable_sorted_by_name(self):
        self.assertEqual(
            choose_task_assignee(self.agents, required_capability="code", now=self.now),
            "zeta",
        )
        self.assertEqual(
            choose_task_assignee(self.agents, required_capability="docs", now=self.now),
            "anna",
        )

    def test_fallback_first_online_sorted_by_name(self):
        self.assertEqual(
            choose_task_assignee(self.agents, required_capability="missing", now=self.now),
            "anna",
        )

    def test_presence_by_last_seen(self):
        agents = [{"name": "timed", "last_seen_at": _iso(self.now)}]
        self.assertEqual(choose_task_assignee(agents, now=self.now), "timed")

    def test_none_online(self):
        agents = [{"name": "a", "online": False}, {"name": "b", "online": False}]
        self.assertIsNone(choose_task_assignee(agents, now=self.now))
        self.assertIsNone(choose_task_assignee([], now=self.now))

    def test_json_string_capabilities(self):
        agents = [{"name": "j", "online": True, "capabilities": '["code"]'}]
        self.assertEqual(
            choose_task_assignee(agents, required_capability="code", now=self.now), "j"
        )


if __name__ == "__main__":
    unittest.main()
