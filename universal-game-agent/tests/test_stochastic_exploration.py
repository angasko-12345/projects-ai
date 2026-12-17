"""Stochastic exploration, multi-step cycle breaking and transient HTTP resilience."""

try:
    from . import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect
except ImportError:  # run as script or discovered top-level: no package context
    import _bootstrap  # noqa: F401

import json
import random
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

import numpy as np

from agent.adaptive_explorer import AdaptiveExplorerAgent
from agent.chess_planner import OpenAICompatibleMoveModel
from agent.slow_planner import MoveModelError, PlanContext, SlowPlannerAgent, softmax_choice
from agent.uga import _resolve_temperature, build_parser as build_uga_parser
from agent.web_game_agent import (
    HeuristicMoveModel,
    MultimodalMoveModel,
    TurnMemory,
    build_multimodal_model,
    candidate_tokens,
    web_context,
)
from environment.browser_env import (
    DEFAULT_DOM_EXTRACTOR,
    BrowserGameEnv,
    BrowserUnavailableError,
    browser_available,
)

try:
    from ._http_fixture import LocalWebServer
except ImportError:  # run as a top-level module from the tests directory
    from _http_fixture import LocalWebServer

PRODUCT_ROOT = Path(__file__).resolve().parents[1]
MIRROR_2048 = PRODUCT_ROOT / "games" / "web" / "external" / "2048"
HAS_BROWSER = browser_available()


class _Obs:
    def __init__(self, dom_state, frame=None):
        self.dom_state = dom_state
        self.frame = frame
        self.url = ""


def _dom(text):
    return {"text": text, "labels": [], "elements": []}


def _board_dom(text):
    return {
        "text": text,
        "labels": [],
        "elements": [
            {"tag": "div", "text": "a1", "x": 0.1, "y": 0.1},
            {"tag": "div", "text": "a2", "x": 0.2, "y": 0.2},
            {"tag": "div", "text": "a3", "x": 0.3, "y": 0.3},
        ],
        "canvases": [],
    }


def _frame(value):
    return np.full((40, 60), value, dtype=np.uint8)


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def chat_response(content):
    return {"choices": [{"message": {"content": content}}]}


def _slow_planner_sequence(seed):
    agent = SlowPlannerAgent(
        planner=lambda obs: PlanContext(candidates=("a", "b", "c", "d")),
        encoder=lambda obs, token: token,
        fallback=lambda context, rng: rng.choice(context.candidates),
        seed=seed,
    )
    return [agent.act(None) for _ in range(24)]


def _explorer_token_sequence(seed):
    agent = AdaptiveExplorerAgent(seed=seed, probe_steps=3, probe_seconds=1000.0, stall_steps=1000)
    info = agent._obs_info(_Obs(_board_dom("board"), _frame(10)))
    tokens = []
    for _ in range(16):
        agent._turnbased_action(info)
        tokens.append(agent._pending["token"])
    return tokens


def _heuristic_order(seed):
    model = HeuristicMoveModel(rng=None if seed is None else random.Random(seed))
    context = PlanContext(
        candidates=("key:a", "key:b", "key:c", "key:d", "key:e", "key:f"),
        prompt="",
        metadata={"dom_state": {}},
    )
    return [model.propose_context(context, attempt) for attempt in range(6)]


class TestOsEntropyDefaults(unittest.TestCase):
    def test_slow_planner_unseeded_differs_and_seeded_reproduces(self):
        self.assertNotEqual(_slow_planner_sequence(None), _slow_planner_sequence(None))
        self.assertEqual(_slow_planner_sequence(42), _slow_planner_sequence(42))

    def test_adaptive_explorer_unseeded_differs_and_seeded_reproduces(self):
        self.assertNotEqual(_explorer_token_sequence(None), _explorer_token_sequence(None))
        self.assertEqual(_explorer_token_sequence(42), _explorer_token_sequence(42))
        self.assertIsNone(
            AdaptiveExplorerAgent(seed=None, probe_steps=3, probe_seconds=1.0).describe()["seed"]
        )

    def test_heuristic_unseeded_differs_and_seeded_reproduces(self):
        firsts = {_heuristic_order(None)[0] for _ in range(12)}
        self.assertGreater(len(firsts), 1)
        self.assertEqual(_heuristic_order(42), _heuristic_order(42))

    def test_uga_cli_defaults_to_os_entropy_and_resolves_temperature(self):
        parser = build_uga_parser()
        live = parser.parse_args(["play", "--url", "https://example.test/game"])
        self.assertIsNone(live.seed)
        self.assertIsNone(live.temperature)
        self.assertEqual(_resolve_temperature(live), 0.4)
        seeded = parser.parse_args(["play", "--url", "https://example.test/game", "--seed", "42"])
        self.assertEqual(_resolve_temperature(seeded), 0.0)
        explicit = parser.parse_args(
            ["play", "--url", "https://example.test/game", "--seed", "42", "--temperature", "0.7"]
        )
        self.assertEqual(_resolve_temperature(explicit), 0.7)

    def test_softmax_choice_is_seeded_and_samples_ties(self):
        values = [1.0, 1.0, 1.0, 1.0]
        draws = [
            softmax_choice(values, temperature=0.5, rng=random.Random(seed)) for seed in range(20)
        ]
        self.assertEqual(set(draws), {0, 1, 2, 3})
        self.assertEqual(
            [softmax_choice(values, temperature=0.5, rng=random.Random(7)) for _ in range(3)],
            [softmax_choice(values, temperature=0.5, rng=random.Random(7)) for _ in range(3)],
        )
        self.assertEqual(softmax_choice([0.1, 5.0, 0.2], temperature=0.0), 1)
        self.assertEqual(
            softmax_choice([0.1, float("inf"), 0.2], temperature=0.5, rng=random.Random(0)), 1
        )


