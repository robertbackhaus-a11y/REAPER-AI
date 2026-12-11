# Copyright (c) 2026 Robert Backhaus

"""Sign in with ChatGPT (L09) against simulated OpenAI endpoints: no real sign-in, no model request."""

import isolated_data  # noqa: F401  -- before reaper_ai: isolated REAPER_DATA_DIR and credential target
import json
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from reaper_ai import api, chatgpt_auth, credential_store, providers
from reaper_ai.persistence import Store

CLIENT = "oaiapp_test_client"
KEY = "sk-dummy-openai-0123456789"
DECISION = '{"kind":"action","reason":"read","action":{"tool":"read_file","args":{"path":"a.py"}}}'
_PRIVATE = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def id_token(nonce, sub="user-1", aud=CLIENT, **claims):
    now = int(time.time())
    return jwt.encode({"iss": chatgpt_auth.ISSUER, "aud": aud, "sub": sub, "iat": now, "exp": now + 600,
                       "nonce": nonce, "email": "dev@example.com", **claims}, _PRIVATE, algorithm="RS256",
                      headers={"kid": "k1"})


def mock_http(handler, seen):
    """Route every httpx.Client to an in-process stand-in for auth.openai.com / api.openai.com."""
    real_client = httpx.Client

    def factory(*, timeout, follow_redirects):
        seen.append(follow_redirects)
        return real_client(transport=httpx.MockTransport(handler), timeout=timeout, follow_redirects=follow_redirects)
    return patch.object(httpx, "Client", side_effect=factory)


def stored_tokens(expires_in=3600, scope=f"openid email offline_access {chatgpt_auth.PLAN_SCOPE}"):
    tokens = {"client_id": CLIENT, "access_token": "at-" + "a" * 3000, "refresh_token": "rt-old-0123456789",
              "id_token": "", "expires_at": time.time() + expires_in, "scope": scope, "sub": "user-1"}
    chatgpt_auth._save_tokens(tokens)
    return tokens


def sse(*events):
    return "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events)


