"""Tests for the chess adapter, the Tier 1 planner, and the optional live page."""

try:
    from . import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect
except ImportError:  # run as script or discovered top-level: no package context
    import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect

import json
import random
import unittest
import urllib.error
from unittest.mock import patch

import numpy as np

from agent.chess_planner import (
    OpenAICompatibleMoveModel,
    build_move_model,
    chess_context,
    chess_encoder,
    chess_fallback,
    extract_uci,
)
from agent.slow_planner import (
    MoveModelError,
    PlanContext,
    SlowPlannerAgent,
    TerminalStateError,
)
from environment.browser_chess import (
    DEFAULT_CHESS_HTML,
    ChessBrowserEnv,
    ChessState,
    click_sequence_for_move,
    material,
    material_balance,
)
from environment.browser_env import (
    BrowserUnavailableError,
    ClickSequence,
    Observation,
    browser_available,
)

FILES = "abcdefgh"


def all_squares():
    return [f + str(rank) for rank in range(1, 9) for f in FILES]


def default_squares():
    squares = {}
    for index, name in enumerate(all_squares()):
        squares[name] = ((index % 8 + 0.5) / 8, (index // 8 + 0.5) / 8)
    return squares


def chess_dom(
    *,
    fen="rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
    turn="w",
    legal=("e2e4", "d2d4"),
    status="playing",
    winner=None,
    ply=0,
    board=None,
    squares=None,
):
    return {
        "board": board
        if board is not None
        else {"e1": "wK", "e8": "bK", "d1": "wQ", "d8": "bQ", "e2": "wP"},
        "squares": default_squares() if squares is None else squares,
        "fen": fen,
        "turn": turn,
        "legalMoves": list(legal),
        "status": status,
        "winner": winner,
        "ply": ply,
    }


class ScriptedDriver:
    """Fake browser driver returning queued DOM snapshots per evaluate()."""

    def __init__(self, states, frame_shape=(100, 100, 3)):
        self.states = [dict(state) for state in states]
        self.frame = np.zeros(frame_shape, dtype=np.uint8)
        self.boxes = {"#board": (0, 0, frame_shape[1], frame_shape[0])}
        self.calls = []
        self.closed = False
        self._url = "file:///chess.html"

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

    def close(self):
        self.closed = True


class TestChessState(unittest.TestCase):
    def test_parses_dom_payload(self):
        state = ChessState.from_dom(chess_dom(legal=("e2e4", "e7e8q"), ply=3))
        self.assertEqual(state.turn, "w")
        self.assertEqual(state.legal_moves, ("e2e4", "e7e8q"))
        self.assertEqual(state.ply, 3)
        self.assertIn("e2", state.squares)
        self.assertFalse(state.terminal)

    def test_rejects_malformed_payloads(self):
        with self.assertRaises(ValueError):
            ChessState.from_dom(None)
        with self.assertRaises(ValueError):
            ChessState.from_dom({"board": {"e2": "wP"}})  # missing fen/turn
        with self.assertRaises(ValueError):
            ChessState.from_dom(chess_dom(status="won"))
        with self.assertRaises(ValueError):
            ChessState.from_dom(chess_dom(board={"e2": "wX"}))
        with self.assertRaises(ValueError):
            ChessState.from_dom(chess_dom(legal=("not-a-move",)))
        with self.assertRaises(ValueError):
            ChessState.from_dom(chess_dom(winner="draw"))

    def test_terminal_property(self):
        self.assertTrue(ChessState.from_dom(chess_dom(status="checkmate", winner="w")).terminal)
        self.assertTrue(ChessState.from_dom(chess_dom(status="stalemate")).terminal)
        self.assertTrue(ChessState.from_dom(chess_dom(status="draw")).terminal)

    def test_material(self):
        board = {"e1": "wK", "d1": "wQ", "a1": "wR", "e8": "bK", "d8": "bQ"}
        self.assertEqual(material(board, "w"), 14)
        self.assertEqual(material(board, "b"), 9)
        self.assertEqual(material_balance(board), 5)
        with self.assertRaises(ValueError):
            material(board, "x")

    def test_click_sequence_for_move(self):
        state = ChessState.from_dom(chess_dom())
        seq = click_sequence_for_move(state, "e2e4")
        self.assertIsInstance(seq, ClickSequence)
        self.assertEqual(len(seq.clicks), 2)
        self.assertEqual((seq.clicks[0].x, seq.clicks[0].y), state.squares["e2"])
        self.assertEqual((seq.clicks[1].x, seq.clicks[1].y), state.squares["e4"])
        with self.assertRaises(ValueError):
            click_sequence_for_move(state, "zz")


class TestChessBrowserEnv(unittest.TestCase):
    def _env(self, states, **kwargs):
        driver = ScriptedDriver(states)
        env = ChessBrowserEnv(
            html_path=DEFAULT_CHESS_HTML, driver=driver, viewport=(100, 100), **kwargs
        )
        return env, driver

    def test_reset_reads_initial_state(self):
        env, driver = self._env([chess_dom()])
        try:
            obs, info = env.reset()
            self.assertEqual(info["turn"], "w")
            self.assertEqual(info["legal_moves"], ("e2e4", "d2d4"))
            self.assertTrue(info["accepted"])
            self.assertIsNotNone(obs.dom_state)
            self.assertEqual(driver.calls[0][0], "goto")
        finally:
            env.close()

    def test_capture_reward(self):
        before = chess_dom(
            board={"e1": "wK", "e8": "bK", "d1": "wQ", "d8": "bQ"},
            fen="before w - - 0 1",
            legal=("d1d8",),
        )
        after = chess_dom(
            board={"e1": "wK", "e8": "bK", "d1": "wQ"}, fen="after w - - 0 1", legal=("d1d8",)
        )
        env, _ = self._env([before, after])
        try:
            env.reset()
            _, reward, terminated, truncated, info = env.step(env.click_move("d1d8"))
            self.assertTrue(info["accepted"])
            self.assertAlmostEqual(reward, 0.9)
            self.assertFalse(terminated or truncated)
            self.assertEqual(info["material_balance"], 9)
        finally:
            env.close()

    def test_rejected_move_pays_minus_one(self):
        state = chess_dom(fen="same w - - 0 1")
        env, _ = self._env([state, state])
        try:
            env.reset()
            _, reward, terminated, truncated, info = env.step(env.click_move("e2e4"))
            self.assertFalse(info["accepted"])
            self.assertEqual(reward, -1.0)
            self.assertFalse(terminated or truncated)
        finally:
            env.close()

    def test_checkmate_terminates_and_pays(self):
        before = chess_dom(fen="before w - - 0 1", legal=("d1d8",))
        after = chess_dom(fen="after w - - 0 1", status="checkmate", winner="w", legal=(), ply=2)
        env, _ = self._env([before, after])
        try:
            env.reset()
            _, reward, terminated, truncated, info = env.step(env.click_move("d1d8"))
            self.assertTrue(terminated)
            self.assertFalse(truncated)
            self.assertAlmostEqual(reward, 10.0)
            self.assertEqual(info["status"], "checkmate")
        finally:
            env.close()

    def test_ply_cap_truncates(self):
        before = chess_dom(fen="before w - - 0 1")
        after = chess_dom(fen="after w - - 0 1")
        env, _ = self._env([before, after], max_plies=1)
        try:
            env.reset()
            _, _, terminated, truncated, _ = env.step(env.click_move("e2e4"))
            self.assertFalse(terminated)
            self.assertTrue(truncated)
        finally:
            env.close()

    def test_settle_poll_recovers_late_state(self):
        before = chess_dom(fen="before w - - 0 1")
        after = chess_dom(fen="after w - - 0 1")
        env, _ = self._env([before, before, after], settle_timeout_ms=50, settle_poll_ms=1)
        try:
            env.reset()
            _, _, _, _, info = env.step(env.click_move("e2e4"))
            self.assertTrue(info["accepted"])
        finally:
            env.close()

    def test_click_move_before_reset_raises(self):
        env, _ = self._env([chess_dom()])
        try:
            with self.assertRaises(RuntimeError):
                env.click_move("e2e4")
        finally:
            env.close()


class SequenceModel:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def propose(self, prompt, candidates, attempt):
        self.calls.append((prompt, candidates, attempt))
        return self.outputs.pop(0) if self.outputs else None


class TestSlowPlannerAgent(unittest.TestCase):
    def _agent(
        self,
        model=None,
        fallback=None,
        max_retries=2,
        validator=None,
        seed=0,
        candidates=("a", "b"),
    ):
        return SlowPlannerAgent(
            planner=lambda obs: PlanContext(candidates=candidates, prompt="pick one"),
            encoder=lambda obs, token: f"do:{token}",
            model=model,
            fallback=fallback,
            validator=validator,
            max_retries=max_retries,
            seed=seed,
        )

    def test_model_move_accepted(self):
        model = SequenceModel(["b"])
        agent = self._agent(model=model)
        self.assertEqual(agent.act("obs"), "do:b")
        self.assertEqual(len(model.calls), 1)
        self.assertEqual(agent.last_trace.source, "model")
        self.assertEqual(agent.last_trace.token, "b")

    def test_retries_then_accepts(self):
        model = SequenceModel(["x", "y", "b"])
        agent = self._agent(model=model, max_retries=2)
        self.assertEqual(agent.act("obs"), "do:b")
        self.assertEqual(len(model.calls), 3)
        self.assertEqual(agent.last_trace.rejected, ("x", "y"))

    def test_retry_cap_then_fallback(self):
        model = SequenceModel(["x", "y", "z"])
        agent = self._agent(model=model, fallback=lambda ctx, rng: "a", max_retries=2)
        self.assertEqual(agent.act("obs"), "do:a")
        self.assertEqual(len(model.calls), 3)
        self.assertEqual(agent.last_trace.source, "fallback")
        self.assertEqual(agent.last_trace.model_calls, 3)

    def test_no_model_uses_fallback(self):
        agent = self._agent(fallback=lambda ctx, rng: "b")
        self.assertEqual(agent.act("obs"), "do:b")
        self.assertEqual(agent.last_trace.source, "fallback")
        self.assertEqual(agent.last_trace.model_calls, 0)

    def test_no_candidates_is_terminal(self):
        agent = self._agent(candidates=())
        with self.assertRaises(TerminalStateError):
            agent.act("obs")

    def test_no_move_and_no_fallback_is_terminal(self):
        agent = self._agent(model=SequenceModel(["x"]), max_retries=0)
        with self.assertRaises(TerminalStateError):
            agent.act("obs")

    def test_model_error_falls_back(self):
        class Broken:
            def propose(self, prompt, candidates, attempt):
                raise MoveModelError("offline")

        agent = self._agent(model=Broken(), fallback=lambda ctx, rng: "a")
        self.assertEqual(agent.act("obs"), "do:a")

    def test_validator_can_reject_model_move(self):
        agent = self._agent(
            model=SequenceModel(["b"]),
            fallback=lambda ctx, rng: "a",
            validator=lambda ctx, token: token != "b",
        )
        self.assertEqual(agent.act("obs"), "do:a")

    def test_fallback_must_be_a_candidate(self):
        agent = self._agent(fallback=lambda ctx, rng: "zzz")
        with self.assertRaises(ValueError):
            agent.act("obs")

    def test_reset_restores_seeded_fallback(self):
        agent = self._agent(fallback=lambda ctx, rng: rng.choice(ctx.candidates), seed=3)
        first = [agent.act("obs") for _ in range(5)]
        agent.reset()
        second = [agent.act("obs") for _ in range(5)]
        self.assertEqual(first, second)

    def test_invalid_construction(self):
        with self.assertRaises(ValueError):
            SlowPlannerAgent(
                planner=lambda obs: PlanContext(("a",)), encoder=lambda o, t: t, max_retries=-1
            )
        with self.assertRaises(ValueError):
            SlowPlannerAgent(
                planner=lambda obs: PlanContext(("a",)), encoder=lambda o, t: t, model=object()
            )


class TestChessPlanner(unittest.TestCase):
    def test_context_and_encoder(self):
        obs = Observation(dom_state=chess_dom())
        context = chess_context(obs)
        self.assertEqual(context.candidates, ("e2e4", "d2d4"))
        self.assertIn("FEN:", context.prompt)
        action = chess_encoder(obs, "e2e4")
        self.assertIsInstance(action, ClickSequence)
        self.assertEqual(len(action.clicks), 2)

    def test_fallback_prefers_capture(self):
        context = PlanContext(
            candidates=("e2e4", "d1d5"),
            metadata={"board": {"d1": "wQ", "d5": "bQ", "e2": "wP"}},
        )
        self.assertEqual(chess_fallback(context, random.Random(0)), "d1d5")

    def test_fallback_prefers_promotion(self):
        context = PlanContext(candidates=("a2a3", "a7a8q"), metadata={"board": {"a7": "wP"}})
        self.assertEqual(chess_fallback(context, random.Random(0)), "a7a8q")

    def test_extract_uci(self):
        self.assertEqual(extract_uci("I play e2e4.", ("e2e4", "d2d4")), "e2e4")
        self.assertEqual(extract_uci("best: e2-e4", ("e2e4", "d2d4")), "e2e4")
        self.assertEqual(extract_uci("promote e7e8", ("e7e8q", "e7e8n")), "e7e8q")
        self.assertIsNone(extract_uci("no move here", ("e2e4",)))
        self.assertIsNone(extract_uci(None, ("e2e4",)))

    def test_build_move_model(self):
        self.assertIsNone(build_move_model(None, None))
        with self.assertRaises(ValueError):
            build_move_model("http://localhost/v1", None)
        with self.assertRaises(ValueError):
            build_move_model(None, "model")
        model = build_move_model("http://localhost/v1", "model")
        self.assertIsInstance(model, OpenAICompatibleMoveModel)


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class TestOpenAICompatibleMoveModel(unittest.TestCase):
    def test_request_shape_and_move_extraction(self):
        captured = {}

        def fake_urlopen(request, timeout=None):
            captured["request"] = request
            captured["timeout"] = timeout
            return FakeResponse({"choices": [{"message": {"content": "Play e2e4."}}]})

        model = OpenAICompatibleMoveModel(
            "http://localhost:1234/v1", "test-model", api_key="secret-key", timeout_s=5
        )
        with patch("urllib.request.urlopen", fake_urlopen):
            token = model.propose("prompt", ("e2e4", "d2d4"), 0)
        self.assertEqual(token, "e2e4")
        request = captured["request"]
        self.assertEqual(request.full_url, "http://localhost:1234/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer secret-key")
        self.assertEqual(captured["timeout"], 5)
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(body["model"], "test-model")
        self.assertEqual(body["messages"][-1]["content"], "prompt")

    def test_no_key_sends_no_authorization(self):
        captured = {}

        def fake_urlopen(request, timeout=None):
            captured["request"] = request
            return FakeResponse({"choices": [{"message": {"content": "d2d4"}}]})

        model = OpenAICompatibleMoveModel("http://localhost:1234/v1", "m")
        with patch("urllib.request.urlopen", fake_urlopen):
            self.assertEqual(model.propose("p", ("e2e4", "d2d4"), 1), "d2d4")
        self.assertIsNone(captured["request"].get_header("Authorization"))

    def test_transport_error_becomes_model_error(self):
        model = OpenAICompatibleMoveModel("http://localhost:1234/v1", "m")
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            with self.assertRaises(MoveModelError) as raised:
                model.propose("p", ("e2e4",), 0)
        self.assertIn("offline", str(raised.exception))

    def test_malformed_response_becomes_model_error(self):
        model = OpenAICompatibleMoveModel("http://localhost:1234/v1", "m")
        with patch(
            "urllib.request.urlopen", lambda request, timeout=None: FakeResponse({"nope": 1})
        ):
            with self.assertRaises(MoveModelError):
                model.propose("p", ("e2e4",), 0)


HAS_BROWSER = browser_available()


@unittest.skipUnless(HAS_BROWSER, "Playwright with a usable browser is not installed")
class TestLiveChessPage(unittest.TestCase):
    def _env(self):
        return ChessBrowserEnv(
            html_path=DEFAULT_CHESS_HTML,
            opponent="greedy",
            seed=0,
            viewport=(320, 360),
            headless=True,
            settle_timeout_ms=0,
        )

    def test_live_page_reaches_black_reply(self):
        env = self._env()
        try:
            try:
                obs, info = env.reset()
            except BrowserUnavailableError as exc:
                self.skipTest(str(exc))
            self.assertEqual(len(info["legal_moves"]), 20)
            fen_before = info["fen"]
            obs, _, terminated, truncated, info = env.step(env.click_move(info["legal_moves"][0]))
            self.assertTrue(info["accepted"])
            self.assertNotEqual(info["fen"], fen_before)
            self.assertGreaterEqual(info["ply"], 2)
            self.assertTrue(info["turn"] == "w" or terminated or truncated)
        finally:
            env.close()

    def test_live_tier1_plays_multiple_turns(self):
        env = self._env()
        agent = SlowPlannerAgent(
            planner=chess_context,
            encoder=chess_encoder,
            fallback=chess_fallback,
            max_retries=2,
            seed=0,
        )
        try:
            try:
                obs, info = env.reset()
            except BrowserUnavailableError as exc:
                self.skipTest(str(exc))
            for _ in range(3):
                if not info["legal_moves"]:
                    break
                action = agent.act(obs)
                self.assertIn(agent.last_trace.token, info["legal_moves"])
                obs, _, terminated, truncated, info = env.step(action)
                self.assertTrue(info["accepted"])
                if terminated or truncated:
                    break
            self.assertGreaterEqual(info["ply"], 2)
        finally:
            env.close()


if __name__ == "__main__":
    unittest.main()
