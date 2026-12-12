# Copyright (c) 2026 Robert Backhaus

"""Provider-neutral model communication for Sentinel's JSON decisions.

Sentinel builds one ``ModelRequest`` per decision and receives one
``ModelResponse``. A provider translates that contract into its own wire
protocol and maps transport and protocol failures onto ``ProviderError``.
Ollama is the default provider; OpenAI (Responses API), Anthropic (Messages API), and local
OpenAI-compatible servers (Chat Completions, L15) are selected explicitly.

Provider credentials come from two sources (L05): a key the user saved through the GUI in the
operating system's credential store (``credential_store``; Windows Credential Manager), which
takes precedence, and the official environment variables (``CREDENTIAL_ENV_VARS``) as fallback.
Only the API process reads the store (``enable_credential_store()``), at every use, so a saved
or removed key applies to the next run, model list, or recovery without a restart.
``take_credentials()`` moves the variables out of the process environment of the API and the
engine, so shell, Git, MCP and other child processes do not inherit them; only the provider that
a run uses receives its own credential (``credential_environment()``), resolved once at run start.
This prevents unintended inheritance, not access by tools that run with the user's rights.
"""

import ipaddress
import json
import os
import re
import socket
import time
from urllib.parse import urlsplit
from dataclasses import dataclass, field
from typing import Any

import httpx

from reaper_ai import __version__ as _version
from reaper_ai import chatgpt_auth, credential_store

