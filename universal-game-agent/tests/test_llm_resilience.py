"""Unit tests for LLM timeout/429/reason handling and API-key resolution."""

try:
    from . import _bootstrap  # noqa: F401 - sys.path bootstrap side effect
except ImportError:
    import _bootstrap  # noqa: F401

import json
import os
import unittest
import urllib.error
from unittest.mock import patch

from agent.chess_planner import (
    OpenAICompatibleMoveModel,
    resolve_api_base,
    resolve_api_key,
    resolve_model_name,
)
from agent.slow_planner import MoveModelError, PlanContext, SlowPlannerAgent
from agent.web_game_agent import MultimodalMoveModel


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


class TestHttpRetryAndReasons(unittest.TestCase):
    def _model(self):
        return OpenAICompatibleMoveModel("http://localhost:1234/v1", "m", timeout_s=5)

    def test_429_is_retried_then_succeeds(self):
        calls = []
        sleeps = []

        def fake_urlopen(request, timeout=None):
            calls.append(timeout)
            if len(calls) < 3:
                raise urllib.error.HTTPError(
                    "http://localhost", 429, "Too Many Requests", {"Retry-After": "0.25"}, None
                )
            return FakeResponse(chat_response("e2e4"))

        with (
            patch("urllib.request.urlopen", fake_urlopen),
            patch("agent.chess_planner.time.sleep", sleeps.append),
        ):
            token = self._model().propose("p", ("e2e4", "d2d4"), 0)
        self.assertEqual(token, "e2e4")
        self.assertEqual(calls, [5, 5, 5])
        self.assertEqual(sleeps, [0.25, 0.25])

    def test_429_exhausted_reports_reason(self):
        sleeps = []

        def always_429(request, timeout=None):
            raise urllib.error.HTTPError("http://localhost", 429, "Too Many Requests", {}, None)

        with (
            patch("urllib.request.urlopen", always_429),
            patch("agent.chess_planner.time.sleep", sleeps.append),
        ):
            with self.assertRaises(MoveModelError) as raised:
                self._model().propose("p", ("e2e4",), 0)
        self.assertEqual(raised.exception.reason, "HTTP 429")
        self.assertEqual(sleeps, [1.0, 2.0])

    def test_429_retry_after_is_capped(self):
        sleeps = []

        def always_429(request, timeout=None):
            raise urllib.error.HTTPError(
                "http://localhost", 429, "Too Many Requests", {"Retry-After": "999"}, None
            )

        with (
            patch("urllib.request.urlopen", always_429),
            patch("agent.chess_planner.time.sleep", sleeps.append),
        ):
            with self.assertRaises(MoveModelError):
                self._model().propose("p", ("e2e4",), 0)
        self.assertEqual(sleeps, [10.0, 10.0])

    def test_http_error_is_not_swallowed_by_url_error(self):
        def server_error(request, timeout=None):
            raise urllib.error.HTTPError("http://localhost", 500, "Server Error", {}, None)

        with (
            patch("urllib.request.urlopen", server_error),
            patch("agent.chess_planner.time.sleep", lambda _delay: None),
        ):
            with self.assertRaises(MoveModelError) as raised:
                self._model().propose("p", ("e2e4",), 0)
        self.assertEqual(raised.exception.reason, "HTTP 500")

    def test_timeout_reason(self):
        with patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")):
            with self.assertRaises(MoveModelError) as raised:
                self._model().propose("p", ("e2e4",), 0)
        self.assertEqual(raised.exception.reason, "timeout")

    def test_url_error_reason(self):
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            with self.assertRaises(MoveModelError) as raised:
                self._model().propose("p", ("e2e4",), 0)
        self.assertEqual(raised.exception.reason, "transport-error")

    def test_default_timeout_is_sixty_seconds(self):
        self.assertEqual(OpenAICompatibleMoveModel("http://x/v1", "m").timeout_s, 60.0)
        self.assertEqual(MultimodalMoveModel("http://x/v1", "m").timeout_s, 60.0)