@unittest.skipUnless(credential_store.available(), "Sign in with ChatGPT needs the Windows Credential Manager")
class ChatGPTAuthTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(chatgpt_auth.clear_tokens)
        patcher = patch.object(chatgpt_auth, "_signing_key", return_value=_PRIVATE.public_key())
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_callback_state_pkce_id_token_and_storage(self):
        saved = []
        flow = chatgpt_auth.LoginFlow({"host_id": "urn:uuid:1234"}, saved.append)
        flow.port = 1455
        query = parse_qs(urlsplit(flow.authorization_url()).query)
        self.assertEqual({key: value[0] for key, value in query.items() if key in (
            "client_id", "agent_name_hint", "ext_agent_host_id", "redirect_uri", "resource", "code_challenge_method")},
            {"client_id": "dynamic_agent_client", "agent_name_hint": "REAPER-AI", "ext_agent_host_id": "urn:uuid:1234",
             "redirect_uri": "http://127.0.0.1:1455/auth/callback", "resource": "https://api.openai.com/v1",
             "code_challenge_method": "S256"})
        self.assertEqual(query["scope"][0].split(), ["openid", "profile", "email", "offline_access", "resource.invoke",
                                                     chatgpt_auth.PLAN_SCOPE])
        self.assertEqual(query["code_challenge"][0], chatgpt_auth._pkce_challenge(flow.verifier))

        exchanges = []
        access = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ1c2VyLTEifQ." + "s" * 3500

        def handler(request):
            exchanges.append(parse_qs(request.content.decode()))
            return httpx.Response(200, json={"access_token": access, "refresh_token": "rt-0123456789",
                                             "id_token": id_token(flow.nonce), "token_type": "Bearer",
                                             "expires_in": 3600, "scope": f"openid email {chatgpt_auth.PLAN_SCOPE}"})

        with mock_http(handler, []):
            # Another host, another path or a wrong state never reach the token endpoint.
            self.assertEqual(flow.handle_request("evil.example:1455", f"/auth/callback?state={flow.state_value}")[0], 400)
            self.assertEqual(flow.handle_request("127.0.0.1:1455", "/other")[0], 404)
            self.assertEqual(flow.handle_request("127.0.0.1:1455", f"/auth/callback?code=c&state=wrong&client_id={CLIENT}")[0], 400)
            self.assertEqual((flow.status, exchanges), ("pending", []))
            status, _ = flow.handle_request("127.0.0.1:1455", f"/auth/callback?code=c1&state={flow.state_value}&client_id={CLIENT}")
        self.assertEqual((status, flow.status), (200, "succeeded"))
        self.assertEqual({key: value[0] for key, value in exchanges[0].items() if key != "code_verifier"},
                         {"grant_type": "authorization_code", "client_id": CLIENT, "code": "c1",
                          "redirect_uri": "http://127.0.0.1:1455/auth/callback", "resource": "https://api.openai.com/v1"})
        self.assertEqual(saved[0]["client_id"], CLIENT)
        self.assertTrue(saved[0]["plan_usage"])
        self.assertEqual(chatgpt_auth.load_tokens()["access_token"], access)  # > one credential blob

        # Redaction of tokens and of JWT-shaped strings in error texts.
        error = providers.ProviderError("openai", "http", f"failed with {access} and token rt-0123456789 eyJa.eyJbbbbbbbbbb.cc")
        self.assertNotIn(access, str(error))
        self.assertNotIn("rt-0123456789", str(error))

        # A replayed callback and a nonce mismatch are rejected.
        self.assertEqual(flow.handle_request("127.0.0.1:1455", f"/auth/callback?code=c1&state={flow.state_value}")[0], 409)
        second = chatgpt_auth.LoginFlow({"host_id": "urn:uuid:1234"}, saved.append)
        second.port = 1455
        with mock_http(lambda request: httpx.Response(200, json={"access_token": "x" * 20, "refresh_token": "y" * 20,
                                                                  "id_token": id_token("other-nonce")}), []):
            second.handle_request("127.0.0.1:1455", f"/auth/callback?code=c2&state={second.state_value}&client_id={CLIENT}")
        self.assertEqual(second.status, "failed")
        self.assertIn("nonce", second.error)

    def test_refresh_rotation_and_terminal_failure(self):
        old = stored_tokens(expires_in=10)
        forms = []

        def handler(request):
            forms.append(parse_qs(request.content.decode()))
            return httpx.Response(200, json={"access_token": "at-new-0123456789", "refresh_token": "rt-new-0123456789",
                                             "expires_in": 3600, "scope": old["scope"]})

        with mock_http(handler, redirects := []):
            self.assertEqual(chatgpt_auth.access_token(), "at-new-0123456789")
            self.assertEqual(chatgpt_auth.access_token(), "at-new-0123456789")  # still valid: no second refresh
        self.assertEqual(len(forms), 1)
        self.assertEqual({key: value[0] for key, value in forms[0].items()},
                         {"grant_type": "refresh_token", "client_id": CLIENT, "refresh_token": "rt-old-0123456789",
                          "resource": "https://api.openai.com/v1"})
        self.assertEqual(chatgpt_auth.load_tokens()["refresh_token"], "rt-new-0123456789")
        self.assertEqual(redirects, [False])

        chatgpt_auth._save_tokens({**chatgpt_auth.load_tokens(), "expires_at": time.time()})
        with mock_http(lambda request: httpx.Response(400, json={"error": "refresh_token_reused"}), []), \
                self.assertRaises(chatgpt_auth.ChatGPTAuthError) as ended:
            chatgpt_auth.access_token()
        self.assertTrue(ended.exception.sign_in_required)
        self.assertIsNone(chatgpt_auth.load_tokens())

    def test_stale_token_parts_removed_without_touching_the_active_generation(self):
        # v1.2.4 (L06): parts left by an interrupted write (never switched to) or an interrupted
        # cleanup (old generation) used to stay in the Credential Manager after token rotation.
        store, name = credential_store, chatgpt_auth.SECRET_NAME
        # Also on failure: no seeded fragment may stay in the Credential Manager (B0).
        self.addCleanup(lambda: store._delete_raw(store.target(name)) or store._remove_stale_parts(name, None))
        stored_tokens()
        for generation, count in (("0dd0000000a1", 1), ("0dd0000000b2", 2)):
            for index in range(1, count + 1):
                store._write_raw(store._part(name, generation, index), name, b"stale-token-fragment")
        unrelated = f"{store.target(name)}/notes"
        store._write_raw(unrelated, name, b"not a bundle part")
        self.addCleanup(store._delete_raw, unrelated)
        self.assertEqual(len(store._stored_parts(name)), 5)

        # Concurrent rotations, serialized by the refresh lock as in production.
        def rotate(number):
            with chatgpt_auth._refresh_lock():
                chatgpt_auth._save_tokens({**chatgpt_auth.load_tokens(), "access_token": f"at-{number}-" + "b" * 3000})
        workers = [threading.Thread(target=rotate, args=(number,)) for number in range(4)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        generation = store._header(name)[0]
        self.assertEqual({part[1] for part in store._stored_parts(name)}, {generation})
        self.assertEqual(len(store._stored_parts(name)), store._header(name)[1])
        self.assertTrue(chatgpt_auth.load_tokens()["access_token"].startswith("at-"))
        self.assertEqual(store._read_raw(unrelated), b"not a bundle part")

        # Sign-out removes every part of every generation, also when the header is already unreadable.
        store._write_raw(store._part(name, "0dd0000000c3", 1), name, b"stale-token-fragment")
        store._write_raw(store.target(name), name, b"corrupt header")
        self.assertIsNone(chatgpt_auth.load_tokens())
        self.assertTrue(chatgpt_auth.clear_tokens())
        self.assertEqual(store._stored_parts(name), [])
        self.assertIsNone(store._read_raw(store.target(name)))

    def test_streamed_decision_parameters_models_and_usage_limit(self):
        stored_tokens()
        bodies, auth_headers = [], []
        reply = {"text": None}

        def handler(request):
            auth_headers.append(request.headers["authorization"])
            if request.url.path == "/v1/models":
                return httpx.Response(200, json={"models": [{"slug": "gpt-plan", "display_name": "A", "visibility": "list"},
                                                            {"slug": "gpt-hidden", "visibility": "hide"}]})
            bodies.append(json.loads(request.content))
            return httpx.Response(200, text=reply["text"], headers={"content-type": "text/event-stream"})

        provider = providers.get_provider("openai", None, "chatgpt")
        request = providers.ModelRequest(provider="openai", model="gpt-plan", system="Answer in JSON", user="ctx",
                                         options={"reasoning_effort": "low"})
        usage = {"input_tokens": 50, "output_tokens": 7, "output_tokens_details": {"reasoning_tokens": 3}}
        with patch.dict(providers._credentials, {"OPENAI_API_KEY": KEY}), mock_http(handler, []):
            self.assertEqual(provider.list_models(), ["gpt-plan"])
            reply["text"] = sse({"type": "response.output_text.delta", "delta": DECISION[:30]},
                                {"type": "response.output_text.delta", "delta": DECISION[30:]},
                                {"type": "response.completed", "response": {"status": "completed", "usage": usage}})
            response = provider.decide(request)
            # A stream that stops before response.completed never yields a decision, even with complete JSON.
            reply["text"] = sse({"type": "response.output_text.delta", "delta": DECISION})
            with self.assertRaises(providers.ProviderError) as cut:
                provider.decide(request)
            reply["text"] = sse({"type": "response.failed", "response": {"status": "failed", "error": {
                "code": "subscription_sharing_usage_limit_exceeded", "message": "limit"}}})
            with self.assertRaises(providers.ProviderError) as limit:
                provider.decide(request)
            reply["text"] = sse({"type": "response.incomplete", "response": {"incomplete_details": {"reason": "max_output_tokens"}}})
            with self.assertRaises(providers.ProviderError) as incomplete:
                provider.decide(request)
        self.assertEqual(response.decision, json.loads(DECISION))
        self.assertEqual((response.input_tokens, response.output_tokens, response.reasoning_tokens), (50, 7, 3))
        self.assertEqual(response.info["billing"], "chatgpt_plan")
        self.assertEqual(bodies[0], {"model": "gpt-plan", "input": [{"role": "developer", "content": "Answer in JSON"},
                                                                    {"role": "user", "content": "ctx"}],
                                     "store": False, "stream": True, "reasoning": {"effort": "low"}})
        self.assertEqual((cut.exception.kind, cut.exception.disposition), ("connection", "retry"))
        self.assertEqual((limit.exception.kind, limit.exception.disposition), ("quota", "fail"))
        self.assertIn("does not switch to API-key billing", str(limit.exception))
        self.assertEqual(incomplete.exception.kind, "incomplete")
        # Only the OAuth token was ever sent, never the configured API key (no fallback).
        self.assertTrue(all(KEY not in header and header.startswith("Bearer at-") for header in auth_headers))
        with self.assertRaises(providers.ProviderError):
            providers.OpenAIProvider.validate_options({"temperature": 0.2}, "chatgpt")
        self.assertEqual(providers.OpenAIProvider.validate_options({"max_output_tokens": None}, "chatgpt"), {})

    def test_auth_method_per_run_recovery_and_no_api_key_fallback(self):
        path = Path(isolated_data.DATA_DIR) / f".reaper-ai-test-{uuid.uuid4().hex}.sqlite3"
        saved = (api._store, api._runs, api._active, api._procs)
        api._store, api._runs, api._active, api._procs = Store(path), {}, None, {}
        self.addCleanup(lambda: setattr(api, "_store", saved[0]) or setattr(api, "_runs", saved[1])
                        or setattr(api, "_active", saved[2]) or setattr(api, "_procs", saved[3]))
        tokens = stored_tokens()
        project = api.create_project(api.ProjectCreateRequest(
            name="Plan", workspace=isolated_data.DATA_DIR, model="gpt-plan", provider="openai", provider_auth="chatgpt",
            provider_options={"reasoning_effort": "low"}))
        self.assertEqual(project["provider_auth"], "chatgpt")
        with self.assertRaises(api.HTTPException):
            api.update_project(project["project_id"], api.ProjectUpdateRequest(provider_options={"temperature": 0.1}))
        envs = []

        class Process:
            pid = 4321

        def fake_popen(*args, **kwargs):
            envs.append(kwargs["env"])
            return Process()

        with patch.dict(providers._credentials, {"OPENAI_API_KEY": KEY}), \
                patch.object(api, "_is_windows", return_value=True), \
                patch.object(api, "_installed_models", return_value=["gpt-plan", "gpt-a"]), \
                patch.object(api, "_refresh_index"), \
                patch.object(api.subprocess, "Popen", side_effect=fake_popen), patch.object(api.threading, "Thread"):
            run = api.start_run(api.StartRequest(project_id=project["project_id"], task="Inspect"))
            self.assertEqual(api._store.get_run(run["run_id"])["provider_auth"], "chatgpt")
            api._store.update_run_status(run["run_id"], "interrupted")
            api._runs, api._active = {}, None
            api._store.save_checkpoint(run["run_id"], stage="agent_observe", next_stage="agent_decide",
                                       state={"workspace": run["workspace"], "agent": {"observations": []}},
                                       stage_result={"status": "agent_observed"})
            # The project switches to API billing; recovery still uses the run's ChatGPT configuration.
            api.update_project(project["project_id"], api.ProjectUpdateRequest(provider_auth="api_key", model="gpt-a"))
            api.resume_run(run["run_id"])
            api._store.update_run_status(run["run_id"], "interrupted")
            api._runs, api._active = {}, None
            # Another ChatGPT account is connected now: the run never continues on its plan.
            chatgpt_auth._save_tokens({**tokens, "sub": "user-2"})
            with self.assertRaises(api.HTTPException) as other_account:
                api.resume_run(run["run_id"])
            self.assertIn("another ChatGPT account", other_account.exception.detail)
            with self.assertRaises(chatgpt_auth.ChatGPTAuthError):
                chatgpt_auth.access_token(account="user-1")
            # Signed out: no silent switch to the configured API key.
            chatgpt_auth.clear_tokens()
            with self.assertRaises(api.HTTPException) as signed_out:
                api.resume_run(run["run_id"])
            api.update_project(project["project_id"], api.ProjectUpdateRequest(provider_auth="chatgpt", model="gpt-plan"))
            with self.assertRaises(api.HTTPException) as no_start:
                api.start_run(api.StartRequest(project_id=project["project_id"], task="Again"))
            # Historical OpenAI runs without a recorded method keep API-key authentication.
            api._store.create_run({"run_id": "legacy", "workspace": isolated_data.DATA_DIR, "model": "gpt-a",
                                   "task": "t", "status": "completed", "started_at": "2026-01-01T00:00:00Z",
                                   "provider": "openai", "provider_endpoint": "https://api.openai.com/v1"})
            self.assertEqual(api._store.get_run("legacy")["provider_auth"], "api_key")
        self.assertEqual((signed_out.exception.status_code, no_start.exception.status_code), (422, 422))
        self.assertIn("no automatic switch to an API key", no_start.exception.detail)
        self.assertEqual(len(envs), 2)
        for env in envs:
            self.assertEqual((env["REAPER_PROVIDER"], env["REAPER_PROVIDER_AUTH"], env["REAPER_PROVIDER_ACCOUNT"],
                              env["REAPER_MODEL"]), ("openai", "chatgpt", "user-1", "gpt-plan"))
            self.assertNotIn("OPENAI_API_KEY", env)
            self.assertFalse(any(tokens["access_token"] in value or tokens["refresh_token"] in value
                                 for value in env.values()))
        database = b"".join(Path(str(path) + suffix).read_bytes() for suffix in ("", "-wal") if Path(str(path) + suffix).exists())
        for secret in (tokens["access_token"][:40], tokens["refresh_token"]):
            self.assertNotIn(secret.encode(), database)
        for suffix in ("", "-shm", "-wal"):
            Path(str(path) + suffix).unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