DEFAULT_PROVIDER = "ollama"
MAX_REPLY_CHARS = 80_000
# Official API-key variables of the cloud providers (OpenAI: L03; Anthropic: L04) and the optional key of a
# local OpenAI-compatible server (L15).
CREDENTIAL_ENV_VARS = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_COMPATIBLE_API_KEY")
_credentials: dict[str, str] = {}
# Only the API process reads the OS credential store; the engine gets its one key from the API.
_store_enabled = False
_REDACTED = "[REDACTED]"
_SECRET_PATTERNS = (
    re.compile(r"(?i)\b(authorization|proxy-authorization|x-api-key|api[-_]?key)(\s*[:=]\s*)(bearer\s+)?[^\s,;'\"]+"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://)[^/\s@]+@"),
    # JSON Web Tokens (L09: ChatGPT access and ID tokens) wherever they appear.
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*"),
)


def take_credentials() -> None:
    """Move provider credentials from the process environment into this module.

    Called once at the start of the API and the engine. Child processes started
    afterwards (supervisor, shell, Git, MCP stdio servers) no longer inherit them.
    """
    for name in CREDENTIAL_ENV_VARS:
        value = os.environ.pop(name, None)
        if value:
            _credentials[name] = value


def enable_credential_store() -> None:
    """Let this process read keys saved in the OS credential store (the API, not the engine)."""
    global _store_enabled
    _store_enabled = credential_store.available()


def _environment_credential(name: str) -> str | None:
    return _credentials.get(name) or os.environ.get(name) or None


def _stored_credential(name: str) -> str | None:
    if not _store_enabled:
        return None
    try:
        return credential_store.read(name)
    except credential_store.CredentialStoreError as exc:
        raise ProviderError("credentials", "configuration", str(exc), disposition="fail") from exc


def credential(name: str) -> str | None:
    """The key a new run uses: the credential store first, then the environment variable."""
    return _stored_credential(name) or _environment_credential(name)


def credential_status(name: str) -> dict[str, Any]:
    """Where a key is configured, never the key itself."""
    try:
        stored, store_error = _stored_credential(name) is not None, None
    except ProviderError as exc:
        stored, store_error = False, str(exc)
    environment = _environment_credential(name) is not None
    source = "credential_store" if stored else "environment" if environment else None
    return {"env_var": name, "configured": source is not None, "source": source, "stored": stored,
            "environment": environment, "store_error": store_error}


def credential_environment(provider_id: str, auth: str | None = None) -> dict[str, str]:
    """The only credential a run's engine process receives: the one its provider needs.

    Sign in with ChatGPT passes no credential through the environment: the engine reads (and
    refreshes) its OAuth tokens in the credential store itself, and never receives an API key,
    so a plan-funded run cannot fall back to API billing.
    """
    if provider_id == OpenAIProvider.provider_id and validate_auth(provider_id, auth) == "chatgpt":
        return {}
    if provider_id == OpenAICompatibleProvider.provider_id and validate_auth(provider_id, auth) is None:
        # L15: a local server without authentication receives no token. Whether a configured token
        # belongs to the run's endpoint is decided by the API (endpoint binding), never here.
        return {}
    cls = _PROVIDERS.get(provider_id)
    name = cls.credential_env if cls is not None else None
    if name is None:
        return {}
    value = credential(name)
    if value is None:
        raise ProviderError(provider_id, "configuration", missing_credential_message(name))
    return {name: value}


def missing_credential_message(name: str) -> str:
    where = "save an API key under Settings > Model providers or " if _store_enabled else ""
    return f"Credential not configured: {where}set {name}"


def redact(text: str) -> str:
    """Remove credential values, authorization headers and URL user information from text."""
    for name in CREDENTIAL_ENV_VARS:
        try:
            stored = credential_store.read(name) if _store_enabled else None
        except credential_store.CredentialStoreError:
            stored = None
        for value in (stored, _environment_credential(name)):
            if value and len(value) >= 8:
                text = text.replace(value, _REDACTED)
    for value in chatgpt_auth.known_secrets():
        text = text.replace(value, _REDACTED)
    text = _SECRET_PATTERNS[0].sub(lambda m: m.group(1) + m.group(2) + _REDACTED, text)
    text = _SECRET_PATTERNS[1].sub("Bearer " + _REDACTED, text)
    text = _SECRET_PATTERNS[3].sub(_REDACTED, text)
    return _SECRET_PATTERNS[2].sub(lambda m: m.group(1) + _REDACTED + "@", text)


def validate_endpoint(provider_id: str, endpoint: str | None) -> str | None:
    """Accept an optional http(s) base URL without user information, query, or fragment.

    Local OpenAI-compatible servers (L15) use the stricter loopback-only ``validate_local_endpoint``.
    """
    if provider_id == OpenAICompatibleProvider.provider_id:
        return validate_local_endpoint(provider_id, endpoint.strip() if endpoint and endpoint.strip() else None)
    if endpoint is None or not endpoint.strip():
        return None
    value = endpoint.strip().rstrip("/")
    try:
        parts = urlsplit(value)
        port_ok = parts.port is None or parts.port > 0
    except ValueError:
        port_ok = False
        parts = None
    if (parts is None or not port_ok or parts.scheme not in {"http", "https"} or not parts.hostname
            or parts.username is not None or parts.password is not None or parts.query or parts.fragment):
        raise ProviderError(provider_id, "configuration",
                            "Provider endpoint must be an http(s) URL without credentials, query, or fragment")
    return value


@dataclass(frozen=True)
class ModelRequest:
    """One structured decision request."""

    provider: str
    model: str
    system: str
    user: str
    options: dict[str, Any] = field(default_factory=dict)
    timeout_seconds: float = 300.0
    remaining_seconds: float | None = None

    def effective_timeout(self) -> float:
        """Never wait longer than the provider timeout or the remaining run budget."""
        if self.remaining_seconds is None:
            return self.timeout_seconds
        return max(0.1, min(self.timeout_seconds, self.remaining_seconds))


@dataclass(frozen=True)
class ModelResponse:
    """One parsed JSON decision with the usage and model information the provider reported."""

    provider: str
    model: str
    decision: dict[str, Any]
    input_tokens: int | None = None
    output_tokens: int | None = None
    thinking: str = ""
    info: dict[str, Any] = field(default_factory=dict)
    # Reported parts of input_tokens and output_tokens (USAGE_PART_KEYS); never added to the totals.
    cached_input_tokens: int | None = None
    reasoning_tokens: int | None = None
    cache_creation_input_tokens: int | None = None
    cache_read_input_tokens: int | None = None
    # L14: the cache writes by lifetime (Anthropic 5 minutes / 1 hour, OpenAI 30 minutes / 12 hours).
    cache_creation_short_input_tokens: int | None = None
    cache_creation_long_input_tokens: int | None = None
    # The provider's own total (OpenAI ``total_tokens``); otherwise derived in ``normalize_usage``.
    total_tokens: int | None = None

    def usage(self) -> dict[str, int | None]:
        return normalize_usage({key: getattr(self, key) for key in USAGE_KEYS})


# Provider-reported parts of the input and output totals, kept separately and never added to them:
# OpenAI ``cached_input_tokens`` (cached_tokens), Anthropic ``cache_read_input_tokens``, cache writes
# ``cache_creation_input_tokens`` (Anthropic cache_creation_input_tokens, OpenAI cache_write_tokens) with
# their split by lifetime (``cache_creation_short_input_tokens``: Anthropic 5 minutes, OpenAI 30 minutes;
# ``cache_creation_long_input_tokens``: Anthropic 1 hour, OpenAI 12 hours; priced differently, L14), and
# ``reasoning_tokens`` (OpenAI reasoning_tokens, Anthropic thinking_tokens; part of the output).
USAGE_PART_KEYS = ("cached_input_tokens", "reasoning_tokens", "cache_creation_input_tokens",
                   "cache_read_input_tokens", "cache_creation_short_input_tokens",
                   "cache_creation_long_input_tokens")
# L08: the unified usage record of one provider call. ``None`` always means "not reported", never zero.
USAGE_KEYS = ("input_tokens", "output_tokens", "total_tokens", *USAGE_PART_KEYS)


def normalize_usage(usage: dict[str, Any] | None) -> dict[str, int | None]:
    """One provider call's usage in the unified form (L08); unreported values stay ``None``.

    ``input_tokens`` is the total input and ``output_tokens`` the total output for every provider
    (the providers' ``_usage`` already apply their own semantics). ``total_tokens`` is the provider's
    reported total or, only when both are reported, their exact sum; it is never estimated. The part
    keys are contained in the totals and are never added to them.
    """
    usage = usage if isinstance(usage, dict) else {}
    result = {key: _token_count(usage.get(key)) for key in USAGE_KEYS}
    if result["total_tokens"] is None and result["input_tokens"] is not None and result["output_tokens"] is not None:
        result["total_tokens"] = result["input_tokens"] + result["output_tokens"]
    return result


# L11: the one provider-independent error classification. Each provider maps its HTTP status codes and
# documented error codes onto these kinds; the provider's own code is kept in ``ProviderError.code``.
ERROR_KINDS = {
    "authentication": "Authentication failed (key or sign-in rejected)",
    "permission": "Missing permission for the account, organization, or model",
    "configuration": "Invalid provider configuration (missing credential, parameter, endpoint)",
    "model_unavailable": "Model not available",
    "invalid_request": "Request rejected by the provider",
    "context_overflow": "Input exceeds the model's context window",
    "rate_limit": "Rate limit (temporary)",
    "quota": "Quota, usage limit, or billing limit reached",
    "connection": "Network or connection failure",
    "timeout": "Timeout",
    "server": "Temporary provider failure or overload",
    "invalid_response": "Invalid provider response",
    "invalid_json": "Model answer is not a valid JSON decision",
    "incomplete": "Model answer incomplete",
    "refusal": "Model refused",
    "other": "Other provider failure",
}


class ProviderError(RuntimeError):
    """A failed model call.

    ``kind`` is one of ``ERROR_KINDS``; ``code`` is the provider's own error code or type, if it
    reported one. ``disposition`` tells the engine what to do: ``observe`` (default, the previous
    behavior: an invalid decision the next decision sees), ``retry`` (temporary: bounded retries within
    the run budget, never on another provider, model, account, or authentication), or ``fail`` (end the run).
    """

    def __init__(self, provider: str, kind: str, message: str, status_code: int | None = None,
                 disposition: str = "observe", retry_after: float | None = None, code: str | None = None):
        # Provider messages reach events, decision prompts, logs, SQLite and API responses.
        super().__init__(redact(message))
        self.provider = provider
        self.kind = kind if kind in ERROR_KINDS else "other"
        self.status_code = status_code
        self.disposition = disposition
        self.retry_after = retry_after
        self.code = redact(str(code))[:100] if code else None
        # Separate thinking text the provider returned before the decision proved invalid.
        self.thinking = ""
        # Token usage the provider reported for a call that still failed (e.g. an incomplete response).
        self.usage: dict[str, int | None] | None = None
        # v1.2.4 Phase C: the provider answered with a complete error response that refuses the request for
        # billing reasons (no credit, spend or usage limit reached), so no paid inference took place and the
        # call's cost reservation may be released. Never set for timeouts, network errors, interrupted
        # requests, or any other status.
        self.rejected_before_inference = False

    def details(self) -> dict[str, Any]:
        """The redacted, persistable description of the failure (events, results, provider_calls)."""
        details = {"provider": self.provider, "kind": self.kind, "code": self.code, "status_code": self.status_code,
                   "disposition": self.disposition, "message": str(self)[:500]}
        if self.rejected_before_inference:
            details["rejected_before_inference"] = True
        return details


class ProviderTimeout(ProviderError):
    """The model call did not finish within the effective timeout."""

    def __init__(self, provider: str, message: str):
        super().__init__(provider, "timeout", message)


def parse_decision(provider: str, raw: Any) -> dict[str, Any]:
    """Apply the provider-independent JSON decision contract to the model text."""
    if not isinstance(raw, str):
        raise ProviderError(provider, "invalid_response", "Model response contained no text content")
    if len(raw) > MAX_REPLY_CHARS:
        raise ProviderError(provider, "invalid_response", "Model output exceeds 80,000 characters")
    try:
        result = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ProviderError(provider, "invalid_json", f"Model answer is not valid JSON: {exc}") from exc
    if not isinstance(result, dict):
        raise ProviderError(provider, "invalid_json", "Model response must be a JSON object")
    return result


def _strip_code_fence(text: str) -> str:
    """Without a JSON format constraint, accept one Markdown code fence around the whole answer."""
    stripped = text.strip()
    match = re.fullmatch(r"```[A-Za-z]*\n(.*)\n```", stripped, flags=re.DOTALL)
    return match.group(1) if match else text


def _token_count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


class OllamaProvider:
    """Ollama ``/api/chat`` with JSON format and thinking disabled."""

    provider_id = "ollama"
    label = "Ollama"
    location = "local"
    auth = "none"
    # Environment variable holding the provider credential; Ollama needs none.
    credential_env: str | None = None
    thinking_source = "message.thinking"
    # The ``think`` value sent with every chat request (v1.2.7: also recorded in qualification fingerprints).
    think = False
    # Provider-dependent decision parameters and their defaults (project decision options).
    default_options: dict[str, Any] = {"temperature": 0.0, "top_p": 0.9, "top_k": 40, "num_ctx": 16_384}
    # Value ranges of these parameters (pydantic Field bounds); the API request models and the qualification
    # suite's preflight both use them, so there is exactly one rule set.
    option_limits: dict[str, dict[str, float]] = {"temperature": {"ge": 0.0, "le": 2.0}, "top_p": {"gt": 0.0, "le": 1.0},
                                                  "top_k": {"ge": 1, "le": 500}, "num_ctx": {"ge": 1_024, "le": 131_072}}

    def __init__(self, base_url: str | None = None):
        configured = os.environ.get("REAPER_OLLAMA_URL", "") if base_url is None else base_url
        self.base_url = configured.strip().rstrip("/") or "http://127.0.0.1:11434"

    @property
    def chat_url(self) -> str:
        return f"{self.base_url}/api/chat"

    @classmethod
    def validate_options(cls, options: Any) -> dict[str, Any]:
        """Ollama keeps its parameters in the project columns, not in ``provider_options``."""
        if options:
            raise ProviderError(cls.provider_id, "configuration",
                                "Ollama takes no provider_options; use temperature, top_p, top_k, num_ctx "
                                "(send provider_options {} when switching a project to Ollama)")
        return {}

    @classmethod
    def check_option_ranges(cls, options: dict[str, Any]) -> None:
        """Reject a decision parameter outside ``option_limits`` (no correction), naming the parameter."""
        words = {"ge": "at least", "gt": "greater than", "le": "at most"}
        for key, value in options.items():
            limits = cls.option_limits.get(key)
            if not limits:
                continue
            inside = all({"ge": lambda v, b: v >= b, "gt": lambda v, b: v > b, "le": lambda v, b: v <= b}[op](value, bound)
                         for op, bound in limits.items())
            if not inside:
                rule = " and ".join(f"{words[op]} {bound:g}" for op, bound in limits.items())
                raise ProviderError(cls.provider_id, "configuration", f"Ollama parameter {key}={value!r} is out of range "
                                                                      f"(must be {rule})")

    def model_options(self, configured: Any) -> dict[str, Any]:
        """Keep the known Ollama parameters, falling back to the legacy defaults."""
        options = dict(self.default_options)
        if isinstance(configured, dict):
            for key in options:
                if key in configured:
                    options[key] = configured[key]
        return options

    def _error(self, exc: Exception, action: str) -> ProviderError:
        if isinstance(exc, httpx.TimeoutException):
            return ProviderTimeout(self.provider_id, f"Ollama {action} timed out: {exc}")
        if isinstance(exc, httpx.HTTPStatusError):
            status = exc.response.status_code
            try:
                detail = exc.response.json().get("error")
            except (ValueError, AttributeError):
                detail = None
            message = detail if isinstance(detail, str) and detail else exc.response.text[:500]
            # Ollama reports no error codes; the status and its error text decide. Unlisted failures keep the
            # previous behavior (an observation the next decision sees).
            kind, disposition = {401: ("authentication", "fail"), 403: ("permission", "fail"),
                                 429: ("rate_limit", "retry"), 502: ("server", "retry"),
                                 503: ("server", "retry"), 504: ("server", "retry")}.get(status, ("other", "observe"))
            if status == 404 and "not found" in message.lower():
                kind, disposition = "model_unavailable", "fail"
            elif status >= 500 and kind == "other":
                kind = "server"
            return ProviderError(self.provider_id, kind, f"Ollama {action} failed with HTTP {status}: {message}",
                                 status_code=status, disposition=disposition,
                                 retry_after=_retry_after(exc.response))
        if isinstance(exc, httpx.HTTPError):
            # Ollama not reachable: bounded retries with backoff, then the run ends.
            return ProviderError(self.provider_id, "connection", f"Ollama {action} failed: {exc}", disposition="retry")
        return ProviderError(self.provider_id, "invalid_response", f"Invalid Ollama {action} response: {exc}")

    def list_models(self, timeout: float = 5.0) -> list[str]:
        """Return the names of the models installed on the Ollama server."""
        try:
            response = httpx.get(f"{self.base_url}/api/tags", timeout=timeout)
            response.raise_for_status()
            models = response.json().get("models", [])
            if not isinstance(models, list):
                raise ValueError("models is not a list")
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            raise self._error(exc, "models request") from exc
        names = [item["name"] for item in models if isinstance(item, dict) and isinstance(item.get("name"), str)]
        return sorted(set(names), key=str.casefold)

    def decide(self, request: ModelRequest) -> ModelResponse:
        try:
            with httpx.Client(timeout=request.effective_timeout()) as client:
                body = {
                    "model": request.model,
                    "messages": [
                        {"role": "system", "content": request.system},
                        {"role": "user", "content": request.user},
                    ],
                    "format": "json", "stream": False, "think": self.think,
                    "options": self.model_options(request.options),
                }
                response = client.post(self.chat_url, json=body)
                response.raise_for_status()
                payload = response.json()
            message = payload["message"]
            raw = message["content"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise self._error(exc, "chat request") from exc
        thinking = message.get("thinking") if isinstance(message, dict) else None
        thinking = thinking if isinstance(thinking, str) else ""
        try:
            decision = parse_decision(self.provider_id, raw)
        except ProviderError as exc:
            exc.thinking = thinking
            raise
        info = {key: payload[key] for key in ("model", "done_reason", "total_duration", "load_duration",
                                              "prompt_eval_duration", "eval_duration") if key in payload}
        # v1.2.5 request evidence: the non-confidential parameters actually sent (no messages, no credentials).
        info["request"] = {key: body[key] for key in ("format", "stream", "think", "options")}
        return ModelResponse(
            provider=self.provider_id, model=request.model, decision=decision,
            input_tokens=_token_count(payload.get("prompt_eval_count")),
            output_tokens=_token_count(payload.get("eval_count")),
            thinking=thinking,
            info=info,
        )


def _retry_after(response: httpx.Response) -> float | None:
    try:
        value = float(response.headers.get("retry-after", ""))
    except ValueError:
        return None
    return value if value >= 0 else None


_CREDIT_TOO_LOW = re.compile(r"(?i)\byour credit balance is too low\b")
_ORGANIZATION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")


class _CloudProvider:
    """Shared transport of the cloud providers: one official endpoint, its own credential, no redirects.

    The provider never retries itself; temporary failures carry ``disposition="retry"`` for the engine.
    """

    provider_id = ""
    label = ""
    location = "cloud"
    auth = "api_key"
    credential_env = ""
    official_endpoint = ""
    # Documented response headers naming the organization that owns the API key and, where the
    # provider reports one, the workspace the key resolved to (v1.2.4, L12).
    organization_header = ""
    workspace_header = ""

    def __init__(self, base_url: str | None = None):
        if base_url is not None and base_url.rstrip("/") != self.official_endpoint:
            raise ProviderError(self.provider_id, "configuration",
                                f"{self.label} credentials are sent only to {self.official_endpoint}; "
                                f"other or {self.label}-compatible endpoints are not supported", disposition="fail")
        self.base_url = self.official_endpoint
        # The organization (and workspace) the last successful response named; account references,
        # not credentials.
        self.organization: str | None = None
        self.workspace: str | None = None
        # A key read once by the caller: the identity check and the run's engine then use the same
        # credential, even if the stored key is changed in between (v1.2.4, L12).
        self.pinned_key: str | None = None

    @property
    def account_reference(self) -> str | None:
        """The confirmed account of the key: ``<organization>`` or ``<organization>/<workspace>``.

        None when a documented identity header is missing: an unconfirmed identity is never
        recorded as if it were confirmed.
        """
        if not self.organization or (self.workspace_header and not self.workspace):
            return None
        return f"{self.organization}/{self.workspace}" if self.workspace_header else self.organization

    def _key(self) -> str:
        key = self.pinned_key or credential(self.credential_env)
        if key is None:
            raise ProviderError(self.provider_id, "configuration", missing_credential_message(self.credential_env),
                                disposition="fail")
        return key

    def _headers(self) -> dict[str, str]:
        raise NotImplementedError

    def _http_error(self, response: httpx.Response, action: str) -> ProviderError:
        raise NotImplementedError

    def _send(self, method: str, path: str, timeout: float, action: str, body: dict | None = None,
              params: dict | None = None) -> dict:
        try:
            # Never follow redirects: the credential must not reach another host.
            with httpx.Client(timeout=timeout, follow_redirects=False) as client:
                response = client.request(method, f"{self.base_url}{path}", headers=self._headers(), json=body,
                                          params=params)
        except httpx.TimeoutException as exc:
            raise ProviderTimeout(self.provider_id, f"{self.label} {action} timed out: {exc}") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(self.provider_id, "connection", f"{self.label} {action} failed: {exc}",
                                disposition="retry") from exc
        if not response.is_success:
            raise self._http_error(response, action)
        identity = []
        for header in (self.organization_header, self.workspace_header):
            value = response.headers.get(header, "").strip() if header else ""
            identity.append(value if _ORGANIZATION_ID.fullmatch(value) else None)
        self.organization, self.workspace = identity
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderError(self.provider_id, "invalid_response",
                                f"Invalid {self.label} {action} response: {exc}") from exc
        if not isinstance(payload, dict):
            raise ProviderError(self.provider_id, "invalid_response", f"Invalid {self.label} {action} response")
        return payload


class OpenAIProvider(_CloudProvider):
    """OpenAI Responses API (``POST /v1/responses``) without provider-side storage.

    Two authentication methods (L09), one provider:

    * ``api_key`` (default; historical runs): an OpenAI API key, billed through the API. JSON mode
      (``text.format = json_object``): the Sentinel decision contract carries free-form tool
      arguments, which a strict Structured Outputs schema cannot express (every object needs fixed
      properties and ``additionalProperties: false``).
    * ``chatgpt``: Sign in with ChatGPT, funded by the user's ChatGPT plan. The documented preview
      requirements apply: ``store: false``, ``stream: true``, the full context in ``input``, no
      ``previous_response_id``, and none of the unsupported fields (``max_output_tokens``,
      ``temperature``, ``top_p`` …). JSON mode is not documented for this route, so the request has
      no ``text.format``; Sentinel's JSON contract in the developer message and the local
      validation (``parse_decision``) decide. A decision counts only after ``response.completed``.

    Both use the same official endpoint; neither ever falls back to the other.
    """

    provider_id = "openai"
    label = "OpenAI"
    credential_env = "OPENAI_API_KEY"
    # Credentials go only to this official endpoint; local OpenAI-compatible servers are the separate
    # provider openai_compatible (L15). This provider never accepts another endpoint.
    official_endpoint = "https://api.openai.com/v1"
    # "The organization associated with the request" (API reference, debugging requests).
    organization_header = "openai-organization"
    thinking_source = "separate thinking text (reasoning content is not requested)"
    auth_methods = ("api_key", "chatgpt")
    # Billing of each authentication method; plan usage is never priced as API usage.
    billing_by_auth = {"api_key": "api", "chatgpt": "chatgpt_plan"}
    # Documented reasoning.effort values; which ones a model accepts is checked by the API itself.
    reasoning_efforts = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
    # Parameters per authentication method; the ChatGPT preview rejects the sampling and length fields.
    options_by_auth = {"api_key": ("max_output_tokens", "reasoning_effort", "temperature", "top_p"),
                       "chatgpt": ("reasoning_effort",)}
    # No defaults: an unset parameter is omitted and the model's own default applies.
    default_options: dict[str, Any] = {}
    _QUOTA_CODES = {"insufficient_quota", "credit_balance_exhausted", "organization_spend_limit_exceeded",
                    "project_spend_limit_exceeded", "api_key_spend_limit_exceeded",
                    "organization_usage_limit_exceeded"}
    # Documented errors of ChatGPT plan usage (errors-and-recovery) -> kind, disposition.
    _CHATGPT_CODES = {
        "subscription_sharing_user_not_eligible": ("permission", "fail"),
        "subscription_sharing_usage_limit_exceeded": ("quota", "fail"),
        "subscription_sharing_usage_unavailable": ("server", "retry"),
        "subscription_sharing_unsupported_capability": ("invalid_request", "fail"),
        "subscription_sharing_route_not_supported": ("invalid_request", "fail"),
        "subscription_sharing_invalid_user": ("authentication", "fail"),
        "chatpass_v2_scope_not_authorized": ("permission", "fail"),
        "chatpass_v2_invalid_authorization_context": ("permission", "fail"),
        "subscription_sharing_user_unavailable": ("server", "retry"),
    }

    def __init__(self, base_url: str | None = None, auth: str | None = None, account: str | None = None):
        super().__init__(base_url)
        self.auth_method = validate_auth(self.provider_id, auth)
        # The ChatGPT account (ID-token ``sub``) a run is bound to; None outside runs (model lists).
        self.account = account if self.auth_method == "chatgpt" else None

    @property
    def billing(self) -> str:
        return self.billing_by_auth[self.auth_method]

    @classmethod
    def validate_options(cls, options: Any, auth: str | None = None) -> dict[str, Any]:
        """Accept only the documented, supported parameters of the authentication method."""
        auth = validate_auth(cls.provider_id, auth)
        if not isinstance(options, dict):
            raise ProviderError(cls.provider_id, "configuration", "OpenAI parameters must be an object")
        allowed = cls.options_by_auth[auth]
        unknown = sorted(key for key in set(options) - set(allowed) if auth == "api_key" or options[key] is not None)
        if unknown:
            where = "with Sign in with ChatGPT (preview) " if auth == "chatgpt" else ""
            raise ProviderError(cls.provider_id, "configuration",
                                f"Unsupported OpenAI parameters {where}: {', '.join(unknown)} "
                                f"(supported: {', '.join(allowed)})".replace(" :", ":"))
        result: dict[str, Any] = {}
        for key, value in options.items():
            if value is None:
                continue
            number = isinstance(value, (int, float)) and not isinstance(value, bool)
            if key == "max_output_tokens" and not (isinstance(value, int) and not isinstance(value, bool) and value >= 16):
                raise ProviderError(cls.provider_id, "configuration", "max_output_tokens must be an integer >= 16")
            if key == "reasoning_effort" and auth == "chatgpt":
                # The account's model list reports each model's levels (e.g. "ultra"); the API checks them.
                if not (isinstance(value, str) and re.fullmatch(r"[a-z]{1,20}", value)):
                    raise ProviderError(cls.provider_id, "configuration",
                                        "reasoning_effort must be a level reported for the ChatGPT model")
            elif key == "reasoning_effort" and value not in cls.reasoning_efforts:
                raise ProviderError(cls.provider_id, "configuration",
                                    f"reasoning_effort must be one of {', '.join(cls.reasoning_efforts)}")
            if key == "temperature" and not (number and 0 <= value <= 2):
                raise ProviderError(cls.provider_id, "configuration", "temperature must be between 0 and 2")
            if key == "top_p" and not (number and 0 <= value <= 1):
                raise ProviderError(cls.provider_id, "configuration", "top_p must be between 0 and 1")
            result[key] = value
        return result

    def model_options(self, configured: Any) -> dict[str, Any]:
        """Project (``provider_options``) or run snapshot -> the parameters this run sends."""
        if isinstance(configured, dict) and isinstance(configured.get("provider_options"), dict):
            configured = configured["provider_options"]
        return self.validate_options(configured if isinstance(configured, dict) else {}, self.auth_method)

    def _access_token(self, force: bool = False) -> str:
        try:
            return chatgpt_auth.access_token(force_refresh=force, account=self.account)
        except chatgpt_auth.ChatGPTAuthError as exc:
            raise ProviderError(self.provider_id, exc.kind, f"ChatGPT: {exc}",
                                disposition="retry" if exc.temporary else "fail", code="chatgpt_sign_in") from exc

    def _headers(self) -> dict[str, str]:
        token = self._access_token() if self.auth_method == "chatgpt" else self._key()
        return {"Authorization": f"Bearer {token}", "User-Agent": f"reaper-ai/{_version}"}

    def _http_error(self, response: httpx.Response, action: str) -> ProviderError:
        status = response.status_code
        try:
            payload = response.json()
        except ValueError:
            payload = None
        error = payload.get("error") if isinstance(payload, dict) else None
        error = error if isinstance(error, dict) else {}
        # The ChatGPT route answers admission failures with {"detail": "..."} (diagnostic text only).
        detail_text = payload.get("detail") if isinstance(payload, dict) and isinstance(payload.get("detail"), str) else None
        message = error.get("message") if isinstance(error.get("message"), str) else detail_text or response.text[:500]
        code = str(error.get("code") or "")
        error_type = str(error.get("type") or "")
        detail = f"OpenAI {action} failed with HTTP {status}" + (f" ({code or error_type})" if code or error_type else "")
        detail += f": {message}"
        if error.get("param"):
            detail += f" (param {str(error['param'])[:100]})"
        context = code == "context_length_exceeded" or ("context" in message.lower() and "length" in message.lower())
        if code in self._CHATGPT_CODES:
            kind, disposition = self._CHATGPT_CODES[code]
            detail += self._chatgpt_hint(kind)
        elif status == 401:
            kind, disposition = "authentication", "fail"
            if self.auth_method == "chatgpt":
                detail += " – ChatGPT sign-in not accepted; sign in again under Settings > Model providers > OpenAI"
        elif status == 403:
            kind, disposition = "permission", "fail"
        elif status == 404 or code == "model_not_found":
            kind, disposition = "model_unavailable", "fail"
            if self.auth_method == "chatgpt":
                detail += " – reload the model list of the signed-in ChatGPT account"
        elif status in (400, 413, 422) and context:
            kind, disposition = "context_overflow", "fail"
        elif status in (400, 422):
            kind, disposition = "invalid_request", "fail"
        elif status == 429 and (code in self._QUOTA_CODES or error_type in self._QUOTA_CODES):
            kind, disposition = "quota", "fail"
        elif status == 429:
            kind, disposition = "rate_limit", "retry"
        elif status in (408, 409) or status >= 500:
            kind, disposition = "server", "retry"
        else:
            kind, disposition = "other", "fail"
        error = ProviderError(self.provider_id, kind, detail, status_code=status, disposition=disposition,
                              retry_after=_retry_after(response), code=code or error_type or None)
        # Documented billing refusals (429 credit_balance_exhausted, spend and usage limits): the request was
        # not admitted, so no inference ran (v1.2.4 Phase C). Plan-usage limits of ChatGPT are not API billing.
        error.rejected_before_inference = kind == "quota" and status == 429 and self.auth_method == "api_key"
        return error

    @staticmethod
    def _chatgpt_hint(kind: str) -> str:
        if kind == "quota":
            return (f" – ChatGPT usage limit reached; review it at {chatgpt_auth.USAGE_URL}. "
                    "REAPER-AI does not switch to API-key billing.")
        if kind == "permission":
            return " – ChatGPT plan usage is not available for this account, workspace, or region."
        if kind == "authentication":
            return " – sign in with ChatGPT again under Settings > Model providers > OpenAI."
        return ""

    def list_models(self, timeout: float = 10.0) -> list[str]:
        """Model IDs of the authentication method (``GET /v1/models``); the list carries no capabilities.

        With an API key: the ``data`` list of the API. With ChatGPT: the account's ``models`` list,
        documented with ``slug`` and ``visibility``; only ``visibility == "list"`` entries are offered.
        """
        payload = self._send("GET", "/models", timeout, "models request")
        if self.auth_method == "chatgpt":
            models = payload.get("models")
            if not isinstance(models, list):
                raise ProviderError(self.provider_id, "invalid_response",
                                    "Invalid ChatGPT models response: no models list")
            slugs = [item["slug"] for item in models if isinstance(item, dict) and isinstance(item.get("slug"), str)
                     and item.get("visibility") == "list"]
            # The response also reports each model's reasoning levels (``supported_reasoning_levels``,
            # ``default_reasoning_level``; not part of the documented fields). They are copied only as
            # reported, so the GUI offers exactly these; the API still decides.
            self.capabilities = {}
            for item in models:
                if not (isinstance(item, dict) and item.get("slug") in slugs):
                    continue
                levels = item.get("supported_reasoning_levels")
                efforts = [level["effort"] for level in levels if isinstance(level, dict)
                           and isinstance(level.get("effort"), str)] if isinstance(levels, list) else []
                caps: dict[str, Any] = {"reasoning_effort": efforts} if efforts else {}
                if isinstance(item.get("default_reasoning_level"), str):
                    caps["default_reasoning_effort"] = item["default_reasoning_level"]
                if caps:
                    self.capabilities[item["slug"]] = caps
            return sorted(set(slugs), key=str.casefold)
        data = payload.get("data")
        if not isinstance(data, list):
            raise ProviderError(self.provider_id, "invalid_response", "Invalid OpenAI models response: no data list")
        ids = [item["id"] for item in data if isinstance(item, dict) and isinstance(item.get("id"), str)]
        return sorted(set(ids), key=str.casefold)

    @staticmethod
    def _usage(payload: dict) -> dict[str, int | None]:
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        input_details = usage.get("input_tokens_details") if isinstance(usage.get("input_tokens_details"), dict) else {}
        output_details = usage.get("output_tokens_details") if isinstance(usage.get("output_tokens_details"), dict) else {}
        writes = (input_details.get("cache_write_tokens_details")
                  if isinstance(input_details.get("cache_write_tokens_details"), dict) else {})
        # input_tokens contains cached_tokens (billed reads) and cache_write_tokens (GPT-5.6 and later; split
        # into ttl_30m_tokens and ttl_12h_tokens); output_tokens contains reasoning_tokens (L14 pre-check).
        return {"input_tokens": _token_count(usage.get("input_tokens")),
                "output_tokens": _token_count(usage.get("output_tokens")),
                "total_tokens": _token_count(usage.get("total_tokens")),
                "cached_input_tokens": _token_count(input_details.get("cached_tokens")),
                "cache_creation_input_tokens": _token_count(input_details.get("cache_write_tokens")),
                "cache_creation_short_input_tokens": _token_count(writes.get("ttl_30m_tokens")),
                "cache_creation_long_input_tokens": _token_count(writes.get("ttl_12h_tokens")),
                "reasoning_tokens": _token_count(output_details.get("reasoning_tokens"))}

    def request_body(self, request: ModelRequest) -> dict[str, Any]:
        try:
            options = self.validate_options(request.options, self.auth_method)
        except ProviderError as exc:
            exc.disposition = "fail"
            raise
        body: dict[str, Any] = {
            "model": request.model,
            # Sentinel's system prompt (with "JSON", which JSON mode requires) and the full decision context.
            "input": [{"role": "developer", "content": request.system},
                      {"role": "user", "content": request.user}],
            # No provider-side response storage and no conversation state: every call is self-contained.
            "store": False,
        }
        if self.auth_method == "chatgpt":
            body["stream"] = True
        else:
            body["text"] = {"format": {"type": "json_object"}}
            for key in ("max_output_tokens", "temperature", "top_p"):
                if key in options:
                    body[key] = options[key]
        if "reasoning_effort" in options:
            body["reasoning"] = {"effort": options["reasoning_effort"]}
        return body

    @staticmethod
    def _output(payload: dict) -> tuple[list[str], list[str]]:
        texts, refusals = [], []
        for item in payload.get("output") or []:
            if not isinstance(item, dict) or item.get("type") != "message":
                continue
            for part in item.get("content") or []:
                if isinstance(part, dict) and part.get("type") == "output_text" and isinstance(part.get("text"), str):
                    texts.append(part["text"])
                elif isinstance(part, dict) and part.get("type") == "refusal":
                    refusals.append(str(part.get("refusal", "")))
        return texts, refusals

    def _failure(self, kind: str, message: str, usage: dict | None, disposition: str = "observe",
                 code: str | None = None) -> ProviderError:
        error = ProviderError(self.provider_id, kind, message, disposition=disposition, code=code)
        error.usage = usage
        return error

    def _failed_response(self, error: Any, usage: dict | None) -> ProviderError:
        """``status: failed`` (non-streaming), ``response.failed`` or an ``error`` event."""
        error = error if isinstance(error, dict) else {}
        code = str(error.get("code") or "")
        kind, disposition = {"rate_limit_exceeded": ("rate_limit", "retry"), "server_error": ("server", "retry"),
                             "insufficient_quota": ("quota", "fail"),
                             **self._CHATGPT_CODES}.get(code, ("other", "fail"))
        message = f"OpenAI response failed ({code or 'unknown'}): {error.get('message', '')}"
        if code in self._CHATGPT_CODES:
            message += self._chatgpt_hint(kind)
        return self._failure(kind, message, usage, disposition, code or None)

    def _incomplete(self, payload: dict, usage: dict | None) -> ProviderError:
        details = payload.get("incomplete_details") if isinstance(payload.get("incomplete_details"), dict) else {}
        reason = str(details.get("reason") or "unknown")
        return self._failure("refusal" if reason == "content_filter" else "incomplete",
                             f"OpenAI response incomplete: {reason}", usage, code=reason)

    def _decision(self, request: ModelRequest, payload: dict, usage: dict, text: str) -> ModelResponse:
        texts, refusals = self._output(payload)
        text = "".join(texts) if texts else text
        if refusals and not text:
            raise self._failure("refusal", f"OpenAI model refused: {' '.join(refusals)[:500]}", usage)
        raw = (_strip_code_fence(text) if self.auth_method == "chatgpt" else text) if text else None
        try:
            decision = parse_decision(self.provider_id, raw)
        except ProviderError as exc:
            exc.usage = usage
            raise
        info = {key: payload[key] for key in ("model", "status") if key in payload}
        info["billing"] = self.billing
        return ModelResponse(provider=self.provider_id, model=request.model, decision=decision, info=info, **usage)

    def decide(self, request: ModelRequest) -> ModelResponse:
        if self.auth_method == "chatgpt":
            return self._decide_stream(request)
        payload = self._send("POST", "/responses", request.effective_timeout(), "responses request",
                             self.request_body(request))
        usage = self._usage(payload)
        status = payload.get("status")
        if status == "failed":
            raise self._failed_response(payload.get("error"), usage)
        if status == "incomplete":
            raise self._incomplete(payload, usage)
        return self._decision(request, payload, usage, "")

    def _decide_stream(self, request: ModelRequest) -> ModelResponse:
        """One streamed Responses call (ChatGPT plan); valid only after ``response.completed``."""
        body = self.request_body(request)
        deadline = time.monotonic() + request.effective_timeout()
        refreshed = False
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ProviderTimeout(self.provider_id, "OpenAI responses stream timed out")
            headers = {"Authorization": f"Bearer {self._access_token(force=refreshed)}",
                       "User-Agent": f"reaper-ai/{_version}", "Accept": "text/event-stream"}
            try:
                # Never follow redirects: the token must not reach another host.
                with httpx.Client(timeout=remaining, follow_redirects=False) as client:
                    with client.stream("POST", f"{self.base_url}/responses", headers=headers, json=body) as response:
                        if response.status_code == 401 and not refreshed:
                            # One forced token refresh, then the same request once more.
                            refreshed = True
                            continue
                        if not response.is_success:
                            response.read()
                            raise self._http_error(response, "responses request")
                        return self._read_stream(request, response, deadline)
            except httpx.TimeoutException as exc:
                raise ProviderTimeout(self.provider_id, f"OpenAI responses stream timed out: {exc}") from exc
            except httpx.HTTPError as exc:
                raise ProviderError(self.provider_id, "connection",
                                    f"OpenAI responses stream interrupted: {type(exc).__name__}",
                                    disposition="retry") from exc

    @staticmethod
    def _events(response: httpx.Response, deadline: float):
        """Server-sent events -> the JSON text of each ``data`` field."""
        data: list[str] = []
        for line in response.iter_lines():
            if time.monotonic() > deadline:
                raise ProviderTimeout(OpenAIProvider.provider_id, "OpenAI responses stream timed out")
            if not line:
                if data:
                    yield "\n".join(data)
                    data = []
            elif line.startswith("data:"):
                data.append(line[5:][1:] if line[5:6] == " " else line[5:])
        if data:
            yield "\n".join(data)

    def _read_stream(self, request: ModelRequest, response: httpx.Response, deadline: float) -> ModelResponse:
        deltas: list[str] = []
        for raw in self._events(response, deadline):
            if raw == "[DONE]":
                continue
            try:
                event = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ProviderError(self.provider_id, "invalid_response", f"Invalid stream event: {exc}") from exc
            kind = event.get("type") if isinstance(event, dict) else None
            payload = event.get("response") if isinstance(event, dict) and isinstance(event.get("response"), dict) else {}
            if kind == "response.output_text.delta" and isinstance(event.get("delta"), str):
                deltas.append(event["delta"])
            elif kind == "response.completed":
                return self._decision(request, payload, self._usage(payload), "".join(deltas))
            elif kind == "response.failed":
                raise self._failed_response(payload.get("error"), self._usage(payload))
            elif kind == "response.incomplete":
                raise self._incomplete(payload, self._usage(payload))
            elif kind == "error":
                raise self._failed_response(event.get("error") if isinstance(event.get("error"), dict) else event, None)
        # Interrupted: a partial answer is never a decision.
        raise ProviderError(self.provider_id, "connection", "OpenAI responses stream ended without response.completed",
                            disposition="retry")


class AnthropicProvider(_CloudProvider):
    """Anthropic Messages API (``POST /v1/messages``, API version 2026-10-21) without provider-side state.

    Structured outputs (``output_config.format``) require ``additionalProperties: false`` and fixed
    keys on every object, so they cannot express Sentinel's free-form ``action.args`` or the optional,
    mode-dependent decision fields. The provider therefore sends Sentinel's JSON-only contract unchanged
    in ``system`` and validates the text answer with the shared ``parse_decision()``. Thinking blocks are
    read separately from the text blocks that carry the decision; no tools are declared.
    """

    provider_id = "anthropic"
    label = "Anthropic"
    credential_env = "ANTHROPIC_API_KEY"
    # Credentials go only to this official endpoint.
    official_endpoint = "https://api.anthropic.com/v1"
    # The organization that owns the API key (API overview, response headers).
    organization_header = "anthropic-organization-id"
    # "The ID of the workspace that the request's credential resolved to" (present also for the
    # default workspace). OpenAI documents no project response header, so OpenAI binds the
    # organization only.
    workspace_header = "anthropic-workspace-id"
    api_version = "2026-10-21"
    thinking_source = "thinking text (set thinking adaptive with thinking_display summarized to receive it)"
    efforts = ("low", "medium", "high", "xhigh", "max")
    thinking_types = ("adaptive", "disabled", "between_tools")
    thinking_displays = ("summarized", "omitted")
    # max_tokens is required by the API; the default is recorded with the run (thinking counts toward it).
    default_max_tokens = 16_000
    default_options: dict[str, Any] = {"max_tokens": default_max_tokens}
    _QUOTA_CODES = {"enforced_spend_limit_reached", "contract_spend_limit_reached",
                    "linked_organization_spend_limit_reached", "linked_organization_billing_unavailable"}
    _SUPPORTED = "max_tokens, effort, thinking, thinking_display"

    @classmethod
    def validate_options(cls, options: Any) -> dict[str, Any]:
        """Accept only the documented Messages API parameters this provider sends; reject everything else."""
        if not isinstance(options, dict):
            raise ProviderError(cls.provider_id, "configuration", "Anthropic parameters must be an object")
        removed = sorted(set(options) & {"temperature", "top_p", "top_k"})
        if removed:
            raise ProviderError(cls.provider_id, "configuration",
                                f"Unsupported Anthropic parameters: {', '.join(removed)} (removed in API version "
                                f"{cls.api_version}; supported: {cls._SUPPORTED})")
        unknown = sorted(set(options) - {"max_tokens", "effort", "thinking", "thinking_display"})
        if unknown:
            raise ProviderError(cls.provider_id, "configuration",
                                f"Unsupported Anthropic parameters: {', '.join(unknown)} (supported: {cls._SUPPORTED})")
        result = {key: value for key, value in options.items() if value is not None}
        max_tokens = result.get("max_tokens")
        if max_tokens is not None and not (isinstance(max_tokens, int) and not isinstance(max_tokens, bool)
                                           and max_tokens >= 1):
            raise ProviderError(cls.provider_id, "configuration", "max_tokens must be an integer >= 1")
        for key, allowed in (("effort", cls.efforts), ("thinking", cls.thinking_types),
                             ("thinking_display", cls.thinking_displays)):
            if key in result and result[key] not in allowed:
                raise ProviderError(cls.provider_id, "configuration", f"{key} must be one of {', '.join(allowed)}")
        # Documented incompatible combinations; model-specific limits are reported by the API itself.
        if "thinking_display" in result and result.get("thinking") != "adaptive":
            raise ProviderError(cls.provider_id, "configuration", "thinking_display requires thinking adaptive")
        if result.get("thinking") == "between_tools" and result.get("effort") in ("xhigh", "max"):
            raise ProviderError(cls.provider_id, "configuration",
                                "thinking between_tools accepts effort high or below")
        return result

    def model_options(self, configured: Any) -> dict[str, Any]:
        """Project (``provider_options``) or run snapshot -> the parameters this run sends."""
        if isinstance(configured, dict) and isinstance(configured.get("provider_options"), dict):
            configured = configured["provider_options"]
        options = self.validate_options(configured if isinstance(configured, dict) else {})
        return {**self.default_options, **options}

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._key()}", "anthropic-version": self.api_version,
                "User-Agent": f"reaper-ai/{_version}"}

    def _http_error(self, response: httpx.Response, action: str) -> ProviderError:
        status = response.status_code
        try:
            payload = response.json()
        except ValueError:
            payload = None
        error = payload.get("error") if isinstance(payload, dict) else None
        error = error if isinstance(error, dict) else {}
        message = error.get("message") if isinstance(error.get("message"), str) else response.text[:500]
        error_type = str(error.get("type") or "")
        details = error.get("details") if isinstance(error.get("details"), dict) else {}
        code = str(details.get("error_code") or "")
        detail = f"Anthropic {action} failed with HTTP {status}" + (f" ({code or error_type})" if code or error_type else "")
        detail += f": {message}"
        request_id = payload.get("request_id") if isinstance(payload, dict) else None
        request_id = request_id or response.headers.get("request-id")
        if isinstance(request_id, str) and request_id:
            detail += f" (request_id {request_id})"
        # Observed in Phase B (run 400ee6b1dd7f): HTTP 400 invalid_request_error "Your credit balance is too low
        # to access the Anthropic API." The Errors page does not document this case, so only this exact wording
        # counts as a credit refusal; every other 400 stays invalid_request (v1.2.4 Phase C).
        credit = status == 400 and error_type == "invalid_request_error" and _CREDIT_TOO_LOW.search(message)
        if status == 401:
            kind, disposition = "authentication", "fail"
        elif status == 402 or code in self._QUOTA_CODES or credit:
            kind, disposition = "quota", "fail"
        elif status == 403 or code == "organization_on_hold":
            kind, disposition = "permission", "fail"
        elif status == 404:
            kind, disposition = "model_unavailable", "fail"
        elif status == 400 and "prompt is too long" in message.lower():
            # The only documented signal for an input beyond the context window.
            kind, disposition = "context_overflow", "fail"
        elif status in (400, 413, 422):
            kind, disposition = "invalid_request", "fail"
        elif status == 429:
            kind, disposition = "rate_limit", "retry"
        elif status == 529 or error_type == "overloaded_error" or status in (408, 409) or status >= 500:
            # Overload (529, overloaded_error) is a temporary provider failure; its code stays in ``code``.
            kind, disposition = "server", "retry"
        else:
            kind, disposition = "other", "fail"
        if disposition == "retry" and response.headers.get("x-should-retry", "").lower() == "false":
            disposition = "fail"
        error = ProviderError(self.provider_id, kind, detail, status_code=status, disposition=disposition,
                              retry_after=_retry_after(response), code=code or ("credit_balance_too_low" if credit
                                                                                  else error_type) or None)
        # Billing refusals (402 billing_error, documented spend-limit codes, the observed credit-balance 400):
        # the request was not admitted, so no inference ran (v1.2.4 Phase C).
        error.rejected_before_inference = kind == "quota"
        return error

    def list_models(self, timeout: float = 10.0) -> list[str]:
        """Model IDs the key can use (``GET /v1/models``, active and deprecated models, all pages).

        The reported limits and thinking/effort capabilities are kept in ``capabilities`` for the GUI.
        """
        ids: list[str] = []
        self.capabilities: dict[str, dict[str, Any]] = {}
        params: dict[str, Any] = {"limit": 1000}
        for _ in range(20):
            payload = self._send("GET", "/models", timeout, "models request", params=params)
            data = payload.get("data")
            if not isinstance(data, list):
                raise ProviderError(self.provider_id, "invalid_response",
                                    "Invalid Anthropic models response: no data list")
            for item in data:
                if isinstance(item, dict) and isinstance(item.get("id"), str):
                    ids.append(item["id"])
                    self.capabilities[item["id"]] = self._capabilities(item)
            last_id = payload.get("last_id")
            if payload.get("has_more") is not True or not isinstance(last_id, str) or not last_id:
                break
            params = {"limit": 1000, "after_id": last_id}
        return sorted(set(ids), key=str.casefold)

    @classmethod
    def _capabilities(cls, model: dict) -> dict[str, Any]:
        """The model's reported output limit and which thinking types and effort levels it supports.

        Only explicit ``supported`` booleans are copied; an absent entry means unknown, not unsupported.
        """
        caps = model.get("capabilities") if isinstance(model.get("capabilities"), dict) else {}

        def flags(node: Any, names: tuple[str, ...]) -> dict[str, bool]:
            node = node if isinstance(node, dict) else {}
            return {name: node[name]["supported"] for name in names
                    if isinstance(node.get(name), dict) and isinstance(node[name].get("supported"), bool)}

        thinking = caps.get("thinking") if isinstance(caps.get("thinking"), dict) else {}
        result: dict[str, Any] = {"thinking": flags(thinking.get("types"), cls.thinking_types),
                                  "effort": flags(caps.get("effort"), cls.efforts)}
        for key in ("max_tokens", "max_input_tokens"):
            if _token_count(model.get(key)):
                result[key] = model[key]
        for key, node in (("thinking_supported", thinking), ("effort_supported", caps.get("effort"))):
            if isinstance(node, dict) and isinstance(node.get("supported"), bool):
                result[key] = node["supported"]
        return result

    @staticmethod
    def _usage(payload: dict) -> dict[str, int | None]:
        """Anthropic's ``input_tokens`` excludes cache writes and reads; the total input is their sum.

        The cache fields are kept as reported parts of that total and are not equated with OpenAI's
        ``cached_tokens``; ``thinking_tokens`` is documented as part of ``output_tokens``.
        """
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        details = usage.get("output_tokens_details") if isinstance(usage.get("output_tokens_details"), dict) else {}
        uncached = _token_count(usage.get("input_tokens"))
        creation = _token_count(usage.get("cache_creation_input_tokens"))
        read = _token_count(usage.get("cache_read_input_tokens"))
        # cache_creation_input_tokens is the sum of cache_creation.ephemeral_5m/1h_input_tokens (L14 pricing).
        lifetimes = usage.get("cache_creation") if isinstance(usage.get("cache_creation"), dict) else {}
        return {"input_tokens": None if uncached is None else uncached + (creation or 0) + (read or 0),
                "output_tokens": _token_count(usage.get("output_tokens")),
                "cache_creation_input_tokens": creation, "cache_read_input_tokens": read,
                "cache_creation_short_input_tokens": _token_count(lifetimes.get("ephemeral_5m_input_tokens")),
                "cache_creation_long_input_tokens": _token_count(lifetimes.get("ephemeral_1h_input_tokens")),
                "reasoning_tokens": _token_count(details.get("thinking_tokens"))}

    def request_body(self, request: ModelRequest) -> dict[str, Any]:
        try:
            options = self.model_options(request.options)
        except ProviderError as exc:
            exc.disposition = "fail"
            raise
        body: dict[str, Any] = {
            "model": request.model,
            "max_tokens": options["max_tokens"],
            # Sentinel's full system prompt and the full decision context; no tools, no prefill.
            "system": request.system,
            "messages": [{"role": "user", "content": request.user}],
        }
        if "thinking" in options:
            body["thinking"] = {"type": options["thinking"]}
            if "thinking_display" in options:
                body["thinking"]["display"] = options["thinking_display"]
        if "effort" in options:
            body["output_config"] = {"effort": options["effort"]}
        return body

    def decide(self, request: ModelRequest) -> ModelResponse:
        payload = self._send("POST", "/messages", request.effective_timeout(), "messages request",
                             self.request_body(request))
        usage = self._usage(payload)
        texts, thoughts = [], []
        for block in payload.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                texts.append(block["text"])
            elif isinstance(block, dict) and block.get("type") == "thinking" and isinstance(block.get("thinking"), str):
                thoughts.append(block["thinking"])
        thinking = "\n\n".join(item for item in thoughts if item)

        def failure(kind: str, message: str, disposition: str = "observe") -> ProviderError:
            error = ProviderError(self.provider_id, kind, message, disposition=disposition,
                                  code=str(payload.get("stop_reason") or "") or None)
            error.usage, error.thinking = usage, thinking
            return error

        stop_reason = payload.get("stop_reason")
        if stop_reason == "refusal":
            details = payload.get("stop_details") if isinstance(payload.get("stop_details"), dict) else {}
            category = details.get("category") or "unspecified"
            raise failure("refusal", f"Anthropic model refused ({category}): {str(details.get('explanation') or '')[:500]}")
        if stop_reason == "model_context_window_exceeded":
            raise failure("context_overflow", "Anthropic response stopped at the model's context window", "fail")
        if stop_reason in ("max_tokens", "pause_turn"):
            raise failure("incomplete", f"Anthropic response incomplete: {stop_reason}")
        if stop_reason not in ("end_turn", "stop_sequence"):
            raise failure("invalid_response", f"Unexpected Anthropic stop_reason: {stop_reason}")
        try:
            decision = parse_decision(self.provider_id, _strip_code_fence("".join(texts)) if texts else None)
        except ProviderError as exc:
            exc.usage, exc.thinking = usage, thinking
            raise
        info = {key: payload[key] for key in ("model", "stop_reason") if key in payload}
        return ModelResponse(provider=self.provider_id, model=request.model, decision=decision, thinking=thinking,
                             info=info, **usage)


