# Copyright (c) 2026 Robert Backhaus

"""The provider-neutral model call keeps the Ollama wire protocol, token usage, and error handling."""

import isolated_data  # noqa: F401  -- before reaper_ai: isolated REAPER_DATA_DIR
import json
import time
import unittest
from unittest.mock import patch

import httpx

from reaper_ai import engine, providers


def ollama_client(handler, seen_timeouts):
    """Route the provider's httpx.Client to an in-process Ollama stand-in."""
    real_client = httpx.Client

    def factory(*, timeout):
        seen_timeouts.append(timeout)
        return real_client(transport=httpx.MockTransport(handler), timeout=timeout)
    return patch.object(providers.httpx, "Client", side_effect=factory)


class OllamaProviderTests(unittest.TestCase):
    def test_decision_request_tokens_and_budget_timeout(self):
        requests, timeouts, events = [], [], []

        def handler(request):
            requests.append((str(request.url), json.loads(request.content)))
            return httpx.Response(200, json={
                "model": "qwen-test", "done_reason": "stop", "prompt_eval_count": 120, "eval_count": 7,
                "message": {"role": "assistant", "content": '{"kind":"final","summary":"ok"}'}})

        metrics = {"deadline": time.monotonic() + 30, "model_calls": 0, "input_tokens": 0, "output_tokens": 0}
        token = engine._RUN.set(metrics)
        try:
            with ollama_client(handler, timeouts), \
                    patch.dict("os.environ", {"REAPER_MODEL_OPTIONS": '{"temperature":0.2,"num_ctx":8192,"seed":1}'}), \
                    patch.object(engine, "MODEL", "qwen-test"), \
                    patch.object(engine, "_emit_event", side_effect=lambda kind, **data: events.append((kind, data))):
                decision = engine.ask_json("system text", "user text")
        finally:
            engine._RUN.reset(token)
        self.assertEqual(decision, {"kind": "final", "summary": "ok"})
        url, body = requests[0]
        self.assertEqual(url, providers.get_provider().chat_url)
        self.assertEqual(body["model"], "qwen-test")
        self.assertEqual(body["messages"], [{"role": "system", "content": "system text"},
                                            {"role": "user", "content": "user text"}])
        self.assertEqual((body["format"], body["stream"], body["think"]), ("json", False, False))
        # Known Ollama parameters are taken from the run snapshot; unknown keys are not forwarded.
        self.assertEqual(body["options"], {"temperature": 0.2, "top_p": 0.9, "top_k": 40, "num_ctx": 8192})
        self.assertLessEqual(timeouts[0], 30)
        self.assertEqual((metrics["model_calls"], metrics["input_tokens"], metrics["output_tokens"]), (1, 120, 7))
        completed = [data for kind, data in events if kind == "model_activity" and data["status"] == "completed"]
        self.assertEqual(completed[0]["provider"], "ollama")
        self.assertEqual((completed[0]["input_tokens"], completed[0]["output_tokens"]), (120, 7))
        # v1.2.5 request evidence: the parameters actually sent, without messages.
        self.assertEqual(completed[0]["response_info"]["request"],
                         {"format": "json", "stream": False, "think": False, "options": body["options"]})
        self.assertEqual(completed[0]["response_info"]["done_reason"], "stop")
        self.assertNotIn("system text", json.dumps(completed[0]["response_info"]))

    def test_failures_become_provider_errors(self):
        provider = providers.get_provider()
        request = providers.ModelRequest(provider="ollama", model="m", system="s", user="u")
        cases = [
            (lambda _: (_ for _ in ()).throw(httpx.ReadTimeout("timed out")), providers.ProviderTimeout, "timeout"),
            (lambda _: httpx.Response(404, json={"error": "model 'm' not found"}), providers.ProviderError,
             "model_unavailable"),
            (lambda _: httpx.Response(200, json={"message": {"content": "not json"}}),
             providers.ProviderError, "invalid_json"),
            (lambda _: httpx.Response(200, json={"message": {"content": "[1]"}}),
             providers.ProviderError, "invalid_json"),
            (lambda _: httpx.Response(200, json={"done": True}), providers.ProviderError, "invalid_response"),
        ]
        for handler, error_type, kind in cases:
            with self.subTest(kind=kind), ollama_client(handler, []), self.assertRaises(error_type) as caught:
                provider.decide(request)
            self.assertEqual(caught.exception.kind, kind)
            if kind == "model_unavailable":
                self.assertEqual(caught.exception.disposition, "fail")
                self.assertIn("HTTP 404: model 'm' not found", str(caught.exception))
        with self.assertRaises(providers.ProviderError):
            providers.get_provider("unknown")

if __name__ == "__main__":
    unittest.main()
