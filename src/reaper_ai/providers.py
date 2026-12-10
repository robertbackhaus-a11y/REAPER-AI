# Copyright (c) 2026 Robert Backhaus

"""Provider-neutral model communication for Sentinel's JSON decisions.

Sentinel builds one ``ModelRequest`` per decision and receives one
``ModelResponse``. A provider translates that contract into its own wire
protocol and maps transport and protocol failures onto ``ProviderError``.
Ollama is the only provider and the default.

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

DEFAULT_PROVIDER = "ollama"
MAX_REPLY_CHARS = 80_000
# Official API-key variables of the planned cloud providers (L03/L04).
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


class ProviderError(RuntimeError):
    """A failed model call. ``kind`` is configuration, timeout, connection, http, or invalid_response."""

    def __init__(self, provider: str, kind: str, message: str, status_code: int | None = None):
        # Provider messages reach events, decision prompts, logs and API responses.
        super().__init__(redact(message))
        self.provider = provider
        self.kind = kind
        self.status_code = status_code
        # Separate thinking text the provider returned before the decision proved invalid.
        self.thinking = ""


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


_PROVIDERS = {OllamaProvider.provider_id: OllamaProvider}


def get_provider(provider_id: str = DEFAULT_PROVIDER, endpoint: str | None = None) -> OllamaProvider:
    """Return the provider for an ID; an unknown ID is an explicit error, never a fallback.

    ``endpoint`` overrides the provider's default base URL (Ollama: ``REAPER_OLLAMA_URL``).
    """
    factory = _PROVIDERS.get(provider_id)
    if factory is None:
        raise ProviderError(provider_id, "configuration", f"Unknown model provider: {provider_id}")
    return factory(validate_endpoint(provider_id, endpoint))