class OpenAICompatibleProvider:
    """A local OpenAI-compatible inference server (L15): ``GET /v1/models``, ``POST /v1/chat/completions``.

    One generic provider for LM Studio (primary target), llama.cpp server, vLLM, LocalAI, Jan, and other
    servers that actually implement these two endpoints; there are no per-server code paths. For L15 only
    loopback endpoints are accepted (``validate_local_endpoint``): ``localhost`` must resolve to loopback
    addresses only, redirects are never followed, and system proxy settings are ignored, so a local
    request (and an optional local API key) cannot reach another host.

    The request carries Sentinel's system prompt and full decision context, the explicit model ID,
    ``stream: false``, and no tools, functions, or server-side agents. The decision is read only from
    ``message.content``; separate reasoning (``reasoning_content``/``reasoning`` or one leading
    ``<think>…</think>`` block) is kept as thinking text and never parsed as the decision. The answer is
    validated locally with ``parse_decision`` (one Markdown code fence is accepted). ``response_format``
    is an explicit project setting: unset sends none (works with every compatible server; the prompt
    and local validation decide), ``json_object`` (llama.cpp, vLLM, LocalAI), or ``json_schema`` with a
    generic, non-strict object schema (LM Studio, llama.cpp, vLLM). Nothing is retried with another format.
    Model management (download, load, unload) stays with the server.
    """

    provider_id = "openai_compatible"
    label = "OpenAI-compatible Local"
    location = "local"
    auth = "optional_api_key"
    # Optional local bearer token, only for servers started with authentication (e.g. LM Studio "Require
    # authentication", llama.cpp/vLLM --api-key). Its own credential, never OPENAI_API_KEY. A token is bound to
    # one endpoint (api._local_token) and sent only there; the provider never reads it by itself.
    credential_env = "OPENAI_COMPATIBLE_API_KEY"
    credential_optional = True
    # Non-secret binding of a token taken from the environment (a GUI-saved token is bound when saved).
    token_endpoint_env = "REAPER_OPENAI_COMPATIBLE_TOKEN_ENDPOINT"
    # The recorded authentication mode of a run that sends a token.
    token_auth = "bearer_token"
    default_endpoint = "http://127.0.0.1:1234/v1"
    thinking_source = "reasoning_content, reasoning, or a leading <think> block"
    response_formats = ("json_object", "json_schema")
    default_options: dict[str, Any] = {}
    _SUPPORTED = "temperature, top_p, max_tokens, response_format"
    # Generic schema: any JSON object. Sentinel's free-form action.args cannot be described strictly.
    _OBJECT_SCHEMA = {"name": "sentinel_decision", "strict": False, "schema": {"type": "object"}}

    def __init__(self, base_url: str | None = None, auth: str | None = None):
        self.base_url = validate_local_endpoint(self.provider_id, base_url) or self.default_endpoint
        # None (no authentication) or ``bearer_token``; recorded with the run, never switched.
        self.token_mode = auth
        # The token for exactly this endpoint, set by the caller after the binding check (API) or from the
        # run's own environment (engine); never read from the credential store or environment here.
        self.pinned_key: str | None = None

    @classmethod
    def validate_options(cls, options: Any) -> dict[str, Any]:
        """The small common parameter set; everything else is rejected, nothing is added silently."""
        if not isinstance(options, dict):
            raise ProviderError(cls.provider_id, "configuration", "OpenAI-compatible parameters must be an object")
        unknown = sorted(set(options) - {"temperature", "top_p", "max_tokens", "response_format"})
        if unknown:
            raise ProviderError(cls.provider_id, "configuration",
                                f"Unsupported OpenAI-compatible parameters: {', '.join(unknown)} "
                                f"(supported: {cls._SUPPORTED})")
        result: dict[str, Any] = {}
        for key, value in options.items():
            if value is None or value == "":
                continue
            number = isinstance(value, (int, float)) and not isinstance(value, bool)
            if key == "temperature" and not (number and 0 <= value <= 2):
                raise ProviderError(cls.provider_id, "configuration", "temperature must be between 0 and 2")
            if key == "top_p" and not (number and 0 < value <= 1):
                raise ProviderError(cls.provider_id, "configuration", "top_p must be greater than 0 and at most 1")
            if key == "max_tokens" and not (isinstance(value, int) and not isinstance(value, bool) and value >= 1):
                raise ProviderError(cls.provider_id, "configuration", "max_tokens must be an integer >= 1")
            if key == "response_format" and value not in cls.response_formats:
                raise ProviderError(cls.provider_id, "configuration",
                                    f"response_format must be one of {', '.join(cls.response_formats)} "
                                    "(or unset: no response_format is sent)")
            result[key] = value
        return result

    def model_options(self, configured: Any) -> dict[str, Any]:
        """Project (``provider_options``) or run snapshot -> the parameters this run sends."""
        if isinstance(configured, dict) and isinstance(configured.get("provider_options"), dict):
            configured = configured["provider_options"]
        return self.validate_options(configured if isinstance(configured, dict) else {})

    def _headers(self) -> dict[str, str]:
        headers = {"User-Agent": f"reaper-ai/{_version}"}
        if self.token_mode == self.token_auth and not self.pinned_key:
            raise ProviderError(self.provider_id, "configuration",
                                "This run uses a local bearer token, but none is available for its endpoint",
                                disposition="fail")
        if self.pinned_key:
            headers["Authorization"] = f"Bearer {self.pinned_key}"
        return headers

    def _http_error(self, response: httpx.Response, action: str) -> ProviderError:
        status = response.status_code
        try:
            payload = response.json()
        except ValueError:
            payload = None
        error = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(error, str):
            error = {"message": error}
        error = error if isinstance(error, dict) else {}
        message = error.get("message") if isinstance(error.get("message"), str) else response.text[:500]
        code = str(error.get("code") or error.get("type") or "")
        detail = f"{self.label} {action} failed with HTTP {status}" + (f" ({code})" if code else "") + f": {message}"
        lowered = message.lower()
        if 300 <= status < 400:
            # Redirects are never followed: the request (and an optional key) stays on the configured host.
            kind, disposition = "configuration", "fail"
            detail = (f"{self.label} {action} was redirected (HTTP {status}); redirects are not followed. "
                      f"Configure the server's own base URL (ending in /v1)")
        elif status == 401:
            kind, disposition = "authentication", "fail"
        elif status == 403:
            kind, disposition = "permission", "fail"
        elif status == 404 and action == "models request":
            kind, disposition = "configuration", "fail"
            detail += " – the server does not offer GET /v1/models at this base URL"
        elif status == 404 or "model" in lowered and ("not found" in lowered or "not loaded" in lowered
                                                       or "does not exist" in lowered):
            kind, disposition = "model_unavailable", "fail"
        elif status in (400, 413, 422) and "context" in lowered and ("length" in lowered or "exceed" in lowered
                                                                       or "window" in lowered or "size" in lowered):
            kind, disposition = "context_overflow", "fail"
        elif status in (400, 413, 422):
            kind, disposition = "invalid_request", "fail"
        elif status == 429:
            kind, disposition = "rate_limit", "retry"
        elif status in (408, 409) or status >= 500:
            kind, disposition = "server", "retry"
        else:
            kind, disposition = "other", "fail"
        return ProviderError(self.provider_id, kind, detail, status_code=status, disposition=disposition,
                             retry_after=_retry_after(response), code=code or None)

    def _send(self, method: str, path: str, timeout: float, action: str, body: dict | None = None) -> dict:
        _require_loopback_resolution(self.provider_id, self.base_url)
        try:
            # No redirects and no proxy from the environment: the request stays on the loopback endpoint.
            with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
                response = client.request(method, f"{self.base_url}{path}", headers=self._headers(), json=body)
        except httpx.TimeoutException as exc:
            raise ProviderTimeout(self.provider_id, f"{self.label} {action} timed out: {exc}") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(self.provider_id, "connection",
                                f"{self.label} server not reachable at {self.base_url} ({action}): {exc}",
                                disposition="retry") from exc
        if not response.is_success:
            raise self._http_error(response, action)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderError(self.provider_id, "invalid_response",
                                f"Invalid {self.label} {action} response: {exc}") from exc
        if not isinstance(payload, dict):
            raise ProviderError(self.provider_id, "invalid_response", f"Invalid {self.label} {action} response")
        return payload

    def list_models(self, timeout: float = 5.0) -> list[str]:
        """The model IDs the server reports (``GET /v1/models``, ``data[].id``); nothing is loaded or pulled."""
        payload = self._send("GET", "/models", timeout, "models request")
        data = payload.get("data")
        if not isinstance(data, list):
            raise ProviderError(self.provider_id, "invalid_response",
                                f"Invalid {self.label} models response: no data list")
        ids = [item["id"] for item in data if isinstance(item, dict) and isinstance(item.get("id"), str)
               and item["id"].strip()]
        return sorted(set(ids), key=str.casefold)

    def request_body(self, request: ModelRequest) -> dict[str, Any]:
        try:
            options = self.model_options(request.options)
        except ProviderError as exc:
            exc.disposition = "fail"
            raise
        body: dict[str, Any] = {
            "model": request.model,
            # Sentinel's full system prompt and decision context; no tools, functions, or server-side state.
            "messages": [{"role": "system", "content": request.system},
                         {"role": "user", "content": request.user}],
            "stream": False,
        }
        for key in ("temperature", "top_p", "max_tokens"):
            if key in options:
                body[key] = options[key]
        if options.get("response_format") == "json_object":
            body["response_format"] = {"type": "json_object"}
        elif options.get("response_format") == "json_schema":
            body["response_format"] = {"type": "json_schema", "json_schema": dict(self._OBJECT_SCHEMA)}
        return body

    @staticmethod
    def _usage(payload: dict) -> dict[str, int | None]:
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        prompt = usage.get("prompt_tokens_details") if isinstance(usage.get("prompt_tokens_details"), dict) else {}
        completion = (usage.get("completion_tokens_details")
                      if isinstance(usage.get("completion_tokens_details"), dict) else {})
        return {"input_tokens": _token_count(usage.get("prompt_tokens")),
                "output_tokens": _token_count(usage.get("completion_tokens")),
                "total_tokens": _token_count(usage.get("total_tokens")),
                "cached_input_tokens": _token_count(prompt.get("cached_tokens")),
                "reasoning_tokens": _token_count(completion.get("reasoning_tokens"))}

    @staticmethod
    def _split_reasoning(message: dict) -> tuple[Any, str]:
        """The decision text and the separate reasoning; reasoning is never part of the decision."""
        parts = [message.get(key) for key in ("reasoning_content", "reasoning")]
        thinking = [part for part in parts if isinstance(part, str) and part.strip()]
        content = message.get("content")
        if isinstance(content, str):
            match = re.match(r"\s*<think>(.*?)</think>\s*", content, flags=re.DOTALL)
            if match:
                thinking.append(match.group(1).strip())
                content = content[match.end():]
        return content, "\n\n".join(dict.fromkeys(thinking))

    def decide(self, request: ModelRequest) -> ModelResponse:
        body = self.request_body(request)
        payload = self._send("POST", "/chat/completions", request.effective_timeout(), "chat request", body)
        usage = self._usage(payload)
        choices = payload.get("choices")
        choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
        message = choice.get("message") if choice and isinstance(choice.get("message"), dict) else None
        if message is None:
            error = ProviderError(self.provider_id, "invalid_response", f"{self.label} response contained no message")
            error.usage = usage
            raise error
        content, thinking = self._split_reasoning(message)
        finish = choice.get("finish_reason")

        def failure(kind: str, text: str) -> ProviderError:
            error = ProviderError(self.provider_id, kind, text, code=str(finish) if finish else None)
            error.usage, error.thinking = usage, thinking
            return error

        if message.get("tool_calls") or message.get("function_call") or finish in ("tool_calls", "function_call"):
            raise failure("invalid_response", f"{self.label} returned a tool call; Sentinel declares no tools")
        if isinstance(message.get("refusal"), str) and message["refusal"] and not content:
            raise failure("refusal", f"{self.label} model refused: {message['refusal'][:500]}")
        if finish == "content_filter":
            raise failure("refusal", f"{self.label} response stopped by the server's content filter")
        if finish == "length":
            raise failure("incomplete", f"{self.label} response incomplete: output limit reached (finish_reason length)")
        try:
            decision = parse_decision(self.provider_id, _strip_code_fence(content) if isinstance(content, str) else None)
        except ProviderError as exc:
            exc.usage, exc.thinking = usage, thinking
            raise
        info = {key: payload[key] for key in ("model", "system_fingerprint") if key in payload}
        if finish:
            info["finish_reason"] = finish
        # v1.2.5 request evidence: the non-confidential parameters actually sent (no messages, no credentials).
        info["request"] = {key: value for key, value in body.items() if key not in ("model", "messages")}
        return ModelResponse(provider=self.provider_id, model=request.model, decision=decision, thinking=thinking,
                             info=info, **usage)


