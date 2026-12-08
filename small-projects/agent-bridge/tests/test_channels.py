import json
import os
import unittest
from unittest import mock

from agent_bridge.channels import (
    ChannelError,
    ChannelNotConfigured,
    send_via_provider,
)


class FakeTransport:
    def __init__(self, status=200, body=None):
        self.status = status
        self.body = body or {}
        self.calls = []

    def __call__(self, method, url, headers, body_bytes, timeout):
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers),
                "body": json.loads(body_bytes.decode("utf-8")),
                "timeout": timeout,
            }
        )
        return self.status, json.dumps(self.body).encode("utf-8")


class ChannelEnvMixin:
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)


class OpenAITests(ChannelEnvMixin, unittest.TestCase):
    def test_send_shape_and_text(self):
        os.environ["OPENAI_API_KEY"] = "sk-test"
        transport = FakeTransport(body={"output_text": "hello from openai"})
        result = send_via_provider("openai", "Say hi", model="gpt-x", transport=transport)
        self.assertEqual(result.text, "hello from openai")
        self.assertEqual(result.provider, "openai")
        self.assertEqual(result.model, "gpt-x")
        self.assertEqual(result.raw_status, 200)
        call = transport.calls[0]
        self.assertEqual(call["method"], "POST")
        self.assertEqual(call["url"], "https://api.openai.com/v1/responses")
        self.assertEqual(call["headers"]["Authorization"], "Bearer sk-test")
        self.assertEqual(call["body"], {"model": "gpt-x", "input": "Say hi"})

    def test_output_list_shape(self):
        os.environ["OPENAI_API_KEY"] = "sk-test"
        body = {"output": [{"content": [{"type": "output_text", "text": "nested"}]}]}
        transport = FakeTransport(body=body)
        result = send_via_provider("openai", "hi", model="m", transport=transport)
        self.assertEqual(result.text, "nested")

    def test_env_model_used(self):
        os.environ["OPENAI_API_KEY"] = "sk-test"
        os.environ["AGENT_BRIDGE_OPENAI_MODEL"] = "env-model"
        transport = FakeTransport(body={"output_text": "x"})
        result = send_via_provider("openai", "hi", transport=transport)
        self.assertEqual(result.model, "env-model")
        self.assertEqual(transport.calls[0]["body"]["model"], "env-model")


class OpenAILocalTests(ChannelEnvMixin, unittest.TestCase):
    def _clear_openai_env(self):
        for name in (
            "OPENAI_API_KEY",
            "AGENT_BRIDGE_OPENAI_MODEL",
            "AGENT_BRIDGE_OPENAI_BASE_URL",
            "AGENT_BRIDGE_OPENAI_WIRE_API",
        ):
            os.environ.pop(name, None)

    def test_loopback_no_key_default_wire_responses(self):
        self._clear_openai_env()
        os.environ["AGENT_BRIDGE_OPENAI_BASE_URL"] = "http://127.0.0.1:8080/v1/"
        transport = FakeTransport(body={"output_text": "local answer"})
        result = send_via_provider(
            "openai", "Say hi", model="local-model", transport=transport
        )
        self.assertEqual(result.text, "local answer")
        call = transport.calls[0]
        self.assertEqual(call["url"], "http://127.0.0.1:8080/v1/responses")
        self.assertNotIn("Authorization", call["headers"])
        self.assertEqual(call["body"], {"model": "local-model", "input": "Say hi"})
        self.assertNotIn("messages", call["body"])

    def test_loopback_no_key_chat_completions_wire(self):
        self._clear_openai_env()
        os.environ["AGENT_BRIDGE_OPENAI_BASE_URL"] = "http://127.0.0.1:8080/v1"
        os.environ["AGENT_BRIDGE_OPENAI_WIRE_API"] = "chat_completions"
        body = {"choices": [{"message": {"role": "assistant", "content": "chat answer"}}]}
        transport = FakeTransport(body=body)
        result = send_via_provider(
            "openai", "Say hi", model="local-model", transport=transport
        )
        self.assertEqual(result.text, "chat answer")
        call = transport.calls[0]
        self.assertTrue(call["url"].endswith("/v1/chat/completions"))
        self.assertNotIn("Authorization", call["headers"])
        self.assertEqual(
            call["body"],
            {
                "model": "local-model",
                "messages": [{"role": "user", "content": "Say hi"}],
            },
        )
        self.assertNotIn("input", call["body"])

    def test_chat_completions_list_content_parts_parse(self):
        os.environ["AGENT_BRIDGE_OPENAI_WIRE_API"] = "chat_completions"
        body = {
            "choices": [
                {
                    "message": {
                        "content": [
                            {"type": "text", "text": "part one "},
                            {"type": "text", "text": "part two"},
                        ]
                    }
                }
            ]
        }
        transport = FakeTransport(body=body)
        result = send_via_provider(
            "openai",
            "hi",
            model="m",
            transport=transport,
            base_url="http://127.0.0.1:8080/v1",
        )
        self.assertEqual(result.text, "part one part two")

    def test_ollama_shape_chat_completions(self):
        self._clear_openai_env()
        os.environ["AGENT_BRIDGE_OPENAI_BASE_URL"] = "http://127.0.0.1:11434/v1"
        os.environ["AGENT_BRIDGE_OPENAI_WIRE_API"] = "chat_completions"
        body = {"choices": [{"message": {"content": "ollama answer"}}]}
        transport = FakeTransport(body=body)
        result = send_via_provider(
            "openai", "hi", model="llama3.1", transport=transport
        )
        self.assertEqual(result.text, "ollama answer")
        self.assertEqual(
            transport.calls[0]["url"], "http://127.0.0.1:11434/v1/chat/completions"
        )

    def test_loopback_with_key_sends_bearer(self):
        os.environ["OPENAI_API_KEY"] = "local-key"
        os.environ["AGENT_BRIDGE_OPENAI_BASE_URL"] = "http://127.0.0.1:8080/v1"
        transport = FakeTransport(body={"output_text": "x"})
        send_via_provider("openai", "hi", model="m", transport=transport)
        self.assertEqual(
            transport.calls[0]["headers"]["Authorization"], "Bearer local-key"
        )

    def test_non_loopback_without_key_not_configured(self):
        self._clear_openai_env()
        os.environ["AGENT_BRIDGE_OPENAI_BASE_URL"] = "https://example.com/v1"
        transport = FakeTransport()
        with self.assertRaises(ChannelNotConfigured):
            send_via_provider("openai", "hi", model="m", transport=transport)
        self.assertEqual(transport.calls, [])

    def test_invalid_wire_api_raises_channel_error(self):
        os.environ["OPENAI_API_KEY"] = "sk-test"
        transport = FakeTransport()
        with self.assertRaises(ChannelError) as ctx:
            send_via_provider(
                "openai",
                "hi",
                model="m",
                transport=transport,
                base_url="http://127.0.0.1:8080/v1",
                wire_api="bogus",
            )
        self.assertNotIsInstance(ctx.exception, ChannelNotConfigured)
        self.assertIn("wire_api", str(ctx.exception))
        self.assertEqual(transport.calls, [])

    def test_model_arg_overrides_env_model(self):
        os.environ["OPENAI_API_KEY"] = "sk-test"
        os.environ["AGENT_BRIDGE_OPENAI_MODEL"] = "env-model"
        transport = FakeTransport(body={"output_text": "x"})
        result = send_via_provider(
            "openai", "hi", model="arg-model", transport=transport
        )
        self.assertEqual(result.model, "arg-model")
        self.assertEqual(transport.calls[0]["body"]["model"], "arg-model")


