# Copyright (c) 2026 Robert Backhaus

"""L15: the generic provider for local OpenAI-compatible servers (LM Studio, llama.cpp, vLLM, LocalAI, Jan).

All server responses are simulated by a small HTTP server on 127.0.0.1; nothing leaves the machine.
"""

import isolated_data  # noqa: F401  -- before reaper_ai: isolated REAPER_DATA_DIR and credential target
import json
import os
import uuid
from pathlib import Path
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

from fastapi.testclient import TestClient

from reaper_ai import api, engine, providers
from reaper_ai.persistence import Store
from reaper_ai.providers import ModelRequest, OpenAICompatibleProvider, ProviderError, validate_local_endpoint

HEADERS = {"X-Reaper-Request": "1", "Origin": "http://127.0.0.1:8000", "Sec-Fetch-Site": "same-origin"}
DECISION = {"thought": "done", "action": None, "final": "ok"}


class FakeServer:
    """Answers /v1/models and /v1/chat/completions with queued responses and records every request."""

    def __init__(self):
        self.requests: list[dict] = []
        self.responses: list[tuple[int, dict | str, dict]] = []
        self.models = {"object": "list", "data": [{"id": "qwen3.8-q5", "object": "model"}, {"id": "gemma-5-12b"}]}
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _answer(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"null") if length else None
                owner.requests.append({"method": self.command, "path": self.path, "body": body,
                                       "authorization": self.headers.get("Authorization")})
                if self.command == "GET" and self.path == "/v1/models" and not owner.responses:
                    status, payload, headers = 200, owner.models, {}
                else:
                    status, payload, headers = owner.responses.pop(0)
                data = payload.encode() if isinstance(payload, str) else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = _answer

        # Single-threaded: tests patch threading.Thread for the run supervisor.
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def completion(content, finish="stop", **message):
    return {"id": "c1", "object": "chat.completion", "model": "qwen3.8-q5",
            "choices": [{"index": 0, "finish_reason": finish, "message": {"role": "assistant", "content": content,
                                                                          **message}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150,
                      "completion_tokens_details": {"reasoning_tokens": 12}}}


TOKEN = "lm-local-dummy-token-0123456789"
CLOUD = "sk-cloud-dummy-openai-0123456789"


class EndpointValidationTests(unittest.TestCase):
    def test_loopback_endpoints_only_normalized_uniquely(self):
        cases = {"http://127.0.0.1:1234/v1": "http://127.0.0.1:1234/v1",
                 "http://127.0.0.1:1234": "http://127.0.0.1:1234/v1",
                 " http://127.0.0.1:1234/v1/ ": "http://127.0.0.1:1234/v1",
                 "HTTP://LocalHost:8080/v1": "http://localhost:8080/v1",
                 "http://[::1]:1337": "http://[::1]:1337/v1",
                 "http://[0:0:0:0:0:0:0:1]:1337/v1": "http://[::1]:1337/v1",
                 "http://127.0.0.2:8000/api/v1": "http://127.0.0.2:8000/api/v1",
                 "https://localhost/v1": "https://localhost:443/v1"}
        for raw, expected in cases.items():
            self.assertEqual(validate_local_endpoint("openai_compatible", raw), expected, raw)
        self.assertEqual(OpenAICompatibleProvider().base_url, "http://127.0.0.1:1234/v1")
        for raw in ("", "   ", "127.0.0.1:1234/v1", "ftp://127.0.0.1/v1", "http://user:pw@127.0.0.1:1234/v1",
                    "http://127.0.0.1:1234/v1?key=x", "http://127.0.0.1:1234/v1#x", "http://127.0.0.1:1234/v1/v1",
                    "http://127.0.0.1:1234//v1", "http://127.0.0.1:1234/v1/chat/completions",
                    "http://127.0.0.1:1234/%2e%2e/v1", "http://127.0.0.1:1234\\v1", "http://192.168.1.20:1234/v1",
                    "http://0.0.0.0:1234/v1", "https://api.openai.com/v1", "http://localhost.example.com:1234/v1",
                    "http://127.1:1234/v1", "http://[::ffff:127.0.0.1]:1234/v1", "http://127.0.0.1:70000/v1"):
            with self.assertRaises(ProviderError, msg=raw) as caught:
                validate_local_endpoint("openai_compatible", raw)
            self.assertEqual(caught.exception.kind, "configuration")
        # localhost counts only while it resolves to loopback addresses alone.
        with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("192.168.1.9", 0)), (2, 1, 6, "", ("127.0.0.1", 0))]):
            with self.assertRaises(ProviderError) as caught:
                OpenAICompatibleProvider("http://localhost:1234/v1").list_models()
        self.assertIn("non-loopback", str(caught.exception))
        # Registration; the OpenAI cloud provider keeps its fixed endpoint; Ollama keeps LAN endpoints.
        self.assertIn("openai_compatible", providers.PROVIDER_IDS)
        with self.assertRaises(ProviderError):
            providers.get_provider("openai", "http://127.0.0.1:1234/v1")
        self.assertEqual(providers.get_provider("ollama", "http://192.168.1.20:11434/").base_url,
                         "http://192.168.1.20:11434")


class ProviderProtocolTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeServer()
        self.addCleanup(self.fake.close)
        self.provider = OpenAICompatibleProvider(self.fake.url)

    def decide(self, **options):
        return self.provider.decide(ModelRequest(provider="openai_compatible", model="qwen3.8-q5", system="SYS JSON",
                                                 user="CONTEXT", options=options, timeout_seconds=10))

    def test_models_request_usage_and_explicit_response_format(self):
        self.assertEqual(self.provider.list_models(), ["gemma-5-12b", "qwen3.8-q5"])
        self.fake.models = {"models": []}
        with self.assertRaises(ProviderError):
            self.provider.list_models()
        self.fake.responses.append((200, completion(json.dumps(DECISION)), {}))
        response = self.decide(temperature=0.2, top_p=0.9, max_tokens=4096)
        self.assertEqual(response.decision, DECISION)
        self.assertEqual(self.fake.requests[-1]["path"], "/v1/chat/completions")
        self.assertEqual(self.fake.requests[-1]["body"], {
            "model": "qwen3.8-q5", "stream": False, "temperature": 0.2, "top_p": 0.9, "max_tokens": 4096,
            "messages": [{"role": "system", "content": "SYS JSON"}, {"role": "user", "content": "CONTEXT"}]})
        self.assertIsNone(self.fake.requests[-1]["authorization"])
        self.assertEqual(response.info["request"], {"stream": False, "temperature": 0.2, "top_p": 0.9, "max_tokens": 4096})
        # Reported values only; reasoning is a part of the output, never added to it.
        self.assertEqual({k: v for k, v in response.usage().items() if v is not None},
                         {"input_tokens": 120, "output_tokens": 30, "total_tokens": 150, "reasoning_tokens": 12})
        for value, sent in (("json_object", {"type": "json_object"}),
                            ("json_schema", {"type": "json_schema", "json_schema": {
                                "name": "sentinel_decision", "strict": False, "schema": {"type": "object"}}})):
            self.fake.responses.append((200, completion(json.dumps(DECISION)), {}))
            self.decide(response_format=value)
            self.assertEqual(self.fake.requests[-1]["body"]["response_format"], sent)
        # A rejected format ends the run; no second request with another format.
        self.fake.responses.append((400, {"error": "'response_format.type' must be 'json_schema' or 'text'"}, {}))
        count = len(self.fake.requests)
        with self.assertRaises(ProviderError) as caught:
            self.decide(response_format="json_object")
        self.assertEqual((caught.exception.kind, caught.exception.disposition, len(self.fake.requests)),
                         ("invalid_request", "fail", count + 1))
        for bad in ({"top_k": 40}, {"num_ctx": 8192}, {"reasoning_effort": "low"}, {"temperature": 3}, {"top_p": 0},
                    {"max_tokens": 0}, {"response_format": "grammar"}, {"tools": []}, {"stream": True}):
            with self.assertRaises(ProviderError, msg=bad):
                OpenAICompatibleProvider.validate_options(bad)

    def test_reasoning_separation_and_invalid_answers(self):
        for message, thinking in (({"reasoning_content": 'I think {"x": 1}'}, 'I think {"x": 1}'),
                                  ({"reasoning": "plan"}, "plan")):
            self.fake.responses.append((200, completion(json.dumps(DECISION), **message), {}))
            response = self.decide()
            self.assertEqual((response.decision, response.thinking), (DECISION, thinking))
        self.fake.responses.append((200, completion('<think>\n{"bogus": true}\n</think>\n' + json.dumps(DECISION)), {}))
        self.assertEqual((self.decide().decision, self.provider.decide.__self__ is self.provider), (DECISION, True))
        self.fake.responses.append((200, completion("```json\n" + json.dumps(DECISION) + "\n```"), {}))
        self.assertEqual(self.decide().decision, DECISION)
        cases = [(completion(None, reasoning_content=json.dumps(DECISION)), "invalid_response"),
                 (completion("not json"), "invalid_json"), (completion("[1, 2]"), "invalid_json"),
                 (completion('{"a": 1', finish="length"), "incomplete"),
                 (completion("", finish="content_filter"), "refusal"),
                 (completion(None, finish="tool_calls", tool_calls=[{"id": "t"}]), "invalid_response"),
                 ({"choices": []}, "invalid_response"), ("<html>", "invalid_response")]
        for payload, kind in cases:
            self.fake.responses.append((200, payload, {}))
            with self.assertRaises(ProviderError, msg=kind) as caught:
                self.decide()
            self.assertEqual((caught.exception.kind, caught.exception.disposition), (kind, "observe"))
        self.assertEqual(cases[0][0]["usage"]["prompt_tokens"], 120)

    def test_errors_redirects_proxy_and_unreachable_server(self):
        cases = [(401, {"error": {"message": "invalid api key"}}, "authentication", "fail"),
                 (403, {"error": "forbidden"}, "permission", "fail"),
                 (404, {"error": {"message": "Model 'x' not found"}}, "model_unavailable", "fail"),
                 (400, {"error": {"message": "model 'x' is not loaded"}}, "model_unavailable", "fail"),
                 (400, {"error": {"message": "the request exceeds the available context size"}}, "context_overflow", "fail"),
                 (429, {"error": "busy"}, "rate_limit", "retry"),
                 (503, {"error": {"message": "Loading model"}}, "server", "retry"),
                 (307, "", "configuration", "fail")]
        for status, payload, kind, disposition in cases:
            self.fake.responses.append((status, payload, {"Location": "http://example.com/v1/chat/completions"}
                                        if status == 307 else {}))
            with self.assertRaises(ProviderError, msg=status) as caught:
                self.decide()
            self.assertEqual((caught.exception.kind, caught.exception.disposition), (kind, disposition), status)
        # The redirect was not followed: every request reached the local server only.
        self.assertEqual(len(self.fake.requests), len(cases))
        self.fake.responses.append((200, completion(json.dumps(DECISION)), {}))
        dead = "http://127.0.0.1:9"
        with patch.dict(os.environ, {"HTTP_PROXY": dead, "HTTPS_PROXY": dead, "ALL_PROXY": dead, "NO_PROXY": ""}):
            self.assertEqual(self.decide().decision, DECISION)
        self.fake.close()
        with self.assertRaises(ProviderError) as caught:
            self.provider.list_models()
        self.assertEqual((caught.exception.kind, caught.exception.disposition), ("connection", "retry"))
        self.assertIn("not reachable", str(caught.exception))
        self.fake.server = type("Closed", (), {"shutdown": lambda s: None, "server_close": lambda s: None})()


