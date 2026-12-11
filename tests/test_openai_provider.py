# Copyright (c) 2026 Robert Backhaus

"""OpenAI Responses API provider against simulated API responses (no paid requests)."""

import isolated_data  # noqa: F401  -- before reaper_ai: isolated REAPER_DATA_DIR
import json
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import httpx

from reaper_ai import api, engine, providers
from reaper_ai.persistence import Store

KEY = "sk-dummy-openai-0123456789"
DECISION = '{"kind":"action","reason":"read","action":{"tool":"read_file","args":{"path":"a.py","extra":[1,{"x":2}]}}}'


def response_payload(text=DECISION, **extra):
    payload = {"id": "resp_1", "object": "response", "status": "completed", "model": "gpt-test",
               "output": [{"type": "reasoning", "summary": []},
                          {"type": "message", "role": "assistant", "status": "completed",
                           "content": [{"type": "output_text", "text": text, "annotations": []}]}],
               "usage": {"input_tokens": 1000, "input_tokens_details": {"cached_tokens": 600},
                         "output_tokens": 300, "output_tokens_details": {"reasoning_tokens": 200},
                         "total_tokens": 1300}}
    payload.update(extra)
    return payload


def openai_api(handler, seen):
    """Route the provider's httpx.Client to an in-process OpenAI stand-in."""
    real_client = httpx.Client

    def factory(*, timeout, follow_redirects):
        seen.append({"timeout": timeout, "follow_redirects": follow_redirects})
        return real_client(transport=httpx.MockTransport(handler), timeout=timeout, follow_redirects=follow_redirects)
    return patch.object(providers.httpx, "Client", side_effect=factory)


class OpenAIProviderTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.dict(providers._credentials, {"OPENAI_API_KEY": KEY})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_request_response_parameters_and_usage(self):
        requests, clients, events = [], [], []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json=response_payload())

        options = {"max_output_tokens": 4096, "reasoning_effort": "low", "temperature": 0.2, "top_p": 0.5}
        metrics = {"deadline": time.monotonic() + 30, "model_calls": 0, "input_tokens": 0, "output_tokens": 0}
        token = engine._RUN.set(metrics)
        try:
            with openai_api(handler, clients), patch.object(engine, "PROVIDER", "openai"), \
                    patch.object(engine, "PROVIDER_ENDPOINT", "https://api.openai.com/v1"), \
                    patch.object(engine, "MODEL", "gpt-test"), \
                    patch.dict("os.environ", {"REAPER_MODEL_OPTIONS": json.dumps(options)}), \
                    patch.object(engine, "_emit_event", side_effect=lambda kind, **data: events.append((kind, data))):
                decision = engine.ask_json(engine._decision_system_prompt(), "full decision context")
        finally:
            engine._RUN.reset(token)
        # Free-form tool arguments survive JSON mode and the shared local validation.
        self.assertEqual(decision, json.loads(DECISION))
        request = requests[0]
        self.assertEqual(str(request.url), "https://api.openai.com/v1/responses")
        self.assertEqual(request.headers["authorization"], f"Bearer {KEY}")
        self.assertEqual(clients[0]["follow_redirects"], False)
        self.assertLessEqual(clients[0]["timeout"], 30)
        body = json.loads(request.content)
        self.assertEqual(body["model"], "gpt-test")
        self.assertEqual([item["role"] for item in body["input"]], ["developer", "user"])
        self.assertIn("JSON", body["input"][0]["content"])  # JSON mode requires the word in the context
        self.assertEqual(body["input"][1]["content"], "full decision context")
        self.assertEqual(body["text"], {"format": {"type": "json_object"}})
        self.assertIs(body["store"], False)
        self.assertEqual((body["max_output_tokens"], body["temperature"], body["top_p"], body["reasoning"]),
                         (4096, 0.2, 0.5, {"effort": "low"}))
        for absent in ("tools", "previous_response_id", "conversation", "options", "num_ctx", "top_k"):
            self.assertNotIn(absent, body)
        # Cached and reasoning tokens are parts of the totals, not added to them.
        self.assertEqual((metrics["input_tokens"], metrics["output_tokens"], metrics["cached_input_tokens"],
                          metrics["reasoning_tokens"]), (1000, 300, 600, 200))
        completed = [data for kind, data in events if kind == "model_activity" and data["status"] == "completed"][0]
        self.assertEqual((completed["provider"], completed["usage_reported"], completed["cached_input_tokens"]),
                         ("openai", True, 600))
        # Unset parameters are omitted (model defaults); missing usage is not counted as zero usage.
        provider = providers.get_provider("openai")
        self.assertEqual(provider.request_body(providers.ModelRequest("openai", "m", "JSON", "u")).keys(),
                         {"model", "input", "text", "store"})
        metrics = {"model_calls": 1, "input_tokens": 0, "output_tokens": 0}
        engine._record_usage(metrics, {"input_tokens": None, "output_tokens": None})
        self.assertEqual(engine._run_usage(metrics, time.monotonic())["calls_without_usage"], 1)
        self.assertNotIn("cached_input_tokens", engine._run_usage(metrics, time.monotonic()))

    def test_errors_are_classified_and_redacted(self):
        provider = providers.get_provider("openai")
        request = providers.ModelRequest(provider="openai", model="gpt-test", system="JSON", user="u")

        def error(status, code="", message="failure", headers=None, error_type="invalid_request_error"):
            body = {"error": {"message": message, "type": error_type, "param": None, "code": code}}
            return lambda _: httpx.Response(status, json=body, headers=headers or {})

        def throw(exc):
            def handler(_):
                raise exc
            return handler

        cases = [
            (error(401, "invalid_api_key", f"Incorrect API key provided: {KEY}"), "authentication", "fail"),
            (error(403, message="Country, region, or territory not supported"), "permission", "fail"),
            (error(404, "model_not_found", "The model `gpt-x` does not exist"), "model_unavailable", "fail"),
            (error(400, "context_length_exceeded", "maximum context length exceeded"), "context_overflow", "fail"),
            (error(400, "unsupported_parameter", "Unsupported parameter: 'temperature'"), "invalid_request", "fail"),
            (error(429, "insufficient_quota", error_type="insufficient_quota"), "quota", "fail"),
            (error(429, "rate_limit_exceeded", headers={"retry-after": "7"}), "rate_limit", "retry"),
            (error(503, "server_is_overloaded"), "server", "retry"),
            (lambda _: httpx.Response(307, headers={"location": "https://elsewhere.example/v1/responses"}), "other", "fail"),
            (throw(httpx.ConnectError("refused")), "connection", "retry"),
            (throw(httpx.ReadTimeout("timed out")), "timeout", "observe"),
            (lambda _: httpx.Response(200, json=response_payload(
                status="incomplete", incomplete_details={"reason": "max_output_tokens"})), "incomplete", "observe"),
            (lambda _: httpx.Response(200, json=response_payload(
                status="incomplete", incomplete_details={"reason": "content_filter"})), "refusal", "observe"),
            (lambda _: httpx.Response(200, json=response_payload(output=[{"type": "message", "content": [
                {"type": "refusal", "refusal": "I can't help with that."}]}])), "refusal", "observe"),
            (lambda _: httpx.Response(200, json=response_payload(text="not json")), "invalid_json", "observe"),
            (lambda _: httpx.Response(200, json=response_payload(output=[])), "invalid_response", "observe"),
        ]
        for handler, kind, disposition in cases:
            calls = []
            with self.subTest(kind=kind), openai_api(lambda r, h=handler: calls.append(r) or h(r), []), \
                    self.assertRaises(providers.ProviderError) as caught:
                provider.decide(request)
            self.assertEqual((caught.exception.kind, caught.exception.disposition), (kind, disposition))
            self.assertEqual(len(calls), 1)  # never retried or redirected inside the provider
            self.assertNotIn(KEY, str(caught.exception))
            if kind == "rate_limit":
                self.assertEqual(caught.exception.retry_after, 7.0)
            if kind == "incomplete":
                self.assertEqual(caught.exception.usage["output_tokens"], 300)  # billed, still counted

        # Temporary failures back off within the run budget and stop after a bounded number of retries.
        metrics = {"deadline": time.monotonic() + 100}
        temporary = providers.ProviderError("openai", "rate_limit", "slow down", disposition="retry", retry_after=7)
        with patch.object(engine.time, "sleep") as sleep:
            for _ in range(engine._MAX_CONSECUTIVE_PROVIDER_RETRIES):
                engine._wait_before_retry(metrics, temporary)
            with self.assertRaises(providers.ProviderError) as exhausted:
                engine._wait_before_retry(metrics, temporary)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [7, 7, 7])
        self.assertEqual(exhausted.exception.disposition, "fail")

    def test_credentials_go_only_to_the_official_endpoint(self):
        for endpoint in ("http://127.0.0.1:11434", "https://proxy.example/v1", "http://api.openai.com/v1"):
            with self.subTest(endpoint=endpoint), self.assertRaises(providers.ProviderError):
                providers.get_provider("openai", endpoint)
        self.assertEqual(providers.get_provider("openai", "https://api.openai.com/v1/").base_url,
                         "https://api.openai.com/v1")
        with patch.dict(providers._credentials, {}, clear=True), patch.dict("os.environ", {}, clear=True), \
                self.assertRaises(providers.ProviderError) as missing:
            providers.get_provider("openai").list_models()
        self.assertEqual((missing.exception.kind, missing.exception.disposition), ("configuration", "fail"))
        self.assertEqual(api._engine_environment("ollama", None, "m", {}).get("OPENAI_API_KEY"), None)
        with self.assertRaises(providers.ProviderError):
            providers.OpenAIProvider.validate_options({"num_ctx": 8192})

    def test_permanent_failure_ends_the_run_explicitly(self):
        def handler(_):
            return httpx.Response(401, json={"error": {"message": "Incorrect API key provided: sk-abc***xyz",
                                                       "type": "invalid_request_error", "code": "invalid_api_key"}})

        with tempfile.TemporaryDirectory(dir=isolated_data.DATA_DIR) as workspace, openai_api(handler, []), \
                patch.object(engine, "PROVIDER", "openai"), patch.object(engine, "PROVIDER_ENDPOINT", None), \
                patch.object(engine, "MODEL", "gpt-test"), patch.dict("os.environ", {"REAPER_API_RUN_ID": ""}), \
                patch.object(engine, "_emit_event"):
            (Path(workspace) / "a.py").write_text("x = 1\n", encoding="utf-8")
            result = engine.run("Inspect a.py", workspace)
        self.assertEqual(result["status"], "failed")
        self.assertIn("openai authentication error", result["reason"])
        self.assertEqual(result["usage"]["model_calls"], 1)

    def test_models_project_configuration_and_recovery(self):
        path = Path(isolated_data.DATA_DIR) / f".reaper-ai-test-{uuid.uuid4().hex}.sqlite3"
        saved = (api._store, api._runs, api._active, api._procs)
        api._store, api._runs, api._active, api._procs = Store(path), {}, None, {}
        self.addCleanup(lambda: setattr(api, "_store", saved[0]) or setattr(api, "_runs", saved[1])
                        or setattr(api, "_active", saved[2]) or setattr(api, "_procs", saved[3]))
        options = {"max_output_tokens": 2048, "reasoning_effort": "medium"}
        project = api.create_project(api.ProjectCreateRequest(
            name="Cloud", workspace=isolated_data.DATA_DIR, model="gpt-a", provider="openai", provider_options=options))
        self.assertEqual(api._store.get_project(project["project_id"])["provider_options"], options)
        for bad in ({"reasoning_effort": "extreme"}, {"max_output_tokens": 8}, {"seed": 1}):
            with self.subTest(bad=bad), self.assertRaises(api.HTTPException) as rejected:
                api.update_project(project["project_id"], api.ProjectUpdateRequest(provider_options=bad))
            self.assertEqual(rejected.exception.status_code, 422)

        listed = []

        def handler(request):
            listed.append(str(request.url))
            return httpx.Response(200, headers={"openai-organization": "org-test"}, json={"object": "list", "data": [
                {"id": "gpt-a", "object": "model", "created": 1, "owned_by": "openai"},
                {"id": "gpt-b", "object": "model", "created": 2, "owned_by": "openai"}]})

        with openai_api(handler, []):
            self.assertEqual(api.get_models(project_id=project["project_id"]),
                             {"provider": "openai", "endpoint": "https://api.openai.com/v1",
                              "models": ["gpt-a", "gpt-b"], "capabilities": {}})
            self.assertEqual(api.get_models(provider="openai")["models"], ["gpt-a", "gpt-b"])
        self.assertEqual(listed, ["https://api.openai.com/v1/models"] * 2)
        with patch.dict(providers._credentials, {}, clear=True), self.assertRaises(api.HTTPException) as missing:
            api.get_models(provider="openai")
        self.assertEqual(missing.exception.status_code, 422)
        self.assertIn("OPENAI_API_KEY", missing.exception.detail)

        envs = []

        class Process:
            pid = 4321

        def fake_popen(*args, **kwargs):
            envs.append(kwargs["env"])
            return Process()

        with patch.object(api, "_is_windows", return_value=True), \
                patch.object(api, "_installed_models", side_effect=lambda *a, account=None, **k: (account.update(organization="org-test") if account is not None else None) or ["gpt-a", "gpt-b"]), \
                patch.object(api, "_refresh_index"), \
                patch.object(api.subprocess, "Popen", side_effect=fake_popen), patch.object(api.threading, "Thread"):
            run = api.start_run(api.StartRequest(project_id=project["project_id"], task="Inspect"))
            stored = api._store.get_run(run["run_id"])
            self.assertEqual((stored["provider"], stored["provider_endpoint"], stored["model"], stored["model_options"]),
                             ("openai", "https://api.openai.com/v1", "gpt-a", options))
            api._store.update_run_status(run["run_id"], "interrupted")
            api._runs, api._active = {}, None
            api._store.save_checkpoint(run["run_id"], stage="agent_observe", next_stage="agent_decide",
                                       state={"workspace": run["workspace"], "agent": {"observations": []}},
                                       stage_result={"status": "agent_observed"})
            api.update_project(project["project_id"], api.ProjectUpdateRequest(
                provider="ollama", model="gpt-b", provider_options={}))
            api.resume_run(run["run_id"])
            api._store.update_run_status(run["run_id"], "interrupted")
            api._runs, api._active = {}, None
            with patch.dict(providers._credentials, {}, clear=True), self.assertRaises(api.HTTPException) as no_key:
                api.resume_run(run["run_id"])
        self.assertEqual(no_key.exception.status_code, 422)
        resumed = envs[-1]
        self.assertEqual((resumed["REAPER_PROVIDER"], resumed["REAPER_PROVIDER_ENDPOINT"], resumed["REAPER_MODEL"]),
                         ("openai", "https://api.openai.com/v1", "gpt-a"))
        self.assertEqual(json.loads(resumed["REAPER_MODEL_OPTIONS"]), options)
        self.assertEqual(resumed["OPENAI_API_KEY"], KEY)  # fetched again from the credential source
        self.assertNotIn(KEY, path.read_bytes().decode("utf-8", "ignore"))
        for suffix in ("", "-shm", "-wal"):
            Path(str(path) + suffix).unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