class AnthropicTests(ChannelEnvMixin, unittest.TestCase):
    def test_send_shape_and_text(self):
        os.environ["ANTHROPIC_API_KEY"] = "ant-test"
        transport = FakeTransport(body={"content": [{"type": "text", "text": "anth answer"}]})
        result = send_via_provider("anthropic", "prompt here", model="claude-x", transport=transport)
        self.assertEqual(result.text, "anth answer")
        call = transport.calls[0]
        self.assertEqual(call["url"], "https://api.anthropic.com/v1/messages")
        self.assertEqual(call["headers"]["x-api-key"], "ant-test")
        self.assertEqual(call["headers"]["anthropic-version"], "2023-06-01")
        self.assertEqual(call["body"]["model"], "claude-x")
        self.assertEqual(call["body"]["max_tokens"], 1024)
        self.assertEqual(
            call["body"]["messages"], [{"role": "user", "content": "prompt here"}]
        )


class GeminiTests(ChannelEnvMixin, unittest.TestCase):
    def test_send_shape_and_text(self):
        os.environ["GEMINI_API_KEY"] = "gem-test"
        transport = FakeTransport(body={"output_text": "gem answer"})
        result = send_via_provider("gemini", "hello", model="gem-x", transport=transport)
        self.assertEqual(result.text, "gem answer")
        call = transport.calls[0]
        self.assertEqual(
            call["url"], "https://generativelanguage.googleapis.com/v1beta/interactions"
        )
        self.assertEqual(call["headers"]["x-goog-api-key"], "gem-test")
        self.assertEqual(call["body"], {"model": "gem-x", "input": "hello"})


class NotConfiguredTests(ChannelEnvMixin, unittest.TestCase):
    def test_missing_key_makes_no_call(self):
        transport = FakeTransport()
        with self.assertRaises(ChannelNotConfigured):
            send_via_provider("openai", "hi", model="m", transport=transport)
        self.assertEqual(transport.calls, [])

    def test_missing_model_makes_no_call(self):
        os.environ["OPENAI_API_KEY"] = "sk-test"
        transport = FakeTransport()
        with self.assertRaises(ChannelNotConfigured):
            send_via_provider("openai", "hi", transport=transport)
        self.assertEqual(transport.calls, [])

    def test_missing_anthropic_model_makes_no_call(self):
        os.environ["ANTHROPIC_API_KEY"] = "ant-test"
        transport = FakeTransport()
        with self.assertRaises(ChannelNotConfigured):
            send_via_provider("anthropic", "hi", transport=transport)
        self.assertEqual(transport.calls, [])

    def test_unknown_provider(self):
        transport = FakeTransport()
        with self.assertRaises(ChannelError):
            send_via_provider("carrier-pigeon", "hi", model="m", transport=transport)
        self.assertEqual(transport.calls, [])


class ErrorTests(ChannelEnvMixin, unittest.TestCase):
    def test_non_2xx_raises_without_key(self):
        os.environ["OPENAI_API_KEY"] = "sk-super-secret"
        transport = FakeTransport(status=401, body={"error": "bad key"})
        with self.assertRaises(ChannelError) as ctx:
            send_via_provider("openai", "hi", model="m", transport=transport)
        message = str(ctx.exception)
        self.assertIn("401", message)
        self.assertNotIn("sk-super-secret", message)
        self.assertNotIn("Bearer", message)

    def test_transport_failure_becomes_channel_error(self):
        os.environ["OPENAI_API_KEY"] = "sk-test"

        def boom(method, url, headers, body, timeout):
            raise OSError("network down")

        with self.assertRaises(ChannelError):
            send_via_provider("openai", "hi", model="m", transport=boom)


if __name__ == "__main__":
    unittest.main()