class ApiIntegrationTests(unittest.TestCase):
    def setUp(self):
        path = Path(isolated_data.DATA_DIR) / f".reaper-ai-test-{uuid.uuid4().hex}.sqlite3"
        saved = (api._store, api._runs, api._active, api._procs)
        api._store, api._runs, api._active, api._procs = Store(path), {}, None, {}
        self.addCleanup(lambda: setattr(api, "_store", saved[0]) or setattr(api, "_runs", saved[1])
                        or setattr(api, "_active", saved[2]) or setattr(api, "_procs", saved[3]))
        self.client = TestClient(api.app, base_url="http://127.0.0.1:8000")
        self.a, self.b = FakeServer(), FakeServer()
        self.addCleanup(self.a.close)
        self.addCleanup(self.b.close)

    def info(self):
        return next(item for item in self.client.get("/providers").json()["providers"]
                    if item["provider"] == "openai_compatible")

    def test_settings_models_project_and_local_billing(self):
        info = self.info()
        self.assertEqual((info["label"], info["location"], info["endpoint"], info["endpoint_source"],
                          info["endpoint_editable"], info["billing_label"]),
                         ("OpenAI-compatible Local", "local", "http://127.0.0.1:1234/v1", "default", True,
                          "Local endpoint – external API costs not calculated."))
        url = "/providers/openai_compatible/settings"
        self.assertEqual(self.client.put(url, json={"endpoint": "http://192.168.1.5:1234/v1"}, headers=HEADERS).status_code, 422)
        saved = self.client.put(url, json={"endpoint": self.a.url + "/"}, headers=HEADERS).json()
        self.assertEqual((saved["endpoint"], saved["endpoint_source"]), (self.a.url, "settings"))
        self.assertEqual(self.client.get("/models?provider=openai_compatible").json()["models"], ["gemma-5-12b", "qwen3.8-q5"])
        self.assertEqual(self.client.get("/models?provider=openai_compatible&endpoint=http://10.0.0.2:1234/v1").status_code, 422)
        created = self.client.post("/projects", json={
            "name": "local", "kind": "chat", "provider": "openai_compatible", "model": "qwen3.8-q5",
            "provider_endpoint": self.b.url.replace("/v1", ""),
            "provider_options": {"temperature": 0.1, "max_tokens": 2048, "response_format": "json_schema"}})
        self.assertEqual(created.status_code, 201, created.text)
        project = created.json()
        self.assertEqual((project["provider_endpoint"], project["provider_options"]),
                         (self.b.url, {"temperature": 0.1, "max_tokens": 2048, "response_format": "json_schema"}))
        self.assertEqual(self.client.post("/projects", json={"name": "x", "kind": "chat", "provider": "openai_compatible",
                                                             "provider_options": {"top_k": 40}}).status_code, 422)
        # Another provider's endpoint is never taken over implicitly.
        pid = project["project_id"]
        self.assertEqual(self.client.patch(f"/projects/{pid}", json={"provider": "ollama", "provider_options": {}}).status_code, 422)
        switched = self.client.patch(f"/projects/{pid}", json={"provider": "ollama", "provider_options": {}, "provider_endpoint": ""})
        self.assertEqual((switched.json()["provider"], switched.json()["provider_endpoint"]), ("ollama", None))
        # Local billing: no price, no budget reservation, the shared usage record.
        self.assertEqual(api._billing("openai_compatible", "bearer_token"), "local")
        self.assertNotIn("openai_compatible", api._API_KEY_PROVIDERS)
        self.a.responses.append((200, completion(json.dumps(DECISION)), {}))
        with patch.multiple(engine, PROVIDER="openai_compatible", PROVIDER_ENDPOINT=self.a.url, MODEL="qwen3.8-q5",
                            PROVIDER_AUTH=None), \
                patch.dict(os.environ, {"REAPER_MODEL_OPTIONS": json.dumps({"max_tokens": 512})}):
            self.assertEqual(engine._call_accounting(), {"auth": "none", "billing": "local"})
            self.assertEqual(engine.ask_json("SYS JSON", "CONTEXT"), DECISION)
        self.assertEqual(self.a.requests[-1]["body"]["max_tokens"], 512)

    def test_token_binding_credential_isolation_and_recovery_with_the_original_endpoint(self):
        self.client.put("/providers/openai_compatible/settings", json={"endpoint": self.a.url}, headers=HEADERS)
        project = api.create_project(api.ProjectCreateRequest(
            name="local", kind="chat", model="qwen3.8-q5", provider="openai_compatible",
            provider_options={"temperature": 0.1}))
        envs = []

        class Process:
            pid = 4321

        def popen(*args, **kwargs):
            envs.append(kwargs["env"])
            return Process()

        def reset(run_id):
            api._store.update_run_status(run_id, "interrupted")
            api._runs, api._active = {}, None

        # A local token bound to endpoint A; cloud credentials are present but never used for local endpoints.
        cloud = {"OPENAI_API_KEY": CLOUD, "ANTHROPIC_API_KEY": CLOUD + "x", "OPENAI_COMPATIBLE_API_KEY": TOKEN}
        binding = {"REAPER_OPENAI_COMPATIBLE_TOKEN_ENDPOINT": self.a.url + "/"}
        with patch.dict(providers._credentials, cloud), patch.dict(os.environ, binding), \
                patch.object(providers, "_store_enabled", False), \
                patch.object(api, "_is_windows", return_value=True), patch.object(api.threading, "Thread"), \
                patch.object(api.subprocess, "Popen", side_effect=popen):
            self.assertEqual(self.info()["token_endpoint"], self.a.url)
            run = api.start_run(api.StartRequest(project_id=project["project_id"], task="Inspect"))
            stored = api._store.get_run(run["run_id"])
            self.assertEqual((stored["provider_endpoint"], stored["provider_auth"], stored["model"], stored["model_options"]),
                             (self.a.url, "bearer_token", "qwen3.8-q5", {"temperature": 0.1}))
            self.assertEqual(stored["provider_account"], f"environment:OPENAI_COMPATIBLE_API_KEY@{self.a.url}")
            self.assertEqual(self.a.requests[-1]["authorization"], f"Bearer {TOKEN}")
            env = envs[-1]
            self.assertEqual((env["OPENAI_COMPATIBLE_API_KEY"], env["REAPER_PROVIDER_AUTH"], env["REAPER_PROVIDER_ENDPOINT"]),
                             (TOKEN, "bearer_token", self.a.url))
            self.assertNotIn("OPENAI_API_KEY", env)
            self.assertNotIn("ANTHROPIC_API_KEY", env)
            # The engine sends exactly that token, and only to the run's endpoint.
            self.a.responses.append((200, completion(json.dumps(DECISION)), {}))
            with patch.multiple(engine, PROVIDER="openai_compatible", PROVIDER_ENDPOINT=self.a.url, MODEL="qwen3.8-q5",
                                PROVIDER_AUTH="bearer_token"):
                engine.ask_json("SYS", "CTX")
                self.assertEqual(engine._call_accounting(), {"auth": "bearer_token", "billing": "local"})
            self.assertEqual(self.a.requests[-1]["authorization"], f"Bearer {TOKEN}")
            # A server error that echoes the token is redacted.
            self.a.responses.append((401, {"error": f"bad token {TOKEN}"}, {}))
            with self.assertRaises(ProviderError) as caught:
                provider = OpenAICompatibleProvider(self.a.url)
                provider.pinned_key = TOKEN
                provider.list_models()
            self.assertNotIn(TOKEN, str(caught.exception))

            # Later configuration changes (global endpoint B, project parameters) do not move the run.
            reset(run["run_id"])
            api._store.save_checkpoint(run["run_id"], stage="agent_observe", next_stage="agent_decide",
                                       state={"workspace": run["workspace"], "agent": {"observations": []}},
                                       stage_result={"status": "agent_observed"})
            self.client.put("/providers/openai_compatible/settings", json={"endpoint": self.b.url}, headers=HEADERS)
            api.update_project(project["project_id"], api.ProjectUpdateRequest(provider_options={"temperature": 0.9}))
            api.resume_run(run["run_id"])
            env = envs[-1]
            self.assertEqual((env["REAPER_PROVIDER_ENDPOINT"], env["OPENAI_COMPATIBLE_API_KEY"], env["REAPER_MODEL_OPTIONS"]),
                             (self.a.url, TOKEN, '{"temperature":0.1}'))
            # A new run on endpoint B gets no token: the token is bound to A, not to the active configuration.
            reset(run["run_id"])
            other = api.start_run(api.StartRequest(project_id=project["project_id"], task="Inspect B"))
            self.assertEqual((api._store.get_run(other["run_id"])["provider_auth"], self.b.requests[-1]["authorization"]),
                             (None, None))
            self.assertNotIn("OPENAI_COMPATIBLE_API_KEY", envs[-1])
            reset(other["run_id"])
            # Token now bound elsewhere, model gone, or server down: recovery refused, checkpoint kept, no fallback.
            with patch.dict(os.environ, {"REAPER_OPENAI_COMPATIBLE_TOKEN_ENDPOINT": self.b.url}):
                with self.assertRaises(api.HTTPException) as refused:
                    api.resume_run(run["run_id"])
            self.assertEqual(refused.exception.status_code, 422)
            self.a.models = {"data": [{"id": "gemma-5-12b"}]}
            with self.assertRaises(api.HTTPException) as refused:
                api.resume_run(run["run_id"])
            self.assertIn("no other model", refused.exception.detail)
            self.a.close()
            with self.assertRaises(api.HTTPException) as refused:
                api.resume_run(run["run_id"])
            self.assertEqual(refused.exception.status_code, 503)
            self.a.server = type("Closed", (), {"shutdown": lambda s: None, "server_close": lambda s: None})()
            self.assertIsNotNone(api._store.get_checkpoint(run["run_id"]))
        self.assertEqual(len(envs), 3)
        self.assertNotIn(TOKEN, Path(api._store.path).read_bytes().decode("utf-8", "ignore"))


if __name__ == "__main__":
    unittest.main()