class TestReplyReasons(unittest.TestCase):
    def _context(self):
        return PlanContext(candidates=("key:ArrowLeft",), prompt="p", metadata={})

    def _propose(self, content):
        model = MultimodalMoveModel("http://localhost:1234/v1", "m")
        with patch(
            "urllib.request.urlopen",
            lambda request, timeout=None: FakeResponse(chat_response(content)),
        ):
            return model.propose_context(self._context(), 0)

    def test_empty_content_reason(self):
        with self.assertRaises(MoveModelError) as raised:
            self._propose("")
        self.assertEqual(raised.exception.reason, "empty-length")

    def test_unparseable_content_reason(self):
        with self.assertRaises(MoveModelError) as raised:
            self._propose("no action here")
        self.assertEqual(raised.exception.reason, "parse-fail")

    def test_valid_content_still_returns_token(self):
        self.assertEqual(self._propose("key:ArrowLeft"), "key:ArrowLeft")


class TestApiKeyResolution(unittest.TestCase):
    def test_cli_value_wins(self):
        with patch.dict(os.environ, {"UGA_LLM_API_KEY": "env"}, clear=True):
            self.assertEqual(resolve_api_key("cli", "https://example.test"), "cli")

    def test_generic_order(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "openai"}, clear=True):
            self.assertEqual(resolve_api_key(None, "https://example.test"), "openai")
        with patch.dict(
            os.environ, {"UGA_API_KEY": "legacy", "OPENAI_API_KEY": "openai"}, clear=True
        ):
            self.assertEqual(resolve_api_key(None, "https://example.test"), "legacy")
        with patch.dict(
            os.environ,
            {"UGA_LLM_API_KEY": "preferred", "UGA_API_KEY": "legacy", "OPENAI_API_KEY": "openai"},
            clear=True,
        ):
            self.assertEqual(resolve_api_key(None, "https://example.test"), "preferred")

    def test_gemini_keys_only_for_google_host(self):
        with patch.dict(
            os.environ, {"GEMINI_API_KEY": "gemini", "GOOGLE_API_KEY": "google"}, clear=True
        ):
            self.assertIsNone(resolve_api_key(None, "https://api.openai.com/v1"))
            self.assertEqual(
                resolve_api_key(None, "https://generativelanguage.googleapis.com/v1beta/openai"),
                "gemini",
            )
        with patch.dict(os.environ, {"GOOGLE_API_KEY": "google"}, clear=True):
            self.assertEqual(
                resolve_api_key(None, "https://generativelanguage.googleapis.com/v1beta/openai"),
                "google",
            )

    def test_base_and_model_precedence(self):
        with patch.dict(
            os.environ,
            {"UGA_API_BASE": "uga-base", "OPENAI_BASE_URL": "openai-base"},
            clear=True,
        ):
            self.assertEqual(resolve_api_base(), "uga-base")
            self.assertEqual(resolve_api_base("cli"), "cli")
        with patch.dict(
            os.environ, {"UGA_MODEL": "uga-model", "OPENAI_MODEL": "openai-model"}, clear=True
        ):
            self.assertEqual(resolve_model_name(), "uga-model")


class TestPlannerFallbackReason(unittest.TestCase):
    def _agent(self, model, **kwargs):
        options = dict(
            planner=lambda obs: PlanContext(candidates=("a", "b")),
            encoder=lambda obs, token: token,
            model=model,
            fallback=lambda context, rng: "a",
            max_retries=1,
            seed=0,
        )
        options.update(kwargs)
        return SlowPlannerAgent(**options)

    def test_model_error_reason_is_recorded(self):
        class RaisingModel:
            def propose(self, prompt, candidates, attempt):
                raise MoveModelError("boom", reason="HTTP 429")

        agent = self._agent(RaisingModel())
        self.assertEqual(agent.act(None), "a")
        self.assertEqual(agent.last_trace.source, "fallback")
        self.assertEqual(agent.last_trace.fallback_reason, "HTTP 429")
        self.assertEqual(agent.last_model_reason, "HTTP 429")

    def test_none_proposal_reason(self):
        class NoneModel:
            def propose(self, prompt, candidates, attempt):
                return None

        agent = self._agent(NoneModel())
        self.assertEqual(agent.act(None), "a")
        self.assertEqual(agent.last_trace.fallback_reason, "no-proposal")

    def test_no_model_reason(self):
        agent = self._agent(None)
        self.assertEqual(agent.act(None), "a")
        self.assertEqual(agent.last_trace.fallback_reason, "no-model")

    def test_success_has_no_fallback_reason(self):
        class GoodModel:
            def propose(self, prompt, candidates, attempt):
                return "b"

        agent = self._agent(GoodModel())
        self.assertEqual(agent.act(None), "b")
        self.assertEqual(agent.last_trace.source, "model")
        self.assertIsNone(agent.last_trace.fallback_reason)


if __name__ == "__main__":
    unittest.main()