_LOOPBACK_NAME = "localhost"
_PATH_SEGMENT = re.compile(r"[A-Za-z0-9._~-]+")


def validate_local_endpoint(provider_id: str, endpoint: str | None) -> str | None:
    """Normalize a loopback base URL of an OpenAI-compatible server (L15); None when not configured.

    Accepted: ``http``/``https``; host ``localhost``, an IPv4 loopback address (127.0.0.0/8), or the
    IPv6 loopback ``[::1]``; any port; a path that is empty (``/v1`` is added) or ends in exactly one
    ``/v1``. Rejected: user information, query, fragment, other schemes, other hosts (LAN and public
    endpoints need a separate decision), duplicate slashes, duplicate ``/v1``, endpoint paths such as
    ``/v1/chat/completions``, dot segments, and encoded characters. The result is unique:
    ``<scheme>://<host>:<port><path>`` with lowercase scheme and host and an explicit port.
    """
    if endpoint is None:
        return None
    value = endpoint.strip()

    def reject(reason: str) -> ProviderError:
        return ProviderError(provider_id, "configuration", f"Invalid local endpoint: {reason}", disposition="fail")

    if not value:
        raise reject("empty; leave the setting unset to use the default http://127.0.0.1:1234/v1")
    if any(ch.isspace() or not ch.isprintable() for ch in value) or "\\" in value:
        raise reject("whitespace, control characters, or backslashes are not allowed")
    if "@" in value or "?" in value or "#" in value:
        raise reject("user information, query parameters, and fragments are not allowed")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as exc:
        raise reject(f"not a valid URL ({exc})") from exc
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not value.lower().startswith(f"{scheme}://"):
        raise reject("only http:// and https:// are supported")
    host = (parts.hostname or "").lower()
    if not host:
        raise reject("a host is required")
    if host != _LOOPBACK_NAME:
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            raise reject(f"host {host} is not a loopback address; only localhost, 127.0.0.0/8, and [::1] "
                         "are supported (LAN and remote endpoints are not enabled)") from None
        if not address.is_loopback or (address.version == 6 and getattr(address, "ipv4_mapped", None)):
            raise reject(f"host {host} is not a loopback address; only localhost, 127.0.0.0/8, and [::1] "
                         "are supported (LAN and remote endpoints are not enabled)")
        host = f"[{address.compressed}]" if address.version == 6 else address.compressed
    if port is None:
        port = 443 if scheme == "https" else 80
    if not 1 <= port <= 65535:
        raise reject("port must be between 1 and 65535")
    path = parts.path.rstrip("/") if parts.path.strip("/") else ""
    if "//" in parts.path:
        raise reject("duplicate slashes in the path")
    segments = path.split("/")[1:] if path else []
    if any(not _PATH_SEGMENT.fullmatch(segment) or segment in (".", "..") for segment in segments):
        raise reject("the path may contain only plain segments (no dot segments or encoded characters)")
    if not segments:
        segments = ["v1"]
    if segments[-1] != "v1":
        raise reject("the base URL must end in /v1 (e.g. http://127.0.0.1:1234/v1), "
                     "without /models or /chat/completions")
    if segments.count("v1") > 1:
        raise reject("duplicate /v1 in the path")
    return f"{scheme}://{host}:{port}/{'/'.join(segments)}"