class TestMultiStepCycleDetection(unittest.TestCase):
    def test_turn_memory_cools_the_closing_edge_of_a_b_a(self):
        memory = TurnMemory(ring_size=8, cycle_cooldown=3)
        memory.reset(_Obs(_dom("A")))
        memory.record("key:close", _Obs(_dom("B")))
        memory.record("key:open", _Obs(_dom("A")))
        self.assertEqual(len(memory.recent_states), 3)
        memory.record("key:neutral", _Obs(_dom("B")))
        self.assertIn("key:open", memory.blocked_actions)
        self.assertEqual(memory.filter_candidates(("key:open", "click:3")), ("click:3",))

    def test_turn_memory_ring_is_bounded(self):
        memory = TurnMemory(ring_size=6)
        memory.reset(_Obs(_dom("state-0")))
        for index in range(1, 30):
            memory.record(f"key:{index}", _Obs(_dom(f"state-{index}")))
        self.assertEqual(len(memory.recent_states), 6)

    def test_turn_memory_cycle_penalty_expires(self):
        memory = TurnMemory(ring_size=8, cycle_cooldown=3)
        memory.reset(_Obs(_dom("A")))
        memory.record("key:close", _Obs(_dom("B")))
        memory.record("key:open", _Obs(_dom("A")))
        state_b = memory.recent_states[1]
        memory._state = state_b
        self.assertIn("key:open", memory.blocked_actions)
        memory._step = memory._cycle_penalties[(state_b, "key:open")]
        self.assertNotIn("key:open", memory.blocked_actions)

    def test_filter_candidates_clear_does_not_immediately_repenalize(self):
        memory = TurnMemory(ring_size=8, cycle_cooldown=3)
        memory.reset(_Obs(_dom("A")))
        memory.record("key:close", _Obs(_dom("B")))
        memory.record("key:open", _Obs(_dom("A")))
        state_b = memory.recent_states[1]
        memory._state = state_b
        memory.filter_candidates(("key:open",))
        self.assertEqual(memory.blocked_actions, ())
        memory.record("key:next", _Obs(_dom("C")))
        memory._state = state_b
        self.assertNotIn("key:open", memory.blocked_actions)

    def test_adaptive_explorer_penalizes_and_avoids_the_cycle_edge(self):
        agent = AdaptiveExplorerAgent(seed=0, probe_steps=3, probe_seconds=1000.0, stall_steps=1000)
        info_a = agent._obs_info(_Obs(_board_dom("A"), _frame(10)))
        info_b = agent._obs_info(_Obs(_board_dom("B"), _frame(90)))
        agent._turnbased_action(info_a)
        agent._turnbased_action(info_b)
        closing_token = agent._pending["token"]
        agent._turnbased_action(info_a)
        penalties = agent.describe()["state_action_penalties"]
        self.assertIn(f"{info_b['state_key']}|{closing_token}", penalties)
        # Exhaust the untried sweep first: otherwise the novelty filter, not
        # the cycle penalty, is what keeps the closing token away.
        for token in candidate_tokens(info_b["dom_state"]):
            agent._token_counts[token] = 1
        agent._turnbased_action(info_b)
        self.assertNotEqual(agent._pending["token"], closing_token)

    def test_adaptive_explorer_ring_is_bounded(self):
        agent = AdaptiveExplorerAgent(seed=0, probe_steps=3, probe_seconds=1000.0, stall_steps=1000)
        for index in range(20):
            info = agent._obs_info(_Obs(_board_dom(f"state-{index}"), _frame(index + 1)))
            agent._turnbased_action(info)
        self.assertEqual(len(agent.describe()["recent_states"]), 14)


class TestHeuristicSampling(unittest.TestCase):
    def test_order_cache_key_includes_score_inputs(self):
        model = HeuristicMoveModel(rng=random.Random(0))
        base = PlanContext(candidates=("key:a", "key:b"), prompt="", metadata={"dom_state": {}})
        with_history = PlanContext(
            candidates=("key:a", "key:b"),
            prompt="",
            metadata={
                "dom_state": {},
                "history": [{"action": "key:b", "changed": True, "hud_deltas": {"score": 2.0}}],
            },
        )
        model.propose_context(base, 0)
        model.propose_context(with_history, 0)
        self.assertEqual(len(model._orders), 2)


