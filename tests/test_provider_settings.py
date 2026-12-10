# Copyright (c) 2026 Robert Backhaus

"""L05: global provider settings, API keys in the OS credential store, and the shared request guard."""

import isolated_data  # noqa: F401  -- before reaper_ai: isolated REAPER_DATA_DIR and credential target
import os
import sqlite3
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from reaper_ai import api, credential_store, providers

KEY = "sk-ant-stored-dummy-0123456789"
ENV_KEY = "sk-ant-environment-dummy-9876543210"
# What REAPER-AI's own page sends: browsers add Origin and Sec-Fetch-Site, app.js the custom header.
HEADERS = {"X-Reaper-Request": "1", "Origin": "http://127.0.0.1:8000", "Sec-Fetch-Site": "same-origin"}


class ProviderSettingsTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(api.app, base_url="http://127.0.0.1:8000")

    @unittest.skipUnless(credential_store.available(), "Windows Credential Manager only")
    def test_api_key_store_priority_guard_and_no_disclosure(self):
        self.addCleanup(credential_store.delete, "ANTHROPIC_API_KEY")
        url = "/providers/anthropic/credential"
        self.assertEqual(self.client.put(url, json={"api_key": KEY}, headers={
            **HEADERS, "Origin": "http://evil.example"}).status_code, 403)
        invalid = self.client.put(url, json={"api_key": KEY + " x" * 600}, headers=HEADERS)
        self.assertEqual(invalid.status_code, 422)
        self.assertNotIn(KEY, invalid.text)
        self.assertIsNone(credential_store.read("ANTHROPIC_API_KEY"))

        with patch.dict(providers._credentials, {"ANTHROPIC_API_KEY": ENV_KEY}, clear=True):
            saved = self.client.put(url, json={"api_key": f" {KEY} "}, headers=HEADERS)
            self.assertEqual(saved.status_code, 200)
            listed = self.client.get("/providers")
            for text in (saved.text, listed.text):
                self.assertNotIn(KEY, text)
                self.assertNotIn(ENV_KEY, text)
            anthropic = next(item for item in listed.json()["providers"] if item["provider"] == "anthropic")
            self.assertEqual((anthropic["credential"]["source"], anthropic["credential"]["environment"]),
                             ("credential_store", True))
            self.assertEqual(anthropic["endpoint"], "https://api.anthropic.com/v1")
            # The stored key wins over the variable and is the one a new run receives.
            self.assertEqual(providers.credential_environment("anthropic"), {"ANTHROPIC_API_KEY": KEY})
            with self.assertRaises(providers.ProviderError):  # another provider's key is never used
                providers.credential_environment("openai")
            self.assertEqual(providers.redact(f"x {KEY} {ENV_KEY}"), "x [REDACTED] [REDACTED]")
            with sqlite3.connect(api._store.path) as connection:
                self.assertNotIn(KEY.encode(), b"".join(line.encode() for line in connection.iterdump()))
            removed = self.client.delete(url, headers=HEADERS)
            self.assertEqual(removed.json()["credential"]["source"], "environment")
            self.assertEqual(providers.credential_environment("anthropic"), {"ANTHROPIC_API_KEY": ENV_KEY})
        self.assertIsNone(credential_store.read("ANTHROPIC_API_KEY"))
        self.assertEqual(self.client.put("/providers/ollama/credential", json={"api_key": KEY},
                                         headers=HEADERS).status_code, 422)

    def test_global_ollama_endpoint_project_override_and_timeout(self):
        url = "/providers/ollama/settings"
        self.addCleanup(api._store.set_provider_endpoint, "ollama", None)
        with patch.dict(os.environ, {"REAPER_OLLAMA_URL": "http://127.0.0.1:11999"}):
            ollama = lambda: next(item for item in self.client.get("/providers").json()["providers"]
                                  if item["provider"] == "ollama")
            self.assertEqual((ollama()["endpoint"], ollama()["endpoint_source"]), ("http://127.0.0.1:11999", "environment"))
            self.assertEqual(self.client.put(url, json={"endpoint": "http://u:p@gpu-box:11434"},
                                             headers=HEADERS).status_code, 422)
            self.assertEqual(self.client.put("/providers/openai/settings", json={"endpoint": "http://proxy"},
                                             headers=HEADERS).status_code, 422)
            saved = self.client.put(url, json={"endpoint": "http://gpu-box:11434/"}, headers=HEADERS).json()
            self.assertEqual((saved["endpoint"], saved["endpoint_source"]), ("http://gpu-box:11434", "settings"))
            # The global setting is the default; a project's own endpoint still wins.
            self.assertEqual(api._provider_or_422("ollama", None).base_url, "http://gpu-box:11434")
            self.assertEqual(api._provider_or_422("ollama", "http://127.0.0.1:12000").base_url,
                             "http://127.0.0.1:12000")
            project = self.client.post("/projects", json={"name": "chat", "kind": "chat",
                                                          "run_timeout_seconds": 1200}).json()
            self.assertEqual(project["run_timeout_seconds"], 1200)
            patched = self.client.patch(f"/projects/{project['project_id']}", json={"run_timeout_seconds": 90})
            self.assertEqual(patched.json()["run_timeout_seconds"], 90)
            with patch.object(providers.OllamaProvider, "list_models", return_value=["m"]):
                self.assertEqual(self.client.get(f"/models?project_id={project['project_id']}").json()["endpoint"],
                                 "http://gpu-box:11434")
            self.client.put(url, json={"endpoint": ""}, headers=HEADERS)
            self.assertEqual((ollama()["endpoint"], ollama()["endpoint_source"]), ("http://127.0.0.1:11999", "environment"))


    def test_request_guard_covers_every_state_changing_endpoint(self):
        state_changing = [(method, route.path) for route in api.app.routes
                          for method in sorted(getattr(route, "methods", None) or ())
                          if method not in api._SAFE_METHODS]
        self.assertGreater(len(state_changing), 30)
        cross_site = {"Origin": "http://evil.example", "Sec-Fetch-Site": "cross-site"}
        rebinding = TestClient(api.app, base_url="http://attacker.example:8000")
        rebound = {**HEADERS, "Origin": "http://attacker.example:8000"}
        for method, path in state_changing:
            url = path.replace("{", "").replace("}", "")  # the guard runs before any handler
            with self.subTest(method=method, path=path):
                self.assertEqual(self.client.request(method, url, headers=cross_site).status_code, 403)
                self.assertEqual(self.client.request(method, url, headers={"Origin": "null"}).status_code, 403)
                self.assertEqual(self.client.request(method, url, headers={
                    **HEADERS, "X-Reaper-Request": ""}).status_code, 403)
                self.assertEqual(rebinding.request(method, url, headers=rebound).status_code, 400)
        # Reading requests, the page, static files, and SSE need an allowed, unambiguous Host too.
        for path in ("/health", "/providers", "/", "/static/app.js", "/runs/unknown/events"):
            with self.subTest(path=path):
                self.assertEqual(rebinding.get(path).status_code, 400)
                self.assertEqual(self.client.get(path, headers={"Host": "127.0.0.1:x"}).status_code, 400)
        self.assertEqual(rebinding.head("/health").status_code, 400)
        self.assertEqual(rebinding.options("/health").status_code, 400)
        for host in ("localhost:8000", "[::1]:8000", "127.0.0.1"):
            self.assertEqual(self.client.get("/health", headers={"Host": host}).status_code, 200)
        for host in ("user@127.0.0.1", "127.0.0.1, evil.example", "evil.example", ""):
            self.assertEqual(self.client.get("/health", headers={"Host": host}).status_code, 400)
        # REAPER-AI's own page, plain REST/CLI clients, and allow-listed host names still work.
        self.assertEqual(self.client.post("/projects/validate", json={"workspace": ""}, headers=HEADERS).status_code, 422)
        self.assertEqual(self.client.post("/projects/validate", json={"workspace": ""}).status_code, 422)
        with patch.dict(os.environ, {"REAPER_ALLOWED_HOSTS": "Attacker.example"}):
            self.assertEqual(rebinding.post("/projects/validate", json={"workspace": ""},
                                            headers=rebound).status_code, 422)


if __name__ == "__main__":
    unittest.main()