def _require_loopback_resolution(provider_id: str, base_url: str) -> None:
    """``localhost`` counts only while every address it resolves to is a loopback address."""
    host = urlsplit(base_url).hostname
    if host != _LOOPBACK_NAME:
        return
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, None)}
    except OSError as exc:
        raise ProviderError(provider_id, "configuration", f"localhost could not be resolved: {exc}",
                            disposition="fail") from exc
    foreign = sorted(item for item in addresses
                     if not ipaddress.ip_address(item.split("%", 1)[0]).is_loopback)
    if not addresses or foreign:
        raise ProviderError(provider_id, "configuration",
                            "localhost resolves to non-loopback addresses on this system "
                            f"({', '.join(foreign) or 'none'}); use http://127.0.0.1:<port>/v1 instead",
                            disposition="fail")


_PROVIDERS = {OllamaProvider.provider_id: OllamaProvider, OpenAIProvider.provider_id: OpenAIProvider,
              AnthropicProvider.provider_id: AnthropicProvider,
              OpenAICompatibleProvider.provider_id: OpenAICompatibleProvider}


PROVIDER_IDS = tuple(_PROVIDERS)


def provider_class(provider_id: str) -> type:
    """The provider class for an ID, for its metadata (label, location, auth, credential_env)."""
    factory = _PROVIDERS.get(provider_id)
    if factory is None:
        raise ProviderError(provider_id, "configuration", f"Unknown model provider: {provider_id}")
    return factory