class TestTransientHttpRetry(unittest.TestCase):
    def _model(self):
        return OpenAICompatibleMoveModel("http://localhost:1234/v1", "m", timeout_s=5)

    def test_503_is_retried_then_succeeds(self):
        calls = []
        sleeps = []

        def flaky(request, timeout=None):
            calls.append(timeout)
            if len(calls) < 3:
                raise urllib.error.HTTPError(
                    "http://localhost", 503, "Service Unavailable", {}, None
                )
            return FakeResponse(chat_response("e2e4"))

        with (
            patch("urllib.request.urlopen", flaky),
            patch("agent.chess_planner.time.sleep", sleeps.append),
        ):
            token = self._model().propose("p", ("e2e4", "d2d4"), 0)
        self.assertEqual(token, "e2e4")
        self.assertEqual(calls, [5, 5, 5])
        self.assertEqual(len(sleeps), 2)
        self.assertTrue(all(0.0 <= delay <= 10.0 for delay in sleeps))

    def test_503_exhausted_reports_reason(self):
        calls = []
        sleeps = []

        def always_503(request, timeout=None):
            calls.append(timeout)
            raise urllib.error.HTTPError("http://localhost", 503, "Service Unavailable", {}, None)

        with (
            patch("urllib.request.urlopen", always_503),
            patch("agent.chess_planner.time.sleep", sleeps.append),
        ):
            with self.assertRaises(MoveModelError) as raised:
                self._model().propose("p", ("e2e4",), 0)
        self.assertEqual(raised.exception.reason, "HTTP 503")
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(sleeps), 2)

    def test_500_and_504_are_retried_but_400_is_not(self):
        for code, expected_calls in ((500, 3), (504, 3), (400, 1)):
            calls = []

            def always(request, timeout=None, code=code, calls=calls):
                calls.append(code)
                raise urllib.error.HTTPError("http://localhost", code, "err", {}, None)

            with (
                patch("urllib.request.urlopen", always),
                patch("agent.chess_planner.time.sleep", lambda _delay: None),
            ):
                with self.assertRaises(MoveModelError):
                    self._model().propose("p", ("e2e4",), 0)
            self.assertEqual(len(calls), expected_calls, code)


class TestTemperaturePayloads(unittest.TestCase):
    def _capture(self, model, propose):
        bodies = []

        def fake_urlopen(request, timeout=None):
            bodies.append(json.loads(request.data.decode("utf-8")))
            return FakeResponse(chat_response("e2e4"))

        with patch("urllib.request.urlopen", fake_urlopen):
            propose(model)
        return bodies

    def test_default_temperature_is_point_four(self):
        model = OpenAICompatibleMoveModel("http://localhost:1234/v1", "m")
        bodies = self._capture(model, lambda m: m.propose("p", ("e2e4",), 0))
        self.assertEqual(bodies[0]["temperature"], 0.4)

    def test_explicit_temperature_overrides(self):
        model = OpenAICompatibleMoveModel("http://localhost:1234/v1", "m", temperature=0.0)
        bodies = self._capture(model, lambda m: m.propose("p", ("e2e4",), 0))
        self.assertEqual(bodies[0]["temperature"], 0.0)

    def test_multimodal_payload_carries_temperature(self):
        model = MultimodalMoveModel("http://localhost:1234/v1", "m", temperature=0.9)
        context = PlanContext(candidates=("e2e4",), prompt="p", metadata={})
        bodies = self._capture(model, lambda m: m.propose_context(context, 0))
        self.assertEqual(bodies[0]["temperature"], 0.9)

    def test_build_multimodal_model_forwards_temperature(self):
        model = build_multimodal_model("http://x/v1", "m", temperature=0.7)
        self.assertIsNotNone(model)
        self.assertEqual(model.temperature, 0.7)


@unittest.skipUnless(HAS_BROWSER, "Playwright with a usable browser is not installed")
class TestLive2048UnseededVariation(unittest.TestCase):
    """The real 2048 mirror: unseeded orders vary, a seeded order repeats."""

    def test_unseeded_orders_differ_and_seeded_order_repeats(self):
        with LocalWebServer(MIRROR_2048) as server:
            env = BrowserGameEnv(
                server.url + "/",
                viewport=(800, 600),
                capture_dom=True,
                dom_extractor=DEFAULT_DOM_EXTRACTOR,
            )
            try:
                try:
                    obs = env.reset()
                except BrowserUnavailableError as exc:
                    self.skipTest(str(exc))
                context = web_context(obs)

                def order(seed):
                    model = HeuristicMoveModel(rng=None if seed is None else random.Random(seed))
                    return tuple(model.propose_context(context, attempt) for attempt in range(4))

                sampled = {order(None) for _ in range(6)}
                self.assertGreater(len(sampled), 1)
                self.assertEqual(order(42), order(42))
            finally:
                env.close()


if __name__ == "__main__":
    unittest.main()
