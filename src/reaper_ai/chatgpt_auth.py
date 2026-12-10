# Copyright (c) 2026 Robert Backhaus

"""Sign in with ChatGPT for open-source, locally run apps (L09), as documented by OpenAI.

Source: https://developers.openai.com/siwc/token-sharing-open-source (sign-in, token reference,
profiles and sessions, errors and recovery) and https://auth.openai.com/.well-known/openid-configuration.

* Dynamic client registration through the authorization request: the first sign-in sends
  ``client_id=dynamic_agent_client`` with ``agent_name_hint``; the callback returns the issued
  ``client_id``, which every later sign-in, refresh and revocation uses.
* A stable ``ext_agent_host_id`` (``urn:uuid:``, generated once per installation) on every
  authorization request.
* Browser sign-in with an HTTP loopback callback ``http://127.0.0.1:<port>/auth/callback`` on its
  own short-lived listener (not the REAPER-AI API), started before the browser opens. ``state``,
  ``nonce`` and PKCE ``S256`` are fresh per attempt.
* The ID token is verified with PyJWT against OpenAI's JWKS (RS256, issuer, audience = issued
  client, expiry, nonce). Plan usage requires the granted scope ``chatgpt.tokens.use.direct``.
* Access tokens last one hour; refresh tokens rotate (``grant_type=refresh_token``). Refreshes are
  serialized across the API and engine processes with a lock file, because a rotated refresh token
  must never be used twice.
* Sign-out revokes the refresh token (``/api/accounts/oauth/revoke``) and removes the local tokens.

Tokens live only in the operating system's credential store (``credential_store.write_bundle``).
The non-secret registration (host ID, issued client ID, account, granted scopes) is kept by the API
in its provider settings. Nothing here logs, returns, or passes a token to another process.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt

from reaper_ai import credential_store
from reaper_ai.persistence import default_database_path

ISSUER = "https://auth.openai.com"
AUTHORIZE_URL = f"{ISSUER}/api/accounts/authorize"
TOKEN_URL = f"{ISSUER}/api/accounts/oauth/token"
REVOKE_URL = f"{ISSUER}/api/accounts/oauth/revoke"
JWKS_URL = f"{ISSUER}/.well-known/jwks.json"
RESOURCE = "https://api.openai.com/v1"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
SCOPES = f"openid profile email offline_access resource.invoke {PLAN_SCOPE}"
REGISTRATION_CLIENT = "dynamic_agent_client"
AGENT_NAME = "REAPER-AI"
CALLBACK_PATH = "/auth/callback"
PREFERRED_PORT = 1455
LOGIN_TIMEOUT_SECONDS = 600
USAGE_URL = "https://chatgpt.com/settings/usage"
SECRET_NAME = "OPENAI_CHATGPT_OAUTH"
# Refresh an access token this long before it expires.
REFRESH_MARGIN_SECONDS = 300
_HTTP_TIMEOUT = 30.0
# Documented refresh errors after which only a new sign-in helps.
_TERMINAL_REFRESH_ERRORS = {"invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired",
                            "refresh_token_invalidated", "refresh_token_reused"}

_lock = threading.Lock()
# Token values this process has handled, so error texts can be redacted (providers.redact).
_seen: set[str] = set()


class ChatGPTAuthError(RuntimeError):
    """Sign-in or token failure. ``kind`` follows ProviderError kinds; ``temporary`` allows a retry."""

    def __init__(self, kind: str, message: str, *, temporary: bool = False, sign_in_required: bool = False):
        super().__init__(message)
        self.kind = kind
        self.temporary = temporary
        self.sign_in_required = sign_in_required


def known_secrets() -> set[str]:
    return set(_seen)


def _remember(tokens: dict) -> dict:
    for key in ("access_token", "refresh_token", "id_token"):
        if isinstance(tokens.get(key), str) and len(tokens[key]) >= 8:
            _seen.add(tokens[key])
    return tokens


def _now() -> float:
    return time.time()


# --- token storage ---------------------------------------------------------------------------

def load_tokens() -> dict | None:
    """The stored token set, or None when signed out (or on a platform without a store)."""
    try:
        raw = credential_store.read_bundle(SECRET_NAME)
    except credential_store.CredentialStoreError as exc:
        raise ChatGPTAuthError("configuration", str(exc)) from exc
    if not raw:
        return None
    try:
        tokens = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(tokens, dict) or not all(isinstance(tokens.get(key), str) and tokens[key]
                                               for key in ("access_token", "refresh_token", "client_id")):
        return None
    return _remember(tokens)


def _save_tokens(tokens: dict) -> None:
    _remember(tokens)
    try:
        credential_store.write_bundle(SECRET_NAME, json.dumps(tokens, separators=(",", ":")))
    except credential_store.CredentialStoreError as exc:
        raise ChatGPTAuthError("configuration", str(exc)) from exc


def clear_tokens() -> bool:
    try:
        return credential_store.delete_bundle(SECRET_NAME)
    except credential_store.CredentialStoreError as exc:
        raise ChatGPTAuthError("configuration", str(exc)) from exc


def granted_scopes(tokens: dict | None) -> list[str]:
    scope = tokens.get("scope") if tokens else None
    return scope.split() if isinstance(scope, str) else []


@contextlib.contextmanager
def _refresh_lock(timeout: float = 30.0):
    """Serialize refreshes within this process and across the API and engine processes."""
    with _lock:
        path = default_database_path().parent / "chatgpt-oauth.lock"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a+b") as handle:
            if os.name == "nt":
                import msvcrt
                deadline = time.monotonic() + timeout
                while True:
                    try:
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        if time.monotonic() > deadline:
                            raise ChatGPTAuthError("server", "ChatGPT token refresh is busy in another process",
                                                   temporary=True) from None
                        time.sleep(0.1)
                try:
                    yield
                finally:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                yield


# --- HTTP to auth.openai.com -----------------------------------------------------------------

def _post_form(url: str, data: dict[str, str]) -> httpx.Response:
    try:
        # No redirects: tokens and codes go only to auth.openai.com.
        with httpx.Client(timeout=_HTTP_TIMEOUT, follow_redirects=False) as client:
            return client.post(url, data=data, headers={"Accept": "application/json"})
    except httpx.HTTPError as exc:
        raise ChatGPTAuthError("connection", f"ChatGPT sign-in service unreachable: {type(exc).__name__}",
                               temporary=True) from exc


def _oauth_error(response: httpx.Response) -> tuple[str, str]:
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    payload = payload if isinstance(payload, dict) else {}
    error = payload.get("error")
    if isinstance(error, dict):
        code = str(error.get("code") or error.get("type") or "")
        message = str(error.get("message") or "")
    else:
        code = str(error or "")
        message = str(payload.get("error_description") or payload.get("detail") or "")
    return code, message[:300]


def _signing_key(token: str) -> Any:
    """The JWKS key for the token's ``kid``, resolved only from OpenAI's configured JWKS URL."""
    return jwt.PyJWKClient(JWKS_URL, timeout=10).get_signing_key_from_jwt(token).key


def validate_id_token(id_token: str, client_id: str, nonce: str | None) -> dict:
    """Verify signature (RS256, OpenAI JWKS), issuer, audience, expiry and, at sign-in, the nonce."""
    try:
        claims = jwt.decode(id_token, _signing_key(id_token), algorithms=["RS256"], audience=client_id,
                            issuer=ISSUER, leeway=5, options={"require": ["exp", "iat", "iss", "aud", "sub"]})
    except (jwt.PyJWTError, ValueError) as exc:
        raise ChatGPTAuthError("authentication", f"ChatGPT ID token rejected: {type(exc).__name__}") from exc
    if nonce is not None and not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
        raise ChatGPTAuthError("authentication", "ChatGPT ID token rejected: nonce mismatch")
    return claims


def _token_set(payload: Any, previous: dict | None, client_id: str) -> dict:
    if not isinstance(payload, dict) or not isinstance(payload.get("access_token"), str):
        raise ChatGPTAuthError("invalid_response", "Invalid ChatGPT token response")
    expires_in = payload.get("expires_in")
    expires_in = expires_in if isinstance(expires_in, (int, float)) and expires_in > 0 else 3600
    previous = previous or {}
    refresh = payload.get("refresh_token") if isinstance(payload.get("refresh_token"), str) else previous.get("refresh_token")
    if not refresh:
        raise ChatGPTAuthError("invalid_response", "ChatGPT token response contains no refresh token")
    scope = payload.get("scope") if isinstance(payload.get("scope"), str) else previous.get("scope", "")
    return {"client_id": client_id, "access_token": payload["access_token"], "refresh_token": refresh,
            "id_token": payload.get("id_token") if isinstance(payload.get("id_token"), str) else previous.get("id_token", ""),
            "expires_at": _now() + float(expires_in), "scope": scope, "sub": previous.get("sub", "")}


# --- access tokens for inference -------------------------------------------------------------

def access_token(*, force_refresh: bool = False, account: str | None = None) -> str:
    """A valid access token for plan-funded inference; refreshed when it is about to expire.

    ``account`` is the ChatGPT account (``sub``) a run was started with: a run never continues on
    another connected account's plan.
    """
    tokens = load_tokens()
    if tokens is None:
        raise ChatGPTAuthError("authentication", "Not signed in with ChatGPT: sign in under Settings > "
                               "Model providers > OpenAI", sign_in_required=True)
    if account and tokens.get("sub") != account:
        raise ChatGPTAuthError("authentication", "The connected ChatGPT account is not the account this run "
                               "started with; sign in with that account again or start a new run")
    if PLAN_SCOPE not in granted_scopes(tokens):
        raise ChatGPTAuthError("permission", "ChatGPT plan usage was not granted for REAPER-AI: sign in again "
                               "and allow ChatGPT plan usage", sign_in_required=True)
    if not force_refresh and float(tokens.get("expires_at") or 0) - _now() > REFRESH_MARGIN_SECONDS:
        return tokens["access_token"]
    with _refresh_lock():
        # Another process may have refreshed while this one waited.
        current = load_tokens()
        if current is None:
            raise ChatGPTAuthError("authentication", "Signed out of ChatGPT", sign_in_required=True)
        if current["access_token"] != tokens["access_token"] or (
                not force_refresh and float(current.get("expires_at") or 0) - _now() > REFRESH_MARGIN_SECONDS):
            return current["access_token"]
        return _refresh(current)["access_token"]


def _refresh(tokens: dict) -> dict:
    response = _post_form(TOKEN_URL, {"grant_type": "refresh_token", "client_id": tokens["client_id"],
                                      "refresh_token": tokens["refresh_token"], "resource": RESOURCE})
    if response.status_code != 200:
        code, message = _oauth_error(response)
        if code in _TERMINAL_REFRESH_ERRORS or response.status_code in (400, 401) and code != "invalid_client":
            clear_tokens()
            raise ChatGPTAuthError("authentication", f"ChatGPT session ended ({code or response.status_code}): "
                                   "sign in again under Settings > Model providers > OpenAI", sign_in_required=True)
        if code == "invalid_client":
            raise ChatGPTAuthError("configuration", "ChatGPT client registration rejected (invalid_client): "
                                   "sign out, choose 'use another account', and sign in again")
        raise ChatGPTAuthError("server", f"ChatGPT token refresh failed with HTTP {response.status_code} "
                               f"{code}: {message}", temporary=True)
    try:
        payload = response.json()
    except ValueError as exc:
        raise ChatGPTAuthError("invalid_response", "Invalid ChatGPT token response") from exc
    updated = _token_set(payload, tokens, tokens["client_id"])
    if isinstance(payload.get("id_token"), str):
        claims = validate_id_token(payload["id_token"], tokens["client_id"], None)
        if tokens.get("sub") and claims.get("sub") != tokens["sub"]:
            raise ChatGPTAuthError("authentication", "ChatGPT refresh returned another account")
    # Access token, expiry, scopes and the rotated refresh token are replaced together.
    _save_tokens(updated)
    return updated


def revoke_and_clear() -> bool | None:
    """Revoke the refresh token and remove the local tokens.

    Returns True when OpenAI confirmed the revocation, False when it could not be confirmed (the
    local tokens are removed anyway), and None when nobody was signed in.
    """
    with _refresh_lock():
        tokens = load_tokens()
        if tokens is None:
            clear_tokens()
            return None
        confirmed = False
        for attempt in range(3):
            try:
                response = _post_form(REVOKE_URL, {"token": tokens["refresh_token"], "token_type_hint": "refresh_token",
                                                   "client_id": tokens["client_id"]})
            except ChatGPTAuthError:
                response = None
            if response is not None and response.status_code == 200:
                confirmed = True
                break
            if response is not None and response.status_code < 500:
                break
            time.sleep(0.5 * (attempt + 1))
        clear_tokens()
        return confirmed


# --- browser sign-in -------------------------------------------------------------------------

def new_host_id() -> str:
    return f"urn:uuid:{uuid.uuid4()}"


def _pkce_challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")


class LoginFlow:
    """One browser sign-in attempt with its own loopback callback listener.

    ``registration`` is the saved non-secret registration (host_id, client_id, sub, email, plan_usage).
    On success ``on_success`` receives the updated registration; the tokens are already stored.
    """

    def __init__(self, registration: dict, on_success: Callable[[dict], None]):
        self.registration = dict(registration)
        if not self.registration.get("host_id"):
            raise ValueError("host_id is required")
        self.on_success = on_success
        self.state_value = secrets.token_urlsafe(32)
        self.nonce = secrets.token_urlsafe(32)
        self.verifier = secrets.token_urlsafe(64)
        self.status = "pending"
        self.error: str | None = None
        self.started = time.monotonic()
        self._done = threading.Event()
        self._server: HTTPServer | None = None
        self.port = 0

    @property
    def redirect_uri(self) -> str:
        return f"http://127.0.0.1:{self.port}{CALLBACK_PATH}"

    def authorization_url(self) -> str:
        client_id = self.registration.get("client_id")
        params = {"response_type": "code", "client_id": client_id or REGISTRATION_CLIENT,
                  "redirect_uri": self.redirect_uri, "scope": SCOPES, "resource": RESOURCE,
                  "state": self.state_value, "nonce": self.nonce, "code_challenge": _pkce_challenge(self.verifier),
                  "code_challenge_method": "S256", "ext_agent_host_id": self.registration["host_id"]}
        if not client_id:
            params["agent_name_hint"] = AGENT_NAME
        elif self.registration.get("email"):
            params["login_hint"] = self.registration["email"]
        if client_id and self.registration.get("plan_usage") is False:
            # Plan usage was declined before: ask for consent again (documented as still supported).
            params["prompt"] = "consent"
        return f"{AUTHORIZE_URL}?{urlencode(params)}"

    def start(self) -> str:
        """Start the listener (before the browser opens) and return the authorization URL."""
        flow = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                status, body = flow.handle_request(self.headers.get("Host", ""), self.path)
                data = body.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):  # the request line contains the authorization code
                pass

        for port in (PREFERRED_PORT, 0):
            try:
                self._server = HTTPServer(("127.0.0.1", port), Handler)
                break
            except OSError:
                continue
        if self._server is None:
            raise ChatGPTAuthError("configuration", "No local port for the ChatGPT sign-in callback")
        self._server.timeout = 0.5
        self.port = self._server.server_address[1]
        threading.Thread(target=self._serve, name="chatgpt-login", daemon=True).start()
        return self.authorization_url()

    def _serve(self) -> None:
        server = self._server
        try:
            while not self._done.is_set():
                if time.monotonic() - self.started > LOGIN_TIMEOUT_SECONDS:
                    self._finish("expired", "Sign-in was not completed within 10 minutes")
                    break
                server.handle_request()
        finally:
            server.server_close()

    def cancel(self) -> None:
        if self.status == "pending":
            self._finish("cancelled", "Sign-in cancelled")

    def _finish(self, status: str, error: str | None = None) -> None:
        self.status, self.error = status, error
        self.verifier = ""
        self._done.set()

    def handle_request(self, host: str, path: str) -> tuple[int, str]:
        """Validate one request to the loopback listener; only the exact callback is processed."""
        if host != f"127.0.0.1:{self.port}":
            return 400, _page("Ungültige Anfrage.")
        parts = urlsplit(path)
        if parts.path != CALLBACK_PATH:
            return 404, _page("Nicht gefunden.")
        if self._done.is_set():
            return 409, _page("Diese Anmeldung ist bereits abgeschlossen. Bitte in REAPER-AI erneut starten.")
        params = {key: values[0] for key, values in parse_qs(parts.query, keep_blank_values=True).items()}
        state = params.get("state", "")
        if not state or not hmac.compare_digest(state, self.state_value):
            # Not this attempt's browser round trip: ignore it and keep waiting for the real callback.
            return 400, _page("Ungültiger oder fehlender state-Parameter. Die Anmeldung wurde nicht übernommen.")
        try:
            self.complete(params)
        except ChatGPTAuthError as exc:
            self._finish("failed", str(exc))
            return 400, _page(f"Anmeldung fehlgeschlagen: {exc}")
        self._finish("succeeded")
        return 200, _page("Anmeldung abgeschlossen. Dieses Fenster kann geschlossen werden; zurück zu REAPER-AI.")

    def complete(self, params: dict[str, str]) -> None:
        """Exchange the code (state already validated), verify the ID token and scopes, store the tokens."""
        if params.get("error"):
            if params["error"] == "access_denied":
                raise ChatGPTAuthError("permission", "Sign-in was declined, or ChatGPT plan usage is not enabled "
                                       "for this account (access_denied)")
            raise ChatGPTAuthError("authentication", f"Sign-in failed ({params['error'][:80]})")
        expected = self.registration.get("client_id")
        returned = params.get("client_id") or ""
        if expected and returned and returned != expected:
            raise ChatGPTAuthError("authentication", "The callback named another client than this sign-in used")
        client_id = expected or returned
        if not client_id:
            raise ChatGPTAuthError("invalid_response", "The callback contained no issued client_id")
        if not params.get("code"):
            raise ChatGPTAuthError("invalid_response", "The callback contained no authorization code")
        response = _post_form(TOKEN_URL, {"grant_type": "authorization_code", "client_id": client_id,
                                          "code": params["code"], "code_verifier": self.verifier,
                                          "redirect_uri": self.redirect_uri, "resource": RESOURCE})
        if response.status_code != 200:
            code, message = _oauth_error(response)
            raise ChatGPTAuthError("authentication", f"Code exchange failed ({code or response.status_code}): "
                                   f"{message} — start the sign-in again")
        try:
            payload = response.json()
        except ValueError as exc:
            raise ChatGPTAuthError("invalid_response", "Invalid ChatGPT token response") from exc
        id_token = payload.get("id_token") if isinstance(payload, dict) else None
        if not isinstance(id_token, str):
            raise ChatGPTAuthError("invalid_response", "ChatGPT token response contains no ID token")
        claims = validate_id_token(id_token, client_id, self.nonce)
        if self.registration.get("sub") and claims["sub"] != self.registration["sub"]:
            raise ChatGPTAuthError("authentication", "Another ChatGPT account signed in than the connected one; "
                                   "use 'Anderes Konto verwenden' to switch accounts")
        tokens = _token_set(payload, None, client_id)
        if not tokens["scope"] and params.get("scope"):
            tokens["scope"] = params["scope"]
        tokens["sub"] = claims["sub"]
        with _refresh_lock():
            _save_tokens(tokens)
        scopes = granted_scopes(tokens)
        profile = {key: claims[key] for key in ("email", "name") if isinstance(claims.get(key), str)}
        self.registration.update(client_id=client_id, sub=claims["sub"], plan_usage=PLAN_SCOPE in scopes,
                                 scopes=scopes, connected_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                 **profile)
        self.on_success(dict(self.registration))


def _page(message: str) -> str:
    text = message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return (f'<!doctype html><html lang="de"><meta charset="utf-8"><title>REAPER-AI · ChatGPT</title>'
            f'<body style="font-family:sans-serif;margin:3em"><p>{text}</p></body></html>')