def validate_auth(provider_id: str, auth: str | None) -> str | None:
    """The authentication method of a provider (L09). Only OpenAI has a choice; unset means API key.

    Historical runs and projects without a recorded method therefore keep API-key authentication.
    """
    if provider_id == OpenAICompatibleProvider.provider_id:
        # L15: recorded per run, never chosen by a project: no authentication or a local bearer token.
        if auth in (None, "", "none"):
            return None
        if auth != OpenAICompatibleProvider.token_auth:
            raise ProviderError(provider_id, "configuration", f"Unknown local authentication mode: {auth}",
                                disposition="fail")
        return auth
    if provider_id != "openai":
        if auth not in (None, ""):
            raise ProviderError(provider_id, "configuration", f"Provider {provider_id} has no authentication choice")
        return None
    auth = auth or "api_key"
    if auth not in OpenAIProvider.auth_methods:
        raise ProviderError(provider_id, "configuration",
                            f"Unknown OpenAI authentication method: {auth} (api_key or chatgpt)", disposition="fail")
    return auth


def get_provider(provider_id: str = DEFAULT_PROVIDER, endpoint: str | None = None, auth: str | None = None,
                 account: str | None = None) -> OllamaProvider | OpenAIProvider | AnthropicProvider | OpenAICompatibleProvider:
    """Return the provider for an ID; an unknown ID is an explicit error, never a fallback.

    ``endpoint`` overrides the provider's default base URL (Ollama: ``REAPER_OLLAMA_URL``);
    ``auth`` selects OpenAI's authentication method (``api_key`` or ``chatgpt``).
    """
    factory = _PROVIDERS.get(provider_id)
    if factory is None:
        raise ProviderError(provider_id, "configuration", f"Unknown model provider: {provider_id}")
    if factory is OpenAIProvider:
        return factory(validate_endpoint(provider_id, endpoint), auth, account)
    if factory is OpenAICompatibleProvider:
        return factory(validate_endpoint(provider_id, endpoint), validate_auth(provider_id, auth))
    validate_auth(provider_id, auth)
    return factory(validate_endpoint(provider_id, endpoint))
