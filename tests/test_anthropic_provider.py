# Copyright (c) 2026 Robert Backhaus

"""Anthropic Messages API provider against simulated API responses (no paid requests)."""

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

KEY = "sk-ant-dummy-anthropic-0123456789"
DECISION = '{"kind":"action","reason":"read","action":{"tool":"read_file","args":{"path":"a.py","extra":[1,{"x":2}]}}}'


def message_payload(text=DECISION, stop_reason="end_turn", content=None, **extra):
    payload = {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-test",
               "content": content if content is not None else [
                   {"type": "thinking", "thinking": "Read the file first.", "signature": "sig"},
                   {"type": "text", "text": text, "citations": None}],
               "stop_reason": stop_reason, "stop_sequence": None, "stop_details": None,
               "usage": {"input_tokens": 400, "cache_creation_input_tokens": 500, "cache_read_input_tokens": 100,
                         "cache_creation": {"ephemeral_5m_input_tokens": 500, "ephemeral_1h_input_tokens": 0},
                         "output_tokens": 300, "output_tokens_details": {"thinking_tokens": 200},
                         "service_tier": "standard"}}
    payload.update(extra)
    return payload


def anthropic_api(handler, seen):
    """Route the provider's httpx.Client to an in-process Anthropic stand-in."""
    real_client = httpx.Client

    def factory(*, timeout, follow_redirects):
        seen.append({"timeout": timeout, "follow_redirects": follow_redirects})
        return real_client(transport=httpx.MockTransport(handler), timeout=timeout, follow_redirects=follow_redirects)
    return patch.object(providers.httpx, "Client", side_effect=factory)


class AnthropicProviderTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.dict(providers._credentials, {"ANTHROPIC_API_KEY": KEY})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_request_response_thinking_and_usage(self):
        requests, clients, events = [], [], []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json=message_payload())

        options = {"max_tokens": 8000, "effort": "high", "thinking": "adaptive", "thinking_display": "summarized"}
        metrics = {"deadline": time.monotonic() + 30, "model_calls": 0, "input_tokens": 0, "output_tokens": 0}
        token = engine._RUN.set(metrics)
        try:
            with anthropic_api(handler, clients), patch.object(engine, "PROVIDER", "anthropic"), \
                    patch.object(engine, "PROVIDER_ENDPOINT", "https://api.anthropic.com/v1"), \
                    patch.object(engine, "MODEL", "claude-test"), \
                    patch.dict("os.environ", {"REAPER_MODEL_OPTIONS": json.dumps(options)}), \
                    patch.object(engine, "_emit_event", side_effect=lambda kind, **data: events.append((kind, data))):
                system = engine._decision_system_prompt()
                decision = engine.ask_json(system, "full decision context")
                thinking = engine._LAST_MODEL_RESPONSE.get()
        finally:
            engine._RUN.reset(token)
        # Free-form tool arguments survive; the thinking block is kept apart from the JSON decision.
        self.assertEqual(decision, json.loads(DECISION))
        self.assertEqual((thinking["provider"], thinking["thinking"]), ("anthropic", "Read the file first."))
        request = requests[0]
        self.assertEqual(str(request.url), "https://api.anthropic.com/v1/messages")
        self.assertEqual(request.headers["authorization"], f"Bearer {KEY}")
        self.assertEqual(request.headers["anthropic-version"], "2026-10-21")
        self.assertNotIn("x-api-key", request.headers)
        self.assertEqual(clients[0]["follow_redirects"], False)
        self.assertLessEqual(clients[0]["timeout"], 30)
        body = json.loads(request.content)
        self.assertEqual(body, {"model": "claude-test", "max_tokens": 8000, "system": system,
                                "messages": [{"role": "user", "content": "full decision context"}],
                                "thinking": {"type": "adaptive", "display": "summarized"},
                                "output_config": {"effort": "high"}})
        # input_tokens excludes cache writes and reads: the total is their sum, the cache parts stay separate.
        self.assertEqual((metrics["input_tokens"], metrics["output_tokens"], metrics["cache_creation_input_tokens"],
                          metrics["cache_read_input_tokens"], metrics["reasoning_tokens"]), (1000, 300, 500, 100, 200))
        self.assertNotIn("cached_input_tokens", metrics)
        completed = [data for kind, data in events if kind == "model_activity" and data["status"] == "completed"][0]
        self.assertEqual((completed["provider"], completed["usage_reported"], completed["cache_read_input_tokens"]),
                         ("anthropic", True, 100))

        provider = providers.get_provider("anthropic")
        # Unset parameters are omitted except the required max_tokens; a fenced answer is accepted.
        bare = provider.request_body(providers.ModelRequest("anthropic", "m", "JSON", "u"))
        self.assertEqual(bare.keys(), {"model", "max_tokens", "system", "messages"})
        self.assertEqual(bare["max_tokens"], 16_000)
        fenced = "```json\n" + DECISION + "\n```"
        with anthropic_api(lambda _: httpx.Response(200, json=message_payload(
                text=fenced, usage={"output_tokens": 5})), []):
            response = provider.decide(providers.ModelRequest("anthropic", "m", "JSON", "u"))
        self.assertEqual(response.decision, json.loads(DECISION))
        self.assertIsNone(response.input_tokens)  # missing usage is not zero usage

    def test_parameters_are_validated(self):
        validate = providers.AnthropicProvider.validate_options
        self.assertEqual(validate({"effort": "low", "thinking": "disabled", "max_tokens": None}),
                         {"effort": "low", "thinking": "disabled"})
        for bad in ({"temperature": 0.2}, {"top_k": 40}, {"num_ctx": 8192}, {"reasoning_effort": "low"},
                    {"max_tokens": 0}, {"max_tokens": True}, {"effort": "minimal"}, {"thinking": "enabled"},
                    {"thinking_display": "summarized"}, {"thinking": "between_tools", "effort": "max"}):
            with self.subTest(bad=bad), self.assertRaises(providers.ProviderError):
                validate(bad)
        with self.assertRaises(providers.ProviderError) as removed:
            validate({"temperature": 0})
        self.assertIn("2026-10-21", str(removed.exception))

    def test_errors_are_classified_and_redacted(self):
        provider = providers.get_provider("anthropic")
        request = providers.ModelRequest(provider="anthropic", model="claude-test", system="JSON", user="u")

        def error(status, error_type, message="failure", code=None, headers=None):
            body = {"type": "error", "error": {"type": error_type, "message": message}, "request_id": "req_1"}
            if code:
                body["error"]["details"] = {"error_code": code}
            return lambda _: httpx.Response(status, json=body, headers=headers or {})

        def throw(exc):
            def handler(_):
                raise exc
            return handler

        def stopped(reason, **extra):
            return lambda _: httpx.Response(200, json=message_payload(stop_reason=reason, **extra))

        cases = [
            (error(401, "authentication_error", f"invalid x-api-key: {KEY}"), "authentication", "fail"),
            (error(403, "permission_error"), "permission", "fail"),
            (error(404, "not_found_error", "model: claude-x"), "model_unavailable", "fail"),
            (error(400, "invalid_request_error", "prompt is too long: 1200000 tokens > 1000000 maximum"),
             "context_overflow", "fail"),
            (error(400, "invalid_request_error", '"thinking.type.disabled" is not supported for this model.'),
             "invalid_request", "fail"),
            (error(402, "billing_error"), "quota", "fail"),
            # v1.2.4 Phase C: the credit refusal observed in Phase B (sanitized); other 400s stay invalid_request.
            (error(400, "invalid_request_error", "Your credit balance is too low to access the Anthropic API. Please "
                   "go to Plans & Billing to upgrade or purchase credits."), "quota", "fail"),
            (error(429, "rate_limit_error", code="enforced_spend_limit_reached"), "quota", "fail"),
            (error(429, "rate_limit_error", headers={"retry-after": "7"}), "rate_limit", "retry"),
            (error(529, "overloaded_error"), "server", "retry"),
            (error(500, "api_error"), "server", "retry"),
            (error(500, "api_error", headers={"x-should-retry": "false"}), "server", "fail"),
            (lambda _: httpx.Response(307, headers={"location": "https://elsewhere.example/v1/messages"}), "other", "fail"),
            (throw(httpx.ConnectError("refused")), "connection", "retry"),
            (throw(httpx.ReadTimeout("timed out")), "timeout", "observe"),
            (stopped("max_tokens"), "incomplete", "observe"),
            (stopped("model_context_window_exceeded"), "context_overflow", "fail"),
            (stopped("refusal", stop_details={"type": "refusal", "category": "cyber", "explanation": "declined"}),
             "refusal", "observe"),
            (stopped("tool_use"), "invalid_response", "observe"),
            (lambda _: httpx.Response(200, json=message_payload(text="not json")), "invalid_json", "observe"),
            (lambda _: httpx.Response(200, json=message_payload(content=[
                {"type": "thinking", "thinking": "", "signature": "sig"}])), "invalid_response", "observe"),
        ]
        for handler, kind, disposition in cases:
            calls = []
            with self.subTest(kind=kind, disposition=disposition), \
                    anthropic_api(lambda r, h=handler: calls.append(r) or h(r), []), \
                    self.assertRaises(providers.ProviderError) as caught:
                provider.decide(request)
            self.assertEqual((caught.exception.kind, caught.exception.disposition), (kind, disposition))
            self.assertEqual(len(calls), 1)  # never retried or redirected inside the provider
            self.assertNotIn(KEY, str(caught.exception))
            if kind == "rate_limit":
                self.assertEqual(caught.exception.retry_after, 7.0)
            if kind == "authentication":
                self.assertIn("req_1", str(caught.exception))
            if kind == "incomplete":
                self.assertEqual(caught.exception.usage["output_tokens"], 300)  # billed, still counted
                self.assertEqual(caught.exception.thinking, "Read the file first.")

    def test_credentials_go_only_to_the_official_endpoint(self):
        for endpoint in ("http://127.0.0.1:11434", "https://proxy.example/v1", "http://api.anthropic.com/v1",
                         "https://api.openai.com/v1"):
            with self.subTest(endpoint=endpoint), self.assertRaises(providers.ProviderError):
                providers.get_provider("anthropic", endpoint)
        self.assertEqual(providers.get_provider("anthropic", "https://api.anthropic.com/v1/").base_url,
                         "https://api.anthropic.com/v1")
        with patch.dict(providers._credentials, {}, clear=True), patch.dict("os.environ", {}, clear=True), \
                self.assertRaises(providers.ProviderError) as missing:
            providers.get_provider("anthropic").list_models()
        self.assertEqual((missing.exception.kind, missing.exception.disposition), ("configuration", "fail"))
        with patch.dict(providers._credentials, {"OPENAI_API_KEY": "sk-dummy-openai-0123456789"}):
            environment = api._engine_environment("anthropic", None, "m", {})
            self.assertEqual(environment.get("ANTHROPIC_API_KEY"), KEY)
            self.assertNotIn("OPENAI_API_KEY", environment)
            self.assertNotIn("ANTHROPIC_API_KEY", api._engine_environment("openai", None, "m", {}))
        self.assertNotIn("ANTHROPIC_API_KEY", api._engine_environment("ollama", None, "m", {}))

    def test_permanent_failure_ends_the_run_explicitly(self):
        def handler(_):
            return httpx.Response(401, json={"type": "error", "error": {"type": "authentication_error",
                                                                        "message": "invalid x-api-key"}})

        with tempfile.TemporaryDirectory(dir=isolated_data.DATA_DIR) as workspace, anthropic_api(handler, []), \
                patch.object(engine, "PROVIDER", "anthropic"), patch.object(engine, "PROVIDER_ENDPOINT", None), \
                patch.object(engine, "MODEL", "claude-test"), patch.dict("os.environ", {"REAPER_API_RUN_ID": ""}), \
                patch.object(engine, "_emit_event"):
            (Path(workspace) / "a.py").write_text("x = 1\n", encoding="utf-8")
            result = engine.run("Inspect a.py", workspace)
        self.assertEqual(result["status"], "failed")
        self.assertIn("anthropic authentication error", result["reason"])
        self.assertEqual(result["usage"]["model_calls"], 1)

    def test_models_project_configuration_and_recovery(self):
        path = Path(isolated_data.DATA_DIR) / f".reaper-ai-test-{uuid.uuid4().hex}.sqlite3"
        saved = (api._store, api._runs, api._active, api._procs)
        api._store, api._runs, api._active, api._procs = Store(path), {}, None, {}
        self.addCleanup(lambda: setattr(api, "_store", saved[0]) or setattr(api, "_runs", saved[1])
                        or setattr(api, "_active", saved[2]) or setattr(api, "_procs", saved[3]))
        options = {"effort": "medium", "thinking": "adaptive"}
        project = api.create_project(api.ProjectCreateRequest(
            name="Claude", workspace=isolated_data.DATA_DIR, model="claude-a", provider="anthropic",
            provider_options=options))
        self.assertEqual(api._store.get_project(project["project_id"])["provider_options"], options)
        for bad in ({"temperature": 0.5}, {"max_output_tokens": 2048}):
            with self.subTest(bad=bad), self.assertRaises(api.HTTPException) as rejected:
                api.update_project(project["project_id"], api.ProjectUpdateRequest(provider_options=bad))
            self.assertEqual(rejected.exception.status_code, 422)

        listed = []

        def handler(request):
            listed.append(str(request.url))
            page = {"data": [{"type": "model", "id": "claude-b", "display_name": "B"}], "has_more": False,
                    "first_id": "claude-b", "last_id": "claude-b"}
            if "after_id" not in request.url.params:
                page = {"data": [{"type": "model", "id": "claude-a", "display_name": "A", "max_tokens": 128000,
                                  "capabilities": {"thinking": {"supported": True, "types": {
                                      "enabled": {"supported": False}, "adaptive": {"supported": True}}},
                                      "effort": {"supported": True, "low": {"supported": True},
                                                 "max": {"supported": False}}}}], "has_more": True,
                        "first_id": "claude-a", "last_id": "claude-a"}
            return httpx.Response(200, json=page, headers={"anthropic-organization-id": "org-test",
                                                           "anthropic-workspace-id": "wrkspc_test"})

        with anthropic_api(handler, []):
            # L05: reported limits and explicit thinking/effort support reach the GUI; absent means unknown.
            self.assertEqual(api.get_models(project_id=project["project_id"]), {
                "provider": "anthropic", "endpoint": "https://api.anthropic.com/v1", "models": ["claude-a", "claude-b"],
                "capabilities": {"claude-a": {"thinking": {"adaptive": True}, "effort": {"low": True, "max": False},
                                              "max_tokens": 128000, "thinking_supported": True,
                                              "effort_supported": True},
                                 "claude-b": {"thinking": {}, "effort": {}}}})
        self.assertEqual(listed, ["https://api.anthropic.com/v1/models?limit=1000",
                                  "https://api.anthropic.com/v1/models?limit=1000&after_id=claude-a"])
        with patch.dict(providers._credentials, {}, clear=True), self.assertRaises(api.HTTPException) as missing:
            api.get_models(provider="anthropic")
        self.assertEqual(missing.exception.status_code, 422)
        self.assertIn("ANTHROPIC_API_KEY", missing.exception.detail)

        envs = []

        class Process:
            pid = 4321

        def fake_popen(*args, **kwargs):
            envs.append(kwargs["env"])
            return Process()

        snapshot = {"max_tokens": 16_000, **options}
        with patch.object(api, "_is_windows", return_value=True), \
                patch.object(api, "_installed_models", side_effect=lambda *a, account=None, **k: (account.update(organization="org-test/wrkspc_test") if account is not None else None) or ["claude-a", "claude-b"]), \
                patch.object(api, "_refresh_index"), \
                patch.object(api.subprocess, "Popen", side_effect=fake_popen), patch.object(api.threading, "Thread"):
            run = api.start_run(api.StartRequest(project_id=project["project_id"], task="Inspect"))
            stored = api._store.get_run(run["run_id"])
            self.assertEqual((stored["provider"], stored["provider_endpoint"], stored["model"], stored["model_options"]),
                             ("anthropic", "https://api.anthropic.com/v1", "claude-a", snapshot))
            api._store.update_run_status(run["run_id"], "interrupted")
            api._runs, api._active = {}, None
            api._store.save_checkpoint(run["run_id"], stage="agent_observe", next_stage="agent_decide",
                                       state={"workspace": run["workspace"], "agent": {"observations": []}},
                                       stage_result={"status": "agent_observed"})
            api.update_project(project["project_id"], api.ProjectUpdateRequest(
                model="claude-b", provider_options={"effort": "max", "max_tokens": 1024}))
            api.resume_run(run["run_id"])
            api._store.update_run_status(run["run_id"], "interrupted")
            api._runs, api._active = {}, None
            with patch.dict(providers._credentials, {}, clear=True), self.assertRaises(api.HTTPException) as no_key:
                api.resume_run(run["run_id"])
        self.assertEqual(no_key.exception.status_code, 422)
        resumed = envs[-1]
        self.assertEqual((resumed["REAPER_PROVIDER"], resumed["REAPER_PROVIDER_ENDPOINT"], resumed["REAPER_MODEL"]),
                         ("anthropic", "https://api.anthropic.com/v1", "claude-a"))
        self.assertEqual(json.loads(resumed["REAPER_MODEL_OPTIONS"]), snapshot)
        self.assertEqual(resumed["ANTHROPIC_API_KEY"], KEY)  # fetched again from the credential source
        self.assertNotIn("OPENAI_API_KEY", resumed)
        self.assertNotIn(KEY, path.read_bytes().decode("utf-8", "ignore"))
        for suffix in ("", "-shm", "-wal"):
            Path(str(path) + suffix).unlink(missing_ok=True)

    def test_recovery_stays_on_the_api_key_organization(self):
        # v1.2.4 (L12): a replaced key of the same organization resumes; a key of another
        # organization, or one whose organization is not confirmed, never moves the run's billing.
        path = Path(isolated_data.DATA_DIR) / f".reaper-ai-test-{uuid.uuid4().hex}.sqlite3"
        saved = (api._store, api._runs, api._active, api._procs)
        api._store, api._runs, api._active, api._procs = Store(path), {}, None, {}
        self.addCleanup(lambda: setattr(api, "_store", saved[0]) or setattr(api, "_runs", saved[1])
                        or setattr(api, "_active", saved[2]) or setattr(api, "_procs", saved[3]))
        project = api.create_project(api.ProjectCreateRequest(
            name="Claude org", workspace=isolated_data.DATA_DIR, model="claude-a", provider="anthropic"))
        organization = {"value": "org-aaaa-1111", "workspace": "wrkspc_a"}
        listed_with = []

        def handler(request):
            listed_with.append(request.headers["authorization"])
            headers = {"anthropic-organization-id": organization["value"]} if organization["value"] else {}
            if organization["workspace"]:
                headers["anthropic-workspace-id"] = organization["workspace"]
            return httpx.Response(200, headers=headers, json={"data": [{"type": "model", "id": "claude-a"}],
                                                               "has_more": False})

        envs = []

        class Process:
            pid = 4321

        def fake_popen(*args, **kwargs):
            envs.append(kwargs["env"])
            return Process()

        def interrupt(run_id):
            api._store.update_run_status(run_id, "interrupted")
            api._runs, api._active = {}, None

        with anthropic_api(handler, []), patch.object(api, "_refresh_index"), \
                patch.object(api.subprocess, "Popen", side_effect=fake_popen), patch.object(api.threading, "Thread"):
            run = api.start_run(api.StartRequest(project_id=project["project_id"], task="Inspect"))
            self.assertEqual(api._store.get_run(run["run_id"])["provider_account"], "org-aaaa-1111/wrkspc_a")
            # The identity check and the engine use the same key read (B0).
            self.assertEqual(listed_with[-1], f"Bearer {envs[-1]['ANTHROPIC_API_KEY']}")
            self.assertNotIn("REAPER_PROVIDER_ACCOUNT", envs[-1])
            interrupt(run["run_id"])
            api._store.save_checkpoint(run["run_id"], stage="agent_observe", next_stage="agent_decide",
                                       state={"workspace": run["workspace"], "agent": {"observations": []}},
                                       stage_result={"status": "agent_observed"})
            for other, workspace, expected in (("org-bbbb-2222", "wrkspc_a", "belongs to org-bbbb-2222/wrkspc_a"),
                                               ("org-aaaa-1111", "wrkspc_b", "belongs to org-aaaa-1111/wrkspc_b"),
                                               ("org-aaaa-1111", None, "could not be confirmed"),
                                               (None, "wrkspc_a", "could not be confirmed")):
                organization["value"], organization["workspace"] = other, workspace
                with self.subTest(organization=other), self.assertRaises(api.HTTPException) as refused:
                    api.resume_run(run["run_id"])
                self.assertEqual(refused.exception.status_code, 422)
                self.assertIn(expected, refused.exception.detail)
            self.assertEqual(len(envs), 1)  # nothing was started on another organization
            # A run without a recorded account (before v1.2.4) is never resumed on the current key.
            def set_account(value):
                with api._store._connect() as connection:
                    connection.execute("UPDATE runs SET provider_account = ? WHERE run_id = ?", (value, run["run_id"]))

            set_account(None)
            organization["value"], organization["workspace"] = "org-aaaa-1111", "wrkspc_a"
            with self.assertRaises(api.HTTPException) as legacy:
                api.resume_run(run["run_id"])
            self.assertIn("no confirmed API account", legacy.exception.detail)
            self.assertEqual(len(envs), 1)
            set_account("org-aaaa-1111/wrkspc_a")
            with patch.dict(providers._credentials, {"ANTHROPIC_API_KEY": KEY + "-rotated"}):
                api.resume_run(run["run_id"])
        self.assertEqual(envs[-1]["ANTHROPIC_API_KEY"], KEY + "-rotated")
        self.assertNotIn(KEY, path.read_bytes().decode("utf-8", "ignore"))
        for suffix in ("", "-shm", "-wal"):
            Path(str(path) + suffix).unlink(missing_ok=True)


    def test_run_start_refuses_parameters_the_model_list_reports_unsupported(self):
        # B0 (L07): a setting saved before the GUI guard (or through the API) is checked at run start
        # against the capabilities of the same model-list request; nothing is started or sent.
        path = Path(isolated_data.DATA_DIR) / f".reaper-ai-test-{uuid.uuid4().hex}.sqlite3"
        saved = (api._store, api._runs, api._active, api._procs)
        api._store, api._runs, api._active, api._procs = Store(path), {}, None, {}
        self.addCleanup(lambda: setattr(api, "_store", saved[0]) or setattr(api, "_runs", saved[1])
                        or setattr(api, "_active", saved[2]) or setattr(api, "_procs", saved[3]))
        project = api.create_project(api.ProjectCreateRequest(
            name="Legacy", workspace=isolated_data.DATA_DIR, model="claude-sonnet-5-5", provider="anthropic",
            provider_options={"thinking": "disabled", "max_tokens": 200_000}))
        model = {"type": "model", "id": "claude-sonnet-5-5", "max_tokens": 128000, "capabilities": {
            "thinking": {"supported": True, "types": {"adaptive": {"supported": True}, "disabled": {"supported": False}}},
            "effort": {"supported": True, "max": {"supported": True}}}}

        def handler(request):
            return httpx.Response(200, json={"data": [model], "has_more": False}, headers={
                "anthropic-organization-id": "org-a", "anthropic-workspace-id": "wrkspc_a"})

        with anthropic_api(handler, []), patch.object(api, "_refresh_index"), \
                patch.object(api.subprocess, "Popen") as popen, patch.object(api.threading, "Thread"):
            with self.assertRaises(api.HTTPException) as refused:
                api.start_run(api.StartRequest(project_id=project["project_id"], task="Inspect"))
            self.assertEqual(refused.exception.status_code, 422)
            self.assertIn("thinking 'disabled'", refused.exception.detail)
            self.assertIn("max_tokens 200000", refused.exception.detail)
            popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
