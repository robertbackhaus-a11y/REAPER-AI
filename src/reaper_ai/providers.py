# Copyright (c) 2026 Robert Backhaus

"""Provider-neutral model communication for Sentinel's JSON decisions.

Sentinel builds one ``ModelRequest`` per decision and receives one
``ModelResponse``. A provider translates that contract into its own wire
protocol and maps transport and protocol failures onto ``ProviderError``.
Ollama is the default provider; OpenAI (Responses API) is selected explicitly.

Provider credentials are read from the official environment variables only
(``CREDENTIAL_ENV_VARS``). ``take_credentials()`` moves them out of the process
environment of the API and the engine, so shell, Git, MCP and other child
processes do not inherit them; only the provider that a run uses receives its
own credential (``credential_environment()``). This prevents unintended
inheritance, not access by tools that run with the user's rights.
"""

import json
import os
import re
from urllib.parse import urlsplit
from dataclasses import dataclass, field
from typing import Any

import httpx

from reaper_ai import __version__ as _version

DEFAULT_PROVIDER = "ollama"
MAX_REPLY_CHARS = 80_000
# Official API-key variables of the cloud providers (OpenAI: L03; Anthropic: planned, L04).
CREDENTIAL_ENV_VARS = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY")
_credentials: dict[str, str] = {}
_REDACTED = "[REDACTED]"
_SECRET_PATTERNS = (
    re.compile(r"(?i)\b(authorization|proxy-authorization|x-api-key|api[-_]?key)(\s*[:=]\s*)(bearer\s+)?[^\s,;'\"]+"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://)[^/\s@]+@"),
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


def credential(name: str) -> str | None:
    """Return a provider credential taken from the environment, if configured."""
    return _credentials.get(name) or os.environ.get(name) or None


def credential_environment(provider_id: str) -> dict[str, str]:
    """The only credential a run's engine process receives: the one its provider needs."""
    name = _PROVIDERS[provider_id].credential_env if provider_id in _PROVIDERS else None
    if name is None:
        return {}
    value = credential(name)
    if value is None:
        raise ProviderError(provider_id, "configuration", f"Credential not configured: set {name}")
    return {name: value}


def redact(text: str) -> str:
    """Remove credential values, authorization headers and URL user information from text."""
    for name in CREDENTIAL_ENV_VARS:
        value = credential(name)
        if value and len(value) >= 8:
            text = text.replace(value, _REDACTED)
    text = _SECRET_PATTERNS[0].sub(lambda m: m.group(1) + m.group(2) + _REDACTED, text)
    text = _SECRET_PATTERNS[1].sub("Bearer " + _REDACTED, text)
    return _SECRET_PATTERNS[2].sub(lambda m: m.group(1) + _REDACTED + "@", text)


def validate_endpoint(provider_id: str, endpoint: str | None) -> str | None:
    """Accept an optional http(s) base URL without user information, query, or fragment."""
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
    # Reported parts of input_tokens and output_tokens (OpenAI); never added to the totals.
    cached_input_tokens: int | None = None
    reasoning_tokens: int | None = None

    def usage(self) -> dict[str, int | None]:
        return {"input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "cached_input_tokens": self.cached_input_tokens, "reasoning_tokens": self.reasoning_tokens}


class ProviderError(RuntimeError):
    """A failed model call.

    ``kind`` is configuration, timeout, connection, http, or invalid_response, and for OpenAI also
    authentication, permission, model_unavailable, invalid_request, context_overflow, quota,
    rate_limit, server, incomplete, or refusal. ``disposition`` tells the engine what to do:
    ``observe`` (default, the previous behavior: an invalid decision the next decision sees),
    ``retry`` (temporary: bounded retries within the run budget), or ``fail`` (end the run).
    """

    def __init__(self, provider: str, kind: str, message: str, status_code: int | None = None,
                 disposition: str = "observe", retry_after: float | None = None):
        # Provider messages reach events, decision prompts, logs and API responses.
        super().__init__(redact(message))
        self.provider = provider
        self.kind = kind
        self.status_code = status_code
        self.disposition = disposition
        self.retry_after = retry_after
        # Separate thinking text the provider returned before the decision proved invalid.
        self.thinking = ""
        # Token usage the provider reported for a call that still failed (e.g. an incomplete response).
        self.usage: dict[str, int | None] | None = None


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
        raise ProviderError(provider, "invalid_response", str(exc)) from exc
    if not isinstance(result, dict):
        raise ProviderError(provider, "invalid_response", "Model response must be a JSON object")
    return result


def _token_count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


class OllamaProvider:
    """Ollama ``/api/chat`` with JSON format and thinking disabled."""

    provider_id = "ollama"
    label = "Ollama"
    # Environment variable holding the provider credential; Ollama needs none.
    credential_env: str | None = None
    thinking_source = "message.thinking"
    # Provider-dependent decision parameters and their defaults (project decision options).
    default_options: dict[str, Any] = {"temperature": 0.0, "top_p": 0.9, "top_k": 40, "num_ctx": 16_384}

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
            return ProviderError(self.provider_id, "http", f"Ollama {action} failed with HTTP {status}: {message}",
                                 status_code=status)
        if isinstance(exc, httpx.HTTPError):
            return ProviderError(self.provider_id, "connection", f"Ollama {action} failed: {exc}")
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
                response = client.post(self.chat_url, json={
                    "model": request.model,
                    "messages": [
                        {"role": "system", "content": request.system},
                        {"role": "user", "content": request.user},
                    ],
                    "format": "json", "stream": False, "think": False,
                    "options": self.model_options(request.options),
                })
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
        return ModelResponse(
            provider=self.provider_id, model=request.model, decision=decision,
            input_tokens=_token_count(payload.get("prompt_eval_count")),
            output_tokens=_token_count(payload.get("eval_count")),
            thinking=thinking,
            info=info,
        )


class OpenAIProvider:
    """OpenAI Responses API (``POST /v1/responses``) in JSON mode, without provider-side storage.

    The Sentinel decision contract carries free-form tool arguments, which a strict Structured
    Outputs schema cannot express (every object needs fixed properties and
    ``additionalProperties: false``); the provider therefore uses JSON mode
    (``text.format = json_object``) and the shared local validation in ``parse_decision()``.
    """

    provider_id = "openai"
    label = "OpenAI"
    credential_env = "OPENAI_API_KEY"
    # Credentials go only to this official endpoint; OpenAI-compatible servers are L15.
    official_endpoint = "https://api.openai.com/v1"
    thinking_source = "separate thinking text (reasoning content is not requested)"
    # Documented reasoning.effort values; which ones a model accepts is checked by the API itself.
    reasoning_efforts = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
    # No defaults: an unset parameter is omitted and the model's own default applies.
    default_options: dict[str, Any] = {}
    _QUOTA_CODES = {"insufficient_quota", "credit_balance_exhausted", "organization_spend_limit_exceeded",
                    "project_spend_limit_exceeded", "api_key_spend_limit_exceeded",
                    "organization_usage_limit_exceeded"}

    def __init__(self, base_url: str | None = None):
        if base_url is not None and base_url.rstrip("/") != self.official_endpoint:
            raise ProviderError(self.provider_id, "configuration",
                                f"OpenAI credentials are sent only to {self.official_endpoint}; "
                                "other or OpenAI-compatible endpoints are not supported", disposition="fail")
        self.base_url = self.official_endpoint

    @classmethod
    def validate_options(cls, options: Any) -> dict[str, Any]:
        """Accept only the documented, supported OpenAI parameters; reject everything else."""
        if not isinstance(options, dict):
            raise ProviderError(cls.provider_id, "configuration", "OpenAI parameters must be an object")
        unknown = sorted(set(options) - {"max_output_tokens", "reasoning_effort", "temperature", "top_p"})
        if unknown:
            raise ProviderError(cls.provider_id, "configuration",
                                f"Unsupported OpenAI parameters: {', '.join(unknown)} (supported: "
                                "max_output_tokens, reasoning_effort, temperature, top_p)")
        result: dict[str, Any] = {}
        for key, value in options.items():
            if value is None:
                continue
            number = isinstance(value, (int, float)) and not isinstance(value, bool)
            if key == "max_output_tokens" and not (isinstance(value, int) and not isinstance(value, bool) and value >= 16):
                raise ProviderError(cls.provider_id, "configuration", "max_output_tokens must be an integer >= 16")
            if key == "reasoning_effort" and value not in cls.reasoning_efforts:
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
        return self.validate_options(configured if isinstance(configured, dict) else {})

    def _headers(self) -> dict[str, str]:
        key = credential(self.credential_env)
        if key is None:
            raise ProviderError(self.provider_id, "configuration",
                                f"Credential not configured: set {self.credential_env}", disposition="fail")
        return {"Authorization": f"Bearer {key}", "User-Agent": f"reaper-ai/{_version}"}

    def _http_error(self, response: httpx.Response, action: str) -> ProviderError:
        status = response.status_code
        try:
            error = response.json().get("error")
        except (ValueError, AttributeError):
            error = None
        error = error if isinstance(error, dict) else {}
        message = error.get("message") if isinstance(error.get("message"), str) else response.text[:500]
        code = str(error.get("code") or "")
        error_type = str(error.get("type") or "")
        detail = f"OpenAI {action} failed with HTTP {status}" + (f" ({code or error_type})" if code or error_type else "")
        detail += f": {message}"
        context = code == "context_length_exceeded" or ("context" in message.lower() and "length" in message.lower())
        if status == 401:
            kind, disposition = "authentication", "fail"
        elif status == 403:
            kind, disposition = "permission", "fail"
        elif status == 404 or code == "model_not_found":
            kind, disposition = "model_unavailable", "fail"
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
            kind, disposition = "http", "fail"
        try:
            retry_after = float(response.headers.get("retry-after", ""))
        except ValueError:
            retry_after = None
        return ProviderError(self.provider_id, kind, detail, status_code=status, disposition=disposition,
                             retry_after=retry_after if retry_after is not None and retry_after >= 0 else None)

    def _send(self, method: str, path: str, timeout: float, action: str, body: dict | None = None) -> dict:
        try:
            # Never follow redirects: the credential must not reach another host.
            with httpx.Client(timeout=timeout, follow_redirects=False) as client:
                response = client.request(method, f"{self.base_url}{path}", headers=self._headers(), json=body)
        except httpx.TimeoutException as exc:
            raise ProviderTimeout(self.provider_id, f"OpenAI {action} timed out: {exc}") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(self.provider_id, "connection", f"OpenAI {action} failed: {exc}",
                                disposition="retry") from exc
        if not response.is_success:
            raise self._http_error(response, action)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderError(self.provider_id, "invalid_response", f"Invalid OpenAI {action} response: {exc}") from exc
        if not isinstance(payload, dict):
            raise ProviderError(self.provider_id, "invalid_response", f"Invalid OpenAI {action} response")
        return payload

    def list_models(self, timeout: float = 10.0) -> list[str]:
        """Model IDs the API key can use (``GET /v1/models``); the list carries no capabilities."""
        payload = self._send("GET", "/models", timeout, "models request")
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
        return {"input_tokens": _token_count(usage.get("input_tokens")),
                "output_tokens": _token_count(usage.get("output_tokens")),
                "cached_input_tokens": _token_count(input_details.get("cached_tokens")),
                "reasoning_tokens": _token_count(output_details.get("reasoning_tokens"))}

    def request_body(self, request: ModelRequest) -> dict[str, Any]:
        try:
            options = self.validate_options(request.options)
        except ProviderError as exc:
            exc.disposition = "fail"
            raise
        body: dict[str, Any] = {
            "model": request.model,
            # Sentinel's system prompt (with "JSON", which JSON mode requires) and the full decision context.
            "input": [{"role": "developer", "content": request.system},
                      {"role": "user", "content": request.user}],
            "text": {"format": {"type": "json_object"}},
            # No provider-side response storage and no conversation state: every call is self-contained.
            "store": False,
        }
        for key in ("max_output_tokens", "temperature", "top_p"):
            if key in options:
                body[key] = options[key]
        if "reasoning_effort" in options:
            body["reasoning"] = {"effort": options["reasoning_effort"]}
        return body

    def decide(self, request: ModelRequest) -> ModelResponse:
        payload = self._send("POST", "/responses", request.effective_timeout(), "responses request",
                             self.request_body(request))
        usage = self._usage(payload)
        status = payload.get("status")

        def failure(kind: str, message: str, disposition: str = "observe") -> ProviderError:
            error = ProviderError(self.provider_id, kind, message, disposition=disposition)
            error.usage = usage
            return error

        if status == "failed":
            error = payload.get("error") if isinstance(payload.get("error"), dict) else {}
            code = str(error.get("code") or "")
            kind, disposition = {"rate_limit_exceeded": ("rate_limit", "retry"),
                                 "server_error": ("server", "retry")}.get(code, ("http", "fail"))
            raise failure(kind, f"OpenAI response failed ({code or 'unknown'}): {error.get('message', '')}",
                          disposition)
        if status == "incomplete":
            details = payload.get("incomplete_details") if isinstance(payload.get("incomplete_details"), dict) else {}
            reason = str(details.get("reason") or "unknown")
            kind = "refusal" if reason == "content_filter" else "incomplete"
            raise failure(kind, f"OpenAI response incomplete: {reason}")
        texts, refusals = [], []
        for item in payload.get("output") or []:
            if not isinstance(item, dict) or item.get("type") != "message":
                continue
            for part in item.get("content") or []:
                if isinstance(part, dict) and part.get("type") == "output_text" and isinstance(part.get("text"), str):
                    texts.append(part["text"])
                elif isinstance(part, dict) and part.get("type") == "refusal":
                    refusals.append(str(part.get("refusal", "")))
        if refusals and not texts:
            raise failure("refusal", f"OpenAI model refused: {' '.join(refusals)[:500]}")
        try:
            decision = parse_decision(self.provider_id, "".join(texts) if texts else None)
        except ProviderError as exc:
            exc.usage = usage
            raise
        info = {key: payload[key] for key in ("model", "status") if key in payload}
        return ModelResponse(provider=self.provider_id, model=request.model, decision=decision, info=info, **usage)


_PROVIDERS = {OllamaProvider.provider_id: OllamaProvider, OpenAIProvider.provider_id: OpenAIProvider}


def get_provider(provider_id: str = DEFAULT_PROVIDER, endpoint: str | None = None) -> OllamaProvider | OpenAIProvider:
    """Return the provider for an ID; an unknown ID is an explicit error, never a fallback.

    ``endpoint`` overrides the provider's default base URL (Ollama: ``REAPER_OLLAMA_URL``).
    """
    factory = _PROVIDERS.get(provider_id)
    if factory is None:
        raise ProviderError(provider_id, "configuration", f"Unknown model provider: {provider_id}")
    return factory(validate_endpoint(provider_id, endpoint))
