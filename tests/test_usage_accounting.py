# Copyright (c) 2026 Robert Backhaus

"""L08/L11: per-call usage records, run-wide aggregation across recovery, and error classification.

Cloud providers are simulated; nothing here reaches a paid API.
"""

import isolated_data  # noqa: F401  -- before reaper_ai: isolated REAPER_DATA_DIR
import json
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import httpx

from reaper_ai import api, engine, providers

KEY = "sk-dummy-openai-usage-0123456789"
DECISION = '{"kind":"final","reason":"done","summary":"ok"}'


def mock_client(handler):
    real_client = httpx.Client

    def factory(*, timeout, follow_redirects=None):
        kwargs = {} if follow_redirects is None else {"follow_redirects": follow_redirects}
        return real_client(transport=httpx.MockTransport(handler), timeout=timeout, **kwargs)
    return patch.object(providers.httpx, "Client", side_effect=factory)


class UsageAccountingTests(unittest.TestCase):
    def setUp(self):
        self.run_id = uuid.uuid4().hex[:12]
        self.project = api._store.create_project(name="Usage", workspace=isolated_data.DATA_DIR)
        api._store.create_run({"run_id": self.run_id, "project_id": self.project["project_id"],
                               "workspace": isolated_data.DATA_DIR, "model": "m", "task": "t", "status": "running",
                               "started_at": api._utc()})
        self.events = []
        for patcher in (patch.dict("os.environ", {"REAPER_API_RUN_ID": self.run_id}),
                        patch.object(engine, "_emit_event", side_effect=lambda kind, **d: self.events.append((kind, d))),
                        patch.object(engine.time, "sleep")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def ask(self, handler, provider="ollama", model="m", auth=None):
        metrics = {"deadline": time.monotonic() + 60, "model_calls": 0}
        token = engine._RUN.set(metrics)
        try:
            with mock_client(handler), patch.object(engine, "PROVIDER", provider), \
                    patch.object(engine, "PROVIDER_ENDPOINT", None), patch.object(engine, "PROVIDER_AUTH", auth), \
                    patch.object(engine, "MODEL", model):
                return engine.ask_json("JSON", "u")
        finally:
            engine._RUN.reset(token)

    def test_usage_semantics_unknown_values_and_recovery_without_double_counting(self):
        # Provider semantics: reported totals are kept, parts are never added, only exact sums are derived.
        self.assertEqual(providers.normalize_usage({"input_tokens": 1000, "output_tokens": 300, "total_tokens": 1300,
                                                    "cached_input_tokens": 600, "reasoning_tokens": 200})["total_tokens"],
                         1300)
        anthropic = providers.AnthropicProvider._usage({"usage": {
            "input_tokens": 400, "cache_creation_input_tokens": 500, "cache_read_input_tokens": 100,
            "output_tokens": 300, "output_tokens_details": {"thinking_tokens": 200}}})
        self.assertEqual(providers.normalize_usage(anthropic)["total_tokens"], 1300)
        self.assertIsNone(providers.normalize_usage({"output_tokens": 5})["total_tokens"])

        # Process 1: a reported call, a failed call without usage, and a call cut off by the process end.
        reported = {"message": {"content": DECISION}, "prompt_eval_count": 120, "eval_count": 7}
        self.ask(lambda _: httpx.Response(200, json=reported))
        with self.assertRaises(providers.ProviderError):
            self.ask(lambda _: httpx.Response(503, json={"error": "loading"}))
        api._store.start_provider_call({"call_id": "cut-off", "run_id": self.run_id, "provider": "ollama",
                                        "model": "m", "auth": "none", "billing": "local"})
        entry = api._store.get_run(self.run_id)
        api._store.complete_run(self.run_id, status="interrupted", finished_at=api._utc(), exit_code=None,
                                result=api._with_run_usage(entry, {"status": "interrupted"}))
        # Recovery resets the stored result; process 2 adds only its own, really executed call.
        api._store.resume_run(self.run_id)
        self.ask(lambda _: httpx.Response(200, json={"message": {"content": DECISION}, "eval_count": 3}))
        result = api._with_run_usage(entry, {"status": "completed", "usage": {"model_calls": 1, "scope": "process"}})
        # A repeated outcome record of a finished call (e.g. a replay) changes nothing.
        first = api._store.list_provider_calls(self.run_id)[0]["call_id"]
        self.assertFalse(api._store.finish_provider_call(first, status="succeeded", duration_ms=1,
                                                         usage={"input_tokens": 999, "output_tokens": 999}))
        result = api._with_run_usage(entry, result)

        usage = result["usage"]
        self.assertEqual((usage["scope"], usage["model_calls"], usage["succeeded_calls"], usage["failed_calls"],
                          usage["interrupted_calls"]), ("run", 4, 2, 1, 1))
        # Only reported values are summed; unreported ones are flagged, never zero.
        self.assertEqual((usage["input_tokens"], usage["output_tokens"], usage["total_tokens"]), (120, 10, 127))
        self.assertEqual((usage["calls_without_usage"], usage["usage_complete"]), (3, False))
        self.assertEqual((usage["billing"], usage["auth"], usage["provider"]), ("local", "none", "ollama"))
        failed = [data for kind, data in self.events if kind == "model_activity" and data["status"] == "failed"][0]
        self.assertEqual((failed["error_kind"], failed["error_disposition"], failed["usage_reported"]),
                         ("server", "retry", False))
        self.assertNotIn("input_tokens", failed)
        # A cancelled engine reports no result; its recorded calls are still stored with the run.
        cancelled = api._with_run_usage({**entry, "status": "cancelled"}, None)
        self.assertEqual((cancelled["engine_result"], cancelled["usage"]["model_calls"]), (False, 4))
        summary = api.get_run_usage(self.run_id)
        self.assertEqual((summary["tokens"]["input_tokens"], summary["reported_calls"]["input_tokens"]), (120, 1))
        self.assertEqual(summary["groups"][0]["key"], {"provider": "ollama", "model": "m", "auth": "none",
                                                       "billing": "local"})

    def test_project_task_and_legacy_aggregation(self):
        conversation = api._store.create_conversation(title="Task", project_id=self.project["project_id"])
        task = api._store.create_task(self.project["project_id"], title="Task one", prompt="do it")
        api._store.update_task(task["task_id"], conversation_id=conversation["id"], run_id=self.run_id)
        with api._store._connect() as connection:
            connection.execute("UPDATE runs SET conversation_id = ? WHERE run_id = ?", (conversation["id"], self.run_id))
        self.ask(lambda _: httpx.Response(200, json={"message": {"content": DECISION}, "prompt_eval_count": 5,
                                                     "eval_count": 2}))
        # A run from before per-call recording: its usage is unknown, not zero.
        api._store.create_run({"run_id": f"old-{self.run_id}", "project_id": self.project["project_id"],
                               "workspace": isolated_data.DATA_DIR, "model": "m", "task": "t",
                               "status": "completed", "started_at": "2026-01-01T00:00:00+00:00"})
        usage = api.get_project_usage(self.project["project_id"])
        self.assertEqual((usage["runs"], usage["legacy_runs"], usage["complete"], usage["calls"]), (2, 1, False, 1))
        self.assertEqual(usage["tokens"]["total_tokens"], 7)
        self.assertEqual([(item["title"], item["calls"], item["complete"]) for item in usage["tasks"]],
                         [("Task one", 1, True)])
        self.assertEqual(api._store.usage_summary(task_id=task["task_id"])["tokens"]["input_tokens"], 5)
        # A legacy local run has no API costs; a legacy cloud API run makes the cost sum incomplete (L14).
        self.assertEqual((usage["cost"]["status"], usage["cost"]["complete"]), ("not_applicable", True))
        api._store.create_run({"run_id": f"old-api-{self.run_id}", "project_id": self.project["project_id"],
                               "workspace": isolated_data.DATA_DIR, "model": "gpt-6.1-terra", "task": "t",
                               "provider": "openai", "status": "completed",
                               "started_at": "2026-01-01T00:00:00+00:00"})
        cost = api.get_project_usage(self.project["project_id"])["cost"]
        self.assertEqual((cost["status"], cost["complete"], cost["legacy_api_runs"]), ("unknown", False, 1))

    def test_failures_are_classified_redacted_recorded_and_never_switch_provider(self):
        requests = []

        def unauthorized(request):
            requests.append(request)
            return httpx.Response(401, json={"error": {"message": f"Incorrect API key provided: {KEY}",
                                                       "type": "invalid_request_error", "code": "invalid_api_key"}})

        with patch.dict(providers._credentials, {"OPENAI_API_KEY": KEY}), \
                self.assertRaises(providers.ProviderError) as caught:
            self.ask(unauthorized, provider="openai", model="gpt-test", auth="api_key")
        self.assertEqual((caught.exception.kind, caught.exception.code, caught.exception.disposition),
                         ("authentication", "invalid_api_key", "fail"))
        # Exactly one request, to the run's provider; no retry, no other provider or authentication.
        self.assertEqual([str(request.url.host) for request in requests], ["api.openai.com"])
        record = api._store.list_provider_calls(self.run_id)[0]
        self.assertEqual((record["status"], record["error_kind"], record["error_status"], record["billing"]),
                         ("failed", "authentication", 401, "api"))
        persisted = json.dumps([record, self.events])
        self.assertNotIn(KEY, persisted)
        self.assertIn("[REDACTED]", record["error_message"])
        database = b"".join(path.read_bytes() for path in Path(isolated_data.DATA_DIR).glob("reaper-ai.sqlite3*"))
        self.assertNotIn(KEY.encode(), database)

        # Ollama: status codes become the shared kinds; only temporary failures are retried.
        cases = [(lambda _: httpx.Response(401, json={"error": "unauthorized"}), "authentication", "fail"),
                 (lambda _: httpx.Response(429, json={"error": "busy"}), "rate_limit", "retry"),
                 (lambda _: (_ for _ in ()).throw(httpx.ConnectError("refused")), "connection", "retry"),
                 (lambda _: httpx.Response(500, json={"error": "out of memory"}), "server", "observe")]
        for handler, kind, disposition in cases:
            with self.subTest(kind=kind), mock_client(handler), self.assertRaises(providers.ProviderError) as caught:
                providers.get_provider("ollama").decide(providers.ModelRequest("ollama", "m", "s", "u"))
            self.assertEqual((caught.exception.kind, caught.exception.disposition), (kind, disposition))
        # Rate limit and exhausted quota stay different kinds.
        self.assertEqual(providers.OpenAIProvider()._failed_response({"code": "insufficient_quota"}, None).kind, "quota")


if __name__ == "__main__":
    unittest.main()
