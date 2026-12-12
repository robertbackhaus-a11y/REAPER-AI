# Copyright (c) 2026 Robert Backhaus

"""Local, single-user run API with SQLite conversation and run history."""

import json
import asyncio
import os
import signal
import subprocess
import sys
import tempfile
import threading
import ipaddress
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from reaper_ai import __version__, chatgpt_auth, credential_store, mcp_client, pricing, tools
from reaper_ai.persistence import StorageError, Store, run_result_usage
from reaper_ai.providers import (DEFAULT_PROVIDER, PROVIDER_IDS, OllamaProvider, OpenAICompatibleProvider, OpenAIProvider,
                                 ProviderError, credential, credential_environment, credential_status, enable_credential_store, get_provider,
                                 provider_class, take_credentials, validate_auth, validate_endpoint)
from reaper_ai.repository_index import RepositoryIndexError, refresh_project_index

# Provider credentials leave the API's environment before any child process starts; only a
# run whose provider needs one passes it on to its supervisor and engine (_engine_environment).
take_credentials()
# Keys saved through the GUI live in the OS credential store; only this process reads them.
enable_credential_store()

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _allowed_host(hostname: str) -> bool:
    """localhost, an IP literal, or a name listed in REAPER_ALLOWED_HOSTS (comma-separated)."""
    if hostname == "localhost":
        return True
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        names = os.environ.get("REAPER_ALLOWED_HOSTS", "")
        return hostname in {name.strip().lower() for name in names.split(",") if name.strip()}


def _valid_host_header(value: bytes) -> bool:
    """One plain ``host[:port]`` naming an allowed host; anything unusual is rejected."""
    try:
        host = value.decode("ascii").lower()
        parts = urlsplit(f"//{host}")
        hostname, _ = parts.hostname, parts.port  # .port raises ValueError for a bad port
    except (UnicodeDecodeError, ValueError):
        return False
    return bool(hostname) and parts.netloc == host and not any(c in host for c in "@ \t,") \
        and _allowed_host(hostname)


class _HostGuard:
    """ASGI middleware: answer only requests whose Host names this machine (DNS-rebinding guard).

    Covers every HTTP and WebSocket request, whatever its method, Origin, or Sec-Fetch-Site:
    API routes, SSE streams, the page, and static files. A DNS-rebinding page reaches the API
    under its own domain name, which is neither localhost, an IP literal, nor allow-listed.
    This is no authentication: REAPER-AI must not be exposed unprotected in a LAN or the Internet.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            hosts = [value for name, value in scope["headers"] if name == b"host"]
            if len(hosts) != 1 or not _valid_host_header(hosts[0]):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                    return
                body = b'{"detail":"Invalid or not allowed Host header (use localhost, an IP address, or REAPER_ALLOWED_HOSTS)"}'
                await send({"type": "http.response.start", "status": 400,
                            "headers": [(b"content-type", b"application/json"),
                                        (b"content-length", str(len(body)).encode())]})
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)


def _request_guard(request: Request) -> None:
    """Reject state-changing requests that a browser sends on behalf of another site.

    Applies to every endpoint except GET, HEAD, and OPTIONS. A request without ``Origin`` and
    ``Sec-Fetch-Site`` does not come from a browser (PowerShell, curl, scripts) and passes
    unchanged: cross-site requests and DNS rebinding both need a browser, and browsers send
    ``Origin`` on every non-GET request. A browser request must come from REAPER-AI's own page:
    ``Sec-Fetch-Site`` same-origin if sent, ``Origin`` equal to the Host, the custom
    ``X-Reaper-Request`` header (a cross-site page cannot send it without a CORS preflight, and
    no CORS is configured), and a Host that is localhost, an IP literal, or allow-listed, which a
    DNS-rebinding page cannot fake.
    """
    if request.method in _SAFE_METHODS:
        return
    origin = request.headers.get("origin")
    site = request.headers.get("sec-fetch-site")
    if origin is None and site is None:
        return
    if site not in (None, "same-origin"):
        raise HTTPException(status_code=403, detail="Cross-site request rejected")
    host = request.headers.get("host", "").lower()
    try:
        hostname = (urlsplit(f"//{host}").hostname or "").lower()
        same_origin = origin is None or urlsplit(origin).netloc.lower() == host
    except ValueError:
        hostname, same_origin = "", False
    if not same_origin:
        raise HTTPException(status_code=403, detail="Cross-origin request rejected")
    if not _allowed_host(hostname):
        raise HTTPException(status_code=403, detail="Browser changes require a localhost or IP address URL "
                                                    "(or a host name listed in REAPER_ALLOWED_HOSTS)")
    if request.headers.get("x-reaper-request") != "1":
        raise HTTPException(status_code=403, detail="Missing X-Reaper-Request header")


app = FastAPI(title="REAPER-AI", version=__version__, dependencies=[Depends(_request_guard)])
app.add_middleware(_HostGuard)
_lock = threading.Lock()
_runs: dict[str, dict] = {}
_active: str | None = None
_procs: dict[str, subprocess.Popen] = {}
_MAX_LOG = 128_000
_store = Store()


def _is_local_provider(provider_id: str | None) -> bool:
    """Ollama and local OpenAI-compatible servers (L15): no external API fees, editable endpoint."""
    try:
        return provider_class(provider_id or DEFAULT_PROVIDER).location == "local"
    except ProviderError:
        return False


def _billing(provider_id: str | None, auth: str | None) -> str:
    """How a run's provider calls are billed: local, api, or chatgpt_plan (never priced as API usage)."""
    if _is_local_provider(provider_id):
        return "local"
    return "chatgpt_plan" if provider_id == "openai" and auth == "chatgpt" else "api"


def _with_run_usage(entry: dict, result: Any) -> Any:
    """L08: replace the usage of the last engine process with the run-wide record of all its processes.

    Calls of the ended process that never finished become ``interrupted``. A run's usage therefore
    survives recovery (which resets the stored result) and API restarts, and nothing is counted twice:
    each provider call is one ``provider_calls`` row.
    """
    if result is not None and not isinstance(result, dict):
        return result
    process = result.get("usage") if isinstance(result, dict) and isinstance(result.get("usage"), dict) else {}
    defaults = {"provider": entry.get("provider") or DEFAULT_PROVIDER, "model": entry.get("model"),
                "billing": _billing(entry.get("provider"), entry.get("provider_auth")),
                "auth": entry.get("provider_auth") or ("none" if _is_local_provider(entry.get("provider"))
                                                       else "api_key")}
    try:
        _store.interrupt_provider_calls(entry["run_id"])
        summary = _store.usage_summary(run_id=entry["run_id"])
    except StorageError as exc:
        if result is not None:
            result["usage"] = {**process, "usage_complete": False, "usage_recording_error": str(exc)[:300]}
        return result
    if result is None:
        if not summary["calls"]:
            return None
        # A cancelled engine reports no result; its recorded provider calls still count.
        result = {"status": entry.get("status"), "engine_result": False}
    usage = run_result_usage(summary, {**defaults, **process})
    if process.get("usage_recording_error"):
        usage.update(usage_complete=False, usage_recording_error=process["usage_recording_error"])
    if process.get("pricing_error"):
        usage["pricing_error"] = process["pricing_error"]
    result["usage"] = usage
    return result


try:
    _interrupted_on_startup = _store.interrupt_active_runs()
    _store.interrupt_running_tasks()
    for _run_id in _interrupted_on_startup:
        _run = _store.get_run(_run_id)
        if _run is not None:
            _store.set_run_result(_run_id, _with_run_usage(_run, _run.get("result")))
    _startup_storage_error: str | None = None
except StorageError as _startup_error:
    _interrupted_on_startup = []
    _startup_storage_error = str(_startup_error)


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_windows() -> bool:
    return os.name == "nt"


class StartRequest(BaseModel):
    workspace: str | None = Field(default=None, min_length=1)
    task: str = Field(min_length=1, max_length=20_000)
    timeout: int = Field(default=660, ge=1, le=3600)
    model: str | None = Field(default=None, min_length=1, max_length=200)
    conversation_id: str | None = Field(default=None, min_length=1, max_length=64)
    project_id: str | None = Field(default=None, min_length=1, max_length=64)


def _public(entry: dict) -> dict:
    return {k: v for k, v in entry.items() if k not in {"log_path"}}


def _storage_failure(exc: StorageError) -> HTTPException:
    return HTTPException(status_code=503, detail=f"Local persistence unavailable: {exc}")


def _refresh_index(project: dict) -> dict:
    try:
        return refresh_project_index(_store, project)
    except (RepositoryIndexError, StorageError) as exc:
        raise HTTPException(status_code=503, detail=f"Repository index unavailable: {exc}") from exc


def _entry(run_id: str) -> dict:
    """Find a live entry first, then the persisted history after a restart."""
    with _lock:
        entry = _runs.get(run_id)
        if entry is not None:
            return entry
    try:
        stored = _store.get_run(run_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    if stored is None:
        raise HTTPException(status_code=404, detail="Unknown run")
    return stored


def _active_conversation_ids() -> set[str]:
    """Return conversations that still own a live supervisor process."""
    with _lock:
        return {
            entry["conversation_id"] for entry in _runs.values()
            if entry.get("status") in {"running", "cancelling"} and isinstance(entry.get("conversation_id"), str)
        }


def _terminal_summary(run_id: str, status: str, result: dict | None) -> str:
    """A compact, observed-only chat record; raw model prose is not saved here."""
    changed = result.get("changed_files", []) if isinstance(result, dict) else []
    checks = result.get("checks", []) if isinstance(result, dict) else []
    reason = result.get("reason") if isinstance(result, dict) else None
    parts = [f"Run {run_id} finished with status: {status}."]
    if changed:
        parts.append("Recorded changed files: " + ", ".join(str(path) for path in changed[:20]) + ".")
    if checks:
        parts.append(f"Recorded checks: {len(checks)}.")
    if reason:
        parts.append("Reason: " + str(reason)[:500])
    return " ".join(parts)


def _parse_event(line: str) -> dict | None:
    """Return the structured engine event of one supervisor log line, if it carries one."""
    if not line.startswith("REAPER_EVENT:"):
        return None
    try:
        event = json.loads(line[len("REAPER_EVENT:"):].strip())
    except (TypeError, ValueError):
        return None
    if not isinstance(event, dict) or not isinstance(event.get("type"), str):
        return None
    return event


def _terminal_event(run: dict, engine_status: str | None) -> dict | None:
    """Return the API's terminal event when the engine reported none or a different status.

    The API status is authoritative (cancellation, timeout, a missing result), so both
    the live stream and the persisted replay end with the same terminal event.
    """
    if engine_status == run["status"]:
        return None
    try:
        timestamp = datetime.fromisoformat(run["finished_at"]).timestamp()
    except (TypeError, ValueError):
        timestamp = None
    return {"type": "run_completed", "timestamp": timestamp, "api_run_id": run["run_id"], "status": run["status"],
            "result": run["result"], "exit_code": run["exit_code"], "source": "api"}


def _persist_events(entry: dict) -> None:
    """Persist one supervisor process's structured events once, after it has finished.

    A recovered run appends its events after those of the earlier process.
    """
    run_id = entry["run_id"]
    try:
        lines = Path(entry["log_path"]).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    sequence = _store.last_event_sequence(run_id)
    engine_status = None
    for line in lines:
        event = _parse_event(line)
        if event is None:
            continue
        if event["type"] == "run_completed":
            engine_status = event.get("status")
        sequence += 1
        _store.record_event(run_id, sequence, event)
    terminal = _terminal_event(entry, engine_status)
    if terminal is not None:
        _store.record_event(run_id, sequence + 1, terminal)


def _watch(run_id: str, proc: subprocess.Popen) -> None:
    global _active
    code = proc.wait()
    with _lock:
        entry = _runs[run_id]
        try:
            log = Path(entry["log_path"]).read_text(encoding="utf-8", errors="replace")
            results = [line.split("RUN_RESULT:", 1)[1].strip() for line in log.splitlines() if line.startswith("RUN_RESULT:")]
            result = json.loads(results[-1]) if results else None
        except (OSError, ValueError, json.JSONDecodeError):
            result = None
        entry["result"] = result
        entry["exit_code"] = code
        entry["finished_at"] = _utc()
        if entry["status"] == "cancelling":
            entry["status"] = "cancelled"
        elif result is not None:
            entry["status"] = result.get("status", "failed")
        elif code == 2:
            entry["status"] = "timed_out"
        elif result is None:
            entry["status"] = "interrupted"
            entry["result"] = {"status": "interrupted", "reason": "Engine exited without a terminal result"}
        else:
            entry["status"] = "failed"
        entry["result"] = _with_run_usage(entry, entry["result"])
        if _active == run_id:
            _active = None
        _procs.pop(run_id, None)
        try:
            _store.complete_run(run_id, status=entry["status"], finished_at=entry["finished_at"],
                                exit_code=code, result=entry["result"])
            _persist_events(entry)
            if entry.get("conversation_id"):
                _store.add_message(
                    entry["conversation_id"], role="assistant",
                    content=_terminal_summary(run_id, entry["status"], entry["result"]), run_id=run_id,
                    metadata={"status": entry["status"], "result": entry["result"]},
                )
            _store.remember_verified_result(entry)
        except StorageError as exc:
            # The engine outcome remains authoritative even if its history cannot be saved.
            entry["storage_error"] = str(exc)
    project_id = entry.get("project_id")
    if project_id:
        try:
            project = _store.get_project(project_id)
            if _is_coding(project):
                refresh_project_index(_store, project)
        except (RepositoryIndexError, StorageError) as exc:
            entry["index_error"] = str(exc)
    _finish_task(entry)


@app.get("/health")
def health():
    return {"service": "reaper-ai", "status": "ok", "interrupted_runs": _interrupted_on_startup,
            "storage_error": _startup_storage_error}


def _global_endpoint(provider_id: str) -> str | None:
    """The endpoint saved under Settings > Model providers (only local providers' endpoints are editable)."""
    try:
        return _store.provider_endpoints().get(provider_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc


def _provider_or_422(provider_id: str, endpoint: str | None = None, *, auth: str | None = None,
                     credential: bool = False, account: str | None = None):
    """Resolve a configured provider; unknown IDs, bad endpoints and missing credentials fail explicitly.

    Endpoint order: the given (project or run) endpoint, the global provider setting, then the
    provider's own default (Ollama: ``REAPER_OLLAMA_URL``, then http://127.0.0.1:11434; OpenAI-compatible
    local servers: http://127.0.0.1:1234/v1).
    ``auth`` is OpenAI's authentication method; ChatGPT requires a sign-in with granted plan usage
    and never uses an API key instead.
    """
    try:
        provider = get_provider(provider_id, endpoint or _global_endpoint(provider_id), auth)
        if credential:
            credential_environment(provider_id, auth)
            if getattr(provider, "auth_method", None) == "chatgpt":
                _chatgpt_ready(account)
    except ProviderError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return provider


# --- Local OpenAI-compatible servers (L15): token bound to one endpoint ------------------------------
_LOCAL = OpenAICompatibleProvider


def _local_token_binding(source: str | None) -> str | None:
    """The endpoint a configured local token belongs to (non-secret), or None when it is unbound.

    A token saved through the GUI is bound to the endpoint chosen when it was saved (``provider_settings``);
    a token from ``OPENAI_COMPATIBLE_API_KEY`` is bound by ``REAPER_OPENAI_COMPATIBLE_TOKEN_ENDPOINT``.
    Changing an endpoint never moves the binding, so a token never follows the configuration to another server.
    """
    if source == "credential_store":
        try:
            value = _store.provider_registration(_LOCAL.provider_id).get("token_endpoint")
        except StorageError as exc:
            raise _storage_failure(exc) from exc
    elif source == "environment":
        value = os.environ.get(_LOCAL.token_endpoint_env, "").strip() or None
    else:
        return None
    try:
        return validate_endpoint(_LOCAL.provider_id, value) if isinstance(value, str) and value else None
    except ProviderError:
        return None


def _local_token(endpoint: str) -> tuple[str | None, str | None]:
    """The local token for exactly this resolved endpoint and its non-secret reference, else (None, None)."""
    status = credential_status(_LOCAL.credential_env)
    if not status["configured"] or _local_token_binding(status["source"]) != endpoint:
        return None, None
    try:
        token = credential(_LOCAL.credential_env)
    except ProviderError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return (token, f"{status['source']}:{_LOCAL.credential_env}@{endpoint}") if token else (None, None)


def _chatgpt_ready(account: str | None = None) -> str:
    """A run with ChatGPT plan usage needs a sign-in that granted chatgpt.tokens.use.direct.

    Returns the connected account (ID-token subject). ``account`` is the account a recorded run
    started with: recovery never continues on another account's plan.
    """
    try:
        tokens = chatgpt_auth.load_tokens()
    except chatgpt_auth.ChatGPTAuthError as exc:
        raise ProviderError("openai", "configuration", str(exc)) from exc
    if tokens is None:
        raise ProviderError("openai", "configuration", "Not signed in with ChatGPT: sign in under Settings > "
                            "Model providers > OpenAI (no automatic switch to an API key)")
    if chatgpt_auth.PLAN_SCOPE not in chatgpt_auth.granted_scopes(tokens):
        raise ProviderError("openai", "configuration", "ChatGPT plan usage was not granted: sign in again and "
                            "allow ChatGPT plan usage (no automatic switch to an API key)")
    if account and tokens.get("sub") != account:
        raise ProviderError("openai", "configuration", "This run was started with another ChatGPT account than the "
                            "one connected now; sign in with that account again to resume it (no account switch)")
    return tokens.get("sub") or ""


def _chatgpt_account() -> str:
    try:
        return _chatgpt_ready()
    except ProviderError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _installed_models(provider_id: str = DEFAULT_PROVIDER, endpoint: str | None = None,
                      auth: str | None = None, account: dict | None = None, key: str | None = None) -> list[str]:
    # The run's provider and endpoint list the models; the engine child uses the same configuration.
    # ``account`` receives the account the cloud provider's response named (API keys, L12);
    # ``key`` is the API key the run's engine will receive, so both use the same credential.
    provider = _provider_or_422(provider_id, endpoint, auth=auth)
    if key:
        provider.pinned_key = key
    try:
        models = provider.list_models()
    except ProviderError as exc:
        # A missing credential is a local configuration error; everything else is the provider's.
        status = 422 if exc.kind == "configuration" else 503
        raise HTTPException(status_code=status, detail=f"{provider.label} models unavailable: {exc}") from exc
    if account is not None:
        account["organization"] = getattr(provider, "account_reference", None)
        account["capabilities"] = getattr(provider, "capabilities", None) or {}
    return models


def _run_models(provider_id: str, endpoint: str | None, auth: str | None,
                credentials: dict[str, str] | None = None) -> tuple[list[str], str | None, dict]:
    """The model list a run is checked against, and the API key's confirmed account.

    Plan-funded runs check the ChatGPT account's list; their account is the ID-token subject.
    For API keys the free model-list request names the organization that owns the key
    (``openai-organization``) and, for Anthropic, also the workspace it resolved to
    (``anthropic-organization-id`` + ``anthropic-workspace-id``, stored as ``org/workspace``);
    None when not (fully) reported, and for Ollama. ``credentials`` is the run's credential
    environment: the list is requested with exactly the key the engine receives. The third value
    holds the per-model capabilities the list reported (Anthropic), empty when none.
    """
    if auth == "chatgpt":
        return _installed_models(provider_id, endpoint, auth), None, {}
    account: dict = {}
    key = next(iter((credentials or {}).values()), None)
    models = _installed_models(provider_id, endpoint, account=account, key=key)
    return models, account.get("organization"), account.get("capabilities") or {}


def _check_reported_capabilities(model: str, options: dict, capabilities: dict) -> None:
    """Refuse a run whose parameters the provider's model list reports as unsupported (L07, B0).

    Covers settings saved before the GUI guard or through the API: they would otherwise start a
    run that the provider rejects on its first call. Unreported capabilities stay allowed.
    """
    caps = capabilities.get(model) if isinstance(capabilities.get(model), dict) else {}
    problems = [f"{group} {options[group]!r}" for group in ("effort", "thinking")
                if group in options and (caps.get(group) or {}).get(options[group]) is False]
    limit = caps.get("max_tokens")
    if isinstance(limit, int) and isinstance(options.get("max_tokens"), int) and options["max_tokens"] > limit:
        problems.append(f"max_tokens {options['max_tokens']} (reported maximum {limit})")
    if problems:
        raise HTTPException(status_code=422, detail=f"Model {model} does not support {', '.join(problems)} according "
                            "to the provider's model list; change the project's model parameters (nothing was sent)")


def _run_credentials(provider_id: str, auth: str | None) -> dict[str, str]:
    """The run's credential, read once for the identity check and the engine environment."""
    try:
        return credential_environment(provider_id, auth)
    except ProviderError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _check_run_organization(entry: dict, organization: str | None) -> None:
    """Recovery of an API-key run continues only on the organization it started with (v1.2.4, L12).

    The key itself may have been replaced (a new key of the same organization is fine); a key of
    another organization, or a key whose organization cannot be confirmed, would silently move the
    run's billing, so recovery refuses instead of switching.
    """
    recorded = entry.get("provider_account")
    provider_id = entry.get("provider") or DEFAULT_PROVIDER
    if entry.get("provider_auth") == "chatgpt" or provider_id not in _API_KEY_PROVIDERS:
        return
    if not recorded:
        # Runs from before v1.2.4, or whose provider reported no (complete) identity at start: the
        # account that paid for them is unknown and is never assumed to be the configured one.
        raise HTTPException(status_code=422, detail="This run has no confirmed API account (started before v1.2.4 "
                            "or without the provider's organization report); resuming it could bill another "
                            "organization or workspace. Start a new run instead (no account switch)")
    if organization == recorded:
        return
    found = f"the configured API key belongs to {organization}" if organization else \
        "the account of the configured API key could not be confirmed"
    raise HTTPException(status_code=422, detail=f"This run was started with an API key of {recorded}; "
                        f"{found}. Configure a key of that organization (and workspace) to resume it, "
                        "or start a new run (no account switch)")


def _local_run_credentials(entry: dict) -> dict[str, str]:
    """Recovery of a local OpenAI-compatible run with exactly its recorded authentication (L15).

    A run without a token resumes without one, even if a token is bound to its endpoint now; a run with a
    token resumes only with a token of the same reference bound to the same recorded endpoint. Otherwise
    recovery is refused and the checkpoint stays as it is.
    """
    endpoint = entry.get("provider_endpoint") or ""
    if entry.get("provider_auth") != _LOCAL.token_auth:
        return {}
    token, reference = _local_token(endpoint)
    if token is None or reference != entry.get("provider_account"):
        raise HTTPException(status_code=422, detail=f"This run used a local token bound to {endpoint}; no token with "
                            "that binding is configured now. Configure it for that endpoint to resume, or start a "
                            "new run (the checkpoint is kept; no token is sent to another endpoint)")
    return {_LOCAL.credential_env: token}


# Providers whose runs are paid with an API key and bound to the key's account for recovery.
_API_KEY_PROVIDERS = (OpenAIProvider.provider_id, "anthropic")


def _engine_environment(provider_id: str, endpoint: str | None, model: str, model_options: dict,
                        auth: str | None = None, account: str | None = None,
                        credentials: dict[str, str] | None = None) -> dict[str, str]:
    """Supervisor and engine environment with the run's own model configuration.

    The API environment no longer holds provider credentials; only the credential of the
    run's provider is added, so other providers' keys never reach the run's processes.
    Sign in with ChatGPT adds no credential at all: the engine reads its OAuth tokens from the
    credential store, and the run has no API key to fall back to.
    """
    env = os.environ.copy()
    auth = validate_auth(provider_id, auth)
    # The credential read for the run's identity check, when given; never a second, later read.
    env.update(credential_environment(provider_id, auth) if credentials is None else credentials)
    if auth == "chatgpt":
        env.pop(OpenAIProvider.credential_env, None)
    env["REAPER_PROVIDER"] = provider_id
    env.pop("REAPER_PROVIDER_ENDPOINT", None)
    env.pop("REAPER_PROVIDER_AUTH", None)
    env.pop("REAPER_PROVIDER_ACCOUNT", None)
    if auth:
        env["REAPER_PROVIDER_AUTH"] = auth
    if auth == "chatgpt" and account:
        env["REAPER_PROVIDER_ACCOUNT"] = account
    if endpoint:
        env["REAPER_PROVIDER_ENDPOINT"] = endpoint
    env["REAPER_MODEL"] = model
    env["REAPER_MODEL_OPTIONS"] = json.dumps(model_options, separators=(",", ":"))
    return env


@app.get("/models")
def get_models(provider: str | None = None, project_id: str | None = None, endpoint: str | None = None,
               auth: str | None = None):
    """Models of the default provider, of ``provider`` (optionally at an unsaved ``endpoint``), or of a project.

    Listing models never generates anything. Anthropic also reports per-model limits and the
    thinking types and effort levels each model supports (``capabilities``). For OpenAI, ``auth``
    selects the list: the API key's models or the signed-in ChatGPT account's models.
    """
    if project_id:
        if endpoint:
            raise HTTPException(status_code=422, detail="endpoint cannot be combined with project_id")
        project = _project_or_404(project_id)
        if provider is not None and provider != project["provider"]:
            raise HTTPException(status_code=422, detail="provider does not match the project's provider")
        provider, endpoint = project["provider"], project.get("provider_endpoint")
        auth = auth or project.get("provider_auth")
    provider = provider or DEFAULT_PROVIDER
    resolved = _provider_or_422(provider, endpoint, auth=auth)
    if getattr(resolved, "auth_method", None) == "chatgpt":
        try:
            _chatgpt_ready()
        except ProviderError as exc:
            raise HTTPException(status_code=422, detail=f"OpenAI models unavailable: {exc}") from exc
    if provider == _LOCAL.provider_id:
        # Only a token bound to exactly this endpoint is sent; a request's own auth value is ignored.
        resolved.token_mode, (resolved.pinned_key, _) = None, _local_token(resolved.base_url)
    try:
        models = resolved.list_models()
    except ProviderError as exc:
        status = 422 if exc.kind == "configuration" else 503
        raise HTTPException(status_code=status, detail=f"{resolved.label} models unavailable: {exc}") from exc
    return {"provider": provider, "endpoint": resolved.base_url, "models": models,
            "capabilities": getattr(resolved, "capabilities", {})}


# --- Global provider settings and API keys (L05) -------------------------------------------------

def _provider_class_or_404(provider_id: str) -> type:
    try:
        return provider_class(provider_id)
    except ProviderError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _provider_info(provider_id: str) -> dict:
    """Configuration and credential status of one provider; never a key."""
    cls = provider_class(provider_id)
    saved = _global_endpoint(provider_id)
    if provider_id == DEFAULT_PROVIDER:
        environment = os.environ.get("REAPER_OLLAMA_URL", "").strip()
        source = "settings" if saved else "environment" if environment else "default"
        endpoint = get_provider(provider_id, saved).base_url
    elif cls.location == "local":
        # L15: loopback only; a saved endpoint that no longer validates is reported, not used silently.
        try:
            endpoint, source = get_provider(provider_id, saved).base_url, "settings" if saved else "default"
        except ProviderError:
            endpoint, source = saved, "invalid"
    else:
        source, endpoint = "official", cls.official_endpoint
    info = {"provider": provider_id, "label": cls.label, "location": cls.location, "endpoint": endpoint,
            "endpoint_source": source, "endpoint_editable": cls.location == "local", "auth": cls.auth}
    if cls.credential_env:
        info["credential"] = {**credential_status(cls.credential_env),
                              "optional": bool(getattr(cls, "credential_optional", False))}
    if hasattr(cls, "default_endpoint"):
        info["default_endpoint"] = cls.default_endpoint
    if provider_id == _LOCAL.provider_id:
        # L15: the endpoint the local token is bound to (non-secret); runs elsewhere send no token.
        info["token_endpoint"] = _local_token_binding(info["credential"]["source"])
        info["billing_label"] = "Local endpoint – external API costs not calculated."
    # The parameter values the provider validates (L07), so the GUI offers exactly these.
    info["parameters"] = {key: list(getattr(cls, attr)) for key, attr in (
        ("reasoning_effort", "reasoning_efforts"), ("effort", "efforts"), ("thinking", "thinking_types"),
        ("thinking_display", "thinking_displays"), ("response_format", "response_formats")) if hasattr(cls, attr)}
    info["defaults"] = dict(cls.default_options)
    if provider_id == OpenAIProvider.provider_id:
        # L09: API key or Sign in with ChatGPT; parameters and billing differ per method.
        info["auth_methods"] = list(cls.auth_methods)
        info["options_by_auth"] = {key: list(value) for key, value in cls.options_by_auth.items()}
        info["billing_by_auth"] = dict(cls.billing_by_auth)
        info["chatgpt"] = _chatgpt_status()
    return info


# --- Sign in with ChatGPT (L09) ------------------------------------------------------------------
# The browser sign-in runs on its own loopback listener (chatgpt_auth.LoginFlow), not on this API:
# the API's Host validation and request guard stay unchanged. Starting, cancelling and signing out
# are state-changing requests and pass _request_guard like every other one.
_chatgpt_lock = threading.Lock()
_chatgpt_login: chatgpt_auth.LoginFlow | None = None


def _chatgpt_registration() -> dict:
    try:
        return _store.provider_registration(OpenAIProvider.provider_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc


def _chatgpt_status() -> dict:
    """Sign-in state without any token: account, plan-usage grant, and the pending sign-in."""
    registration = _chatgpt_registration()
    try:
        tokens, error = chatgpt_auth.load_tokens(), None
    except chatgpt_auth.ChatGPTAuthError as exc:
        tokens, error = None, str(exc)
    scopes = chatgpt_auth.granted_scopes(tokens)
    login = _chatgpt_login
    return {"available": credential_store.available(), "signed_in": tokens is not None,
            "plan_usage": tokens is not None and chatgpt_auth.PLAN_SCOPE in scopes, "scopes": scopes,
            "account": {key: registration[key] for key in ("email", "name") if registration.get(key)}
            if tokens is not None else {},
            "client_registered": bool(registration.get("client_id")),
            "connected_at": registration.get("connected_at") if tokens is not None else None,
            "first_use_acknowledged": bool(registration.get("first_use_acknowledged")),
            "login": {"status": login.status, "error": login.error} if login is not None else None,
            "usage_url": chatgpt_auth.USAGE_URL, "store_error": error}


def _chatgpt_or_409() -> None:
    if not credential_store.available():
        raise HTTPException(status_code=409, detail="Sign in with ChatGPT needs the Windows Credential Manager; "
                                                    "no operating-system credential store on this platform")


@app.get("/providers/openai/chatgpt")
def chatgpt_status():
    return _chatgpt_status()


@app.post("/providers/openai/chatgpt/login")
def chatgpt_login():
    """Start a browser sign-in; the page opens the returned URL after the user's click."""
    global _chatgpt_login
    _chatgpt_or_409()
    with _chatgpt_lock:
        if _chatgpt_login is not None:
            _chatgpt_login.cancel()
        registration = _chatgpt_registration()
        if not registration.get("host_id"):
            # Chosen and persisted once, before the first sign-in (ext_agent_host_id).
            registration["host_id"] = chatgpt_auth.new_host_id()
            _store.set_provider_registration(OpenAIProvider.provider_id, registration)

        def saved(updated: dict) -> None:
            current = _chatgpt_registration()
            _store.set_provider_registration(OpenAIProvider.provider_id, {**current, **updated})

        flow = chatgpt_auth.LoginFlow(registration, saved)
        try:
            url = flow.start()
        except chatgpt_auth.ChatGPTAuthError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        _chatgpt_login = flow
    return {"authorization_url": url, "expires_in": chatgpt_auth.LOGIN_TIMEOUT_SECONDS}


@app.post("/providers/openai/chatgpt/login/cancel")
def chatgpt_login_cancel():
    with _chatgpt_lock:
        if _chatgpt_login is not None:
            _chatgpt_login.cancel()
    return _chatgpt_status()


class ChatGPTLogoutRequest(BaseModel):
    # Also forget the issued client and account, so another ChatGPT account can sign in next.
    forget_account: bool = False


@app.post("/providers/openai/chatgpt/logout")
def chatgpt_logout(request: ChatGPTLogoutRequest):
    """Revoke the refresh token at OpenAI and remove the local tokens; the host ID stays."""
    _chatgpt_or_409()
    try:
        confirmed = chatgpt_auth.revoke_and_clear()
    except chatgpt_auth.ChatGPTAuthError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    registration = _chatgpt_registration()
    if request.forget_account:
        registration = {"host_id": registration["host_id"]} if registration.get("host_id") else {}
    else:
        registration["plan_usage"] = None
    try:
        _store.set_provider_registration(OpenAIProvider.provider_id, registration)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    return {**_chatgpt_status(), "revocation_confirmed": confirmed}


@app.post("/providers/openai/chatgpt/acknowledge")
def chatgpt_acknowledge():
    """The user saw the one-time notice that eligible usage uses their ChatGPT plan."""
    registration = _chatgpt_registration()
    registration["first_use_acknowledged"] = True
    try:
        _store.set_provider_registration(OpenAIProvider.provider_id, registration)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    return _chatgpt_status()


@app.get("/providers")
def list_providers():
    """Global provider configuration for the settings dialog: endpoints and credential status only."""
    return {"providers": [_provider_info(provider_id) for provider_id in PROVIDER_IDS],
            "credential_store": {"available": credential_store.available(), "name": credential_store.STORE_NAME},
            "credential_priority": ["credential_store", "environment"],
            "endpoint_priority": ["project", "settings", "environment", "default"]}


class ProviderSettingsRequest(BaseModel):
    # "" returns to the default (Ollama: REAPER_OLLAMA_URL, then http://127.0.0.1:11434).
    endpoint: str = Field(max_length=2_000)


@app.put("/providers/{provider_id}/settings")
def update_provider_settings(provider_id: str, request: ProviderSettingsRequest):
    """Set the global default endpoint; projects with their own endpoint and recorded runs are unaffected."""
    _provider_class_or_404(provider_id)
    if not _is_local_provider(provider_id):
        raise HTTPException(status_code=422, detail="Cloud providers use their official endpoint; it cannot be changed")
    try:
        endpoint = validate_endpoint(provider_id, request.endpoint)
        _store.set_provider_endpoint(provider_id, endpoint)
    except ProviderError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    return _provider_info(provider_id)


def _credential_name(provider_id: str) -> str:
    cls = _provider_class_or_404(provider_id)
    name = cls.credential_env
    if not name:
        raise HTTPException(status_code=422, detail=f"{cls.label} needs no credential")
    if not credential_store.available():
        raise HTTPException(status_code=409, detail=f"No operating-system credential store on this platform; set {name}")
    return name


@app.put("/providers/{provider_id}/credential")
async def save_provider_credential(provider_id: str, request: Request):
    """Save or replace an API key in the OS credential store. The key is never returned or logged.

    The body is parsed here instead of by a model, so a validation error cannot echo the key.
    New runs, model lists, and recoveries read it at their start; running runs keep their key.
    """
    name = _credential_name(provider_id)
    try:
        body = await request.json()
    except ValueError:
        body = None
    key = body.get("api_key") if isinstance(body, dict) else None
    if not isinstance(key, str) or not key.strip():
        raise HTTPException(status_code=422, detail="api_key must be a non-empty string")
    key = key.strip()
    if len(key) > credential_store.MAX_SECRET_CHARS or any(ch.isspace() or not ch.isprintable() for ch in key):
        raise HTTPException(status_code=422, detail="api_key must be at most 1000 printable characters without spaces")
    binding = None
    if provider_id == _LOCAL.provider_id:
        # L15: the token belongs to one endpoint: the given one, else the current global endpoint.
        try:
            raw = body.get("endpoint") if isinstance(body.get("endpoint"), str) and body["endpoint"].strip() else None
            binding = get_provider(provider_id, raw or _global_endpoint(provider_id)).base_url
        except ProviderError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        credential_store.write(name, key)
        if binding:
            _store.set_provider_registration(provider_id, {**_store.provider_registration(provider_id),
                                                           "token_endpoint": binding})
    except credential_store.CredentialStoreError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    return _provider_info(provider_id)


@app.delete("/providers/{provider_id}/credential")
def delete_provider_credential(provider_id: str):
    """Remove the saved key; an environment variable, if set, becomes the source for new runs."""
    name = _credential_name(provider_id)
    try:
        credential_store.delete(name)
        if provider_id == _LOCAL.provider_id:
            registration = _store.provider_registration(provider_id)
            registration.pop("token_endpoint", None)
            _store.set_provider_registration(provider_id, registration)
    except credential_store.CredentialStoreError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    return _provider_info(provider_id)


def _validated_provider_options(provider_id: str, options: dict, auth: str | None = None) -> dict:
    try:
        provider = get_provider(provider_id, auth=auth)
        return provider.model_options(options) if provider_id == OpenAIProvider.provider_id \
            else provider.validate_options(options)
    except ProviderError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class ProjectRequest(BaseModel):
    workspace: str = Field(min_length=1)


# Ollama decision parameter ranges: one rule set with the qualification suite (OllamaProvider.option_limits).
_OLLAMA_LIMITS = OllamaProvider.option_limits


class ProjectCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    # "coding" requires a workspace; "chat" is a general conversation project without one.
    kind: Literal["coding", "chat"] = "coding"
    workspace: str | None = Field(default=None, min_length=1, max_length=10_000)
    description: str | None = Field(default=None, max_length=4_000)
    system_prompt: str = Field(default="", max_length=12_000)
    model: str = Field(default="qwen3.8-q5:latest", min_length=1, max_length=200)
    temperature: float = Field(default=0.0, **_OLLAMA_LIMITS["temperature"])
    top_p: float = Field(default=0.9, **_OLLAMA_LIMITS["top_p"])
    top_k: int = Field(default=40, **_OLLAMA_LIMITS["top_k"])
    num_ctx: int = Field(default=16_384, **_OLLAMA_LIMITS["num_ctx"])
    mcp_servers: list[str] = Field(default_factory=list, max_length=200)
    # Model provider and optional endpoint (default: the provider's own, e.g. REAPER_OLLAMA_URL).
    provider: str = Field(default=DEFAULT_PROVIDER, min_length=1, max_length=64)
    provider_endpoint: str | None = Field(default=None, max_length=2_000)
    # Provider-specific model parameters (OpenAI: max_output_tokens, reasoning_effort, temperature, top_p;
    # Anthropic: max_tokens, effort, thinking, thinking_display).
    provider_options: dict[str, Any] = Field(default_factory=dict)
    # OpenAI authentication (L09): api_key (default) or chatgpt; other providers have none.
    provider_auth: str | None = Field(default=None, max_length=32)
    # Default run time budget for runs and tasks started from the GUI.
    run_timeout_seconds: int = Field(default=660, ge=1, le=3600)


class ProjectUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    workspace: str | None = Field(default=None, min_length=1, max_length=10_000)
    description: str | None = Field(default=None, max_length=4_000)
    system_prompt: str | None = Field(default=None, max_length=12_000)
    model: str | None = Field(default=None, min_length=1, max_length=200)
    temperature: float | None = Field(default=None, **_OLLAMA_LIMITS["temperature"])
    top_p: float | None = Field(default=None, **_OLLAMA_LIMITS["top_p"])
    top_k: int | None = Field(default=None, **_OLLAMA_LIMITS["top_k"])
    num_ctx: int | None = Field(default=None, **_OLLAMA_LIMITS["num_ctx"])
    mcp_servers: list[str] | None = Field(default=None, max_length=200)
    provider: str | None = Field(default=None, min_length=1, max_length=64)
    # "" returns to the provider's default endpoint.
    provider_endpoint: str | None = Field(default=None, max_length=2_000)
    provider_options: dict[str, Any] | None = None
    # OpenAI authentication (L09): api_key or chatgpt.
    provider_auth: str | None = Field(default=None, max_length=32)
    run_timeout_seconds: int | None = Field(default=None, ge=1, le=3600)


class EditorFileRequest(BaseModel):
    path: str = Field(min_length=1, max_length=10_000)
    content: str = Field(max_length=500_000)
    expected_hash: str = Field(min_length=1, max_length=128)


def _validate_workspace(workspace: str) -> Path:
    # Workspace must be explicitly supplied as an absolute path, not a path
    # relative to the API process or the current user directory.
    candidate = Path(workspace).expanduser()
    if not candidate.is_absolute():
        raise HTTPException(status_code=422, detail="Workspace must be an absolute path")
    root = candidate.resolve()
    if not root.is_dir():
        raise HTTPException(status_code=422, detail="Workspace directory does not exist")
    return root


def _chat_workspace() -> Path:
    """Scratch directory for general chats, which have no project workspace.

    The unchanged engine still needs a working directory; general chats use one
    in the application data directory, never a user project.
    """
    root = _store.path.parent / "chat-workspace"
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=503, detail=f"Chat workspace unavailable: {exc}") from exc
    return root.resolve()


def _is_coding(project: dict | None) -> bool:
    return project is not None and project.get("kind", "coding") == "coding"


def _mcp_failure(exc: mcp_client.MCPClientError) -> HTTPException:
    return HTTPException(status_code=422, detail=str(exc))


def _validate_mcp_selection(server_ids: list[str]) -> list[str]:
    """A project stores only IDs of servers that exist in the global mcp.json."""
    try:
        _, servers = mcp_client._configuration()
    except mcp_client.MCPClientError as exc:
        raise _mcp_failure(exc) from exc
    unknown = [item for item in server_ids if item not in servers]
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown MCP server(s): {', '.join(unknown)}")
    return list(dict.fromkeys(server_ids))


def _mcp_environment(env: dict[str, str], project: dict | None) -> None:
    # Project runs see only their selected servers; legacy runs keep all enabled servers.
    if project is not None:
        env[mcp_client.SELECTION_ENV] = json.dumps(project.get("mcp_servers") or [])
    else:
        env.pop(mcp_client.SELECTION_ENV, None)


@app.post("/projects/validate")
def validate_project(request: ProjectRequest):
    root = _validate_workspace(request.workspace)
    return {"workspace": str(root), "valid": True}


def _project_or_404(project_id: str) -> dict:
    try:
        project = _store.get_project(project_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    if project is None:
        raise HTTPException(status_code=404, detail="Unknown project")
    return project


def _coding_project_or_409(project_id: str) -> dict:
    """Workspace features (index, files, Git changes) exist only for coding projects."""
    project = _project_or_404(project_id)
    if not _is_coding(project):
        raise HTTPException(status_code=409, detail="General chat projects have no workspace")
    return project


@app.get("/projects")
def list_projects():
    try:
        return {"projects": _store.list_projects()}
    except StorageError as exc:
        raise _storage_failure(exc) from exc


@app.post("/projects", status_code=201)
def create_project(request: ProjectCreateRequest):
    if request.kind == "coding":
        if not request.workspace:
            raise HTTPException(status_code=422, detail="A coding project requires a workspace")
        workspace = str(_validate_workspace(request.workspace))
    else:
        workspace = ""
    servers = _validate_mcp_selection(request.mcp_servers)
    provider = _provider_or_422(request.provider, request.provider_endpoint, auth=request.provider_auth)
    endpoint = validate_endpoint(request.provider, request.provider_endpoint)
    auth = getattr(provider, "auth_method", None)
    options = _validated_provider_options(request.provider, request.provider_options, auth)
    try:
        return _store.create_project(**{**request.model_dump(), "workspace": workspace, "mcp_servers": servers,
                                        "provider_endpoint": endpoint, "provider_options": options,
                                        "provider_auth": auth})
    except StorageError as exc:
        raise _storage_failure(exc) from exc


@app.get("/projects/{project_id}")
def get_project(project_id: str):
    return _project_or_404(project_id)


_USAGE_GROUPS = ("provider", "model", "auth", "billing")


@app.get("/projects/{project_id}/usage")
def get_project_usage(project_id: str):
    """L08: recorded provider usage of the project, per provider configuration and per task.

    Only reported values are summed; ``complete`` false means the known sums may be incomplete
    (unreported usage, interrupted calls, or runs from before per-call recording). ``cost`` holds the
    calculated API consumption value (L14) and ``budget`` the project budget.
    """
    project = _project_or_404(project_id)
    try:
        summary = _store.usage_summary(project_id=project_id, group_by=_USAGE_GROUPS)
        tasks = {task["task_id"]: task["title"] for task in _store.list_tasks(project_id)}
        by_task = _store.usage_summary(project_id=project_id, group_by=("task_id",))["groups"] if tasks else []
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    summary["tasks"] = [{**group, "title": tasks[group["key"]["task_id"]]} for group in by_task
                        if group["key"]["task_id"] in tasks]
    try:
        summary["budget"] = _store.budget_status(project_id=project_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    return {"project_id": project["project_id"], **summary}


@app.patch("/projects/{project_id}")
def update_project(project_id: str, request: ProjectUpdateRequest):
    existing = _project_or_404(project_id)
    changes = request.model_dump(exclude_unset=True)
    if not _is_coding(existing):
        if changes.get("workspace"):
            raise HTTPException(status_code=422, detail="General chat projects have no workspace")
        changes.pop("workspace", None)
    if "workspace" in changes:
        changes["workspace"] = str(_validate_workspace(changes["workspace"]))
    if changes.get("mcp_servers") is not None:
        changes["mcp_servers"] = _validate_mcp_selection(changes["mcp_servers"])
    if changes.get("provider") is not None or changes.get("provider_endpoint") is not None:
        provider_id = changes.get("provider") or existing["provider"]
        if (provider_id != existing["provider"] and changes.get("provider_endpoint") is None
                and existing.get("provider_endpoint")):
            # L15: one provider's endpoint is never taken over by another (e.g. Ollama -> OpenAI-compatible).
            raise HTTPException(status_code=422, detail="Switching the provider requires an explicit "
                                "provider_endpoint (\"\" for the new provider's default)")
        endpoint = changes["provider_endpoint"] if changes.get("provider_endpoint") is not None \
            else existing.get("provider_endpoint")
        _provider_or_422(provider_id, endpoint)
        if changes.get("provider_endpoint") is not None:
            changes["provider_endpoint"] = validate_endpoint(provider_id, endpoint) or ""
    if any(changes.get(key) is not None for key in ("provider", "provider_options", "provider_auth")):
        # Parameters must fit the resulting provider and authentication method; switching requires fitting ones.
        provider_id = changes.get("provider") or existing["provider"]
        auth = changes.get("provider_auth")
        if auth is None and provider_id == existing["provider"]:
            auth = existing.get("provider_auth")
        try:
            auth = validate_auth(provider_id, auth or None)
        except ProviderError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        changes["provider_auth"] = auth or ""
        options = changes["provider_options"] if changes.get("provider_options") is not None \
            else existing.get("provider_options") or {}
        changes["provider_options"] = _validated_provider_options(provider_id, options, auth)
    try:
        project = _store.update_project(project_id, **changes)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    if project is None:
        raise HTTPException(status_code=404, detail="Unknown project")
    return project


@app.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: str):
    _project_or_404(project_id)
    with _lock:
        active = _runs.get(_active) if _active else None
        if active is not None and active.get("project_id") == project_id and active.get("status") in {"running", "cancelling"}:
            raise HTTPException(status_code=409, detail=f"Project cannot be deleted while run {_active} is active")
    try:
        if not _store.delete_project(project_id):
            raise HTTPException(status_code=404, detail="Unknown project")
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    return Response(status_code=204)


@app.post("/projects/{project_id}/index")
def refresh_index(project_id: str):
    return _refresh_index(_coding_project_or_409(project_id))


@app.get("/projects/{project_id}/index")
def get_index_status(project_id: str):
    project = _coding_project_or_409(project_id)
    _refresh_index(project)
    try:
        return _store.index_status(project_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc


@app.get("/projects/{project_id}/index/files")
def get_index_files(project_id: str, query: str | None = None, language: str | None = None,
                    limit: int = 500):
    _refresh_index(_coding_project_or_409(project_id))
    try:
        return {"files": _store.list_index_files(project_id, query=query, language=language,
                                                   limit=max(1, min(limit, 2_000)))}
    except StorageError as exc:
        raise _storage_failure(exc) from exc


@app.get("/projects/{project_id}/index/symbols")
def get_index_symbols(project_id: str, name: str = "", path: str | None = None, limit: int = 100):
    _refresh_index(_coding_project_or_409(project_id))
    try:
        if path and not name:
            return {"symbols": _store.index_symbols_for_file(project_id, path)}
        return {"symbols": _store.find_index_symbols(project_id, name, path=path,
                                                       limit=max(1, min(limit, 1_000)))}
    except StorageError as exc:
        raise _storage_failure(exc) from exc


@app.get("/projects/{project_id}/index/imports")
def get_index_imports(project_id: str, path: str | None = None):
    _refresh_index(_coding_project_or_409(project_id))
    try:
        return {"imports": _store.index_imports(project_id, path)}
    except StorageError as exc:
        raise _storage_failure(exc) from exc


@app.get("/projects/{project_id}/index/top-python-files")
def get_top_python_files(project_id: str):
    _refresh_index(_coding_project_or_409(project_id))
    try:
        return {"files": _store.top_python_files_by_symbols(project_id, limit=5)}
    except StorageError as exc:
        raise _storage_failure(exc) from exc


@app.get("/projects/{project_id}/files/content")
def get_project_file(project_id: str, path: str):
    """Read a project text file for the browser editor with its source hash."""
    project = _coding_project_or_409(project_id)
    result = tools.read_file(project["workspace"], path, max_chars=500_000)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "File cannot be read as UTF-8 text"))
    return result


@app.put("/projects/{project_id}/files/content")
def save_project_file(project_id: str, request: EditorFileRequest):
    """Save one editor file only when it still matches the displayed hash."""
    project = _coding_project_or_409(project_id)
    result = tools.write_file(project["workspace"], request.path, request.content,
                              expected_hash=request.expected_hash)
    if not result.get("ok"):
        detail = result.get("error", "File could not be saved")
        status = 409 if "conflict" in detail.casefold() else 400
        raise HTTPException(status_code=status, detail=detail)
    if result.get("changed"):
        _refresh_index(project)
    return result


@app.get("/projects/{project_id}/changes/refs")
def get_project_change_refs(project_id: str):
    """List local commits and tags available for historical comparisons (read-only)."""
    project = _coding_project_or_409(project_id)
    result = tools.git_refs(project["workspace"])
    if not result.get("ok"):
        raise HTTPException(status_code=500, detail=f"Git refs failed: {result.get('error', '')}")
    return result


def _change_mode(mode: str, ref: str | None) -> None:
    if mode not in {"worktree", "commit", "release"}:
        raise HTTPException(status_code=422, detail="mode must be worktree, commit, or release")
    if mode != "worktree" and not ref:
        raise HTTPException(status_code=422, detail="ref is required for commit and release comparisons")


@app.get("/projects/{project_id}/changes")
def get_project_changes(project_id: str, mode: str = "worktree", ref: str | None = None,
                        untracked: bool = True, worktree: bool = False):
    """List changed files of a read-only Git comparison (working tree, commit, or tag)."""
    project = _coding_project_or_409(project_id)
    _change_mode(mode, ref)
    result = tools.git_changes(project["workspace"], mode, ref, untracked=untracked,
                               include_worktree=worktree)
    if not result.get("ok"):
        error = result.get("error", "")
        raise HTTPException(status_code=404 if error.startswith("Unknown") else 500,
                            detail=error if error.startswith("Unknown") else f"Git comparison failed: {error}")
    return {**result, "mode": mode, "ref": ref}


@app.get("/projects/{project_id}/changes/diff")
def get_project_change_diff(project_id: str, path: str, mode: str = "worktree", ref: str | None = None,
                            worktree: bool = False):
    """Return one file's unified diff from the same read-only comparison."""
    project = _coding_project_or_409(project_id)
    _change_mode(mode, ref)
    result = tools.git_file_diff(project["workspace"], path, mode, ref, include_worktree=worktree)
    if not result.get("ok"):
        error = result.get("error", "Git diff failed")
        raise HTTPException(status_code=404 if error.startswith(("Unknown", "File has no")) else 400,
                            detail=error)
    return result


# Git commit and push from the Diff tab. Both happen only on an explicit user
# action; the agent's own Git tools are unaffected.
class GitCommitRequest(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=10_000)
    message: str = Field(max_length=20_000)
    push: bool = False


def _git_failure(result: dict) -> None:
    """Validation problems become HTTP errors; Git's own failures are returned with their output."""
    if not result.get("ok") and "steps" not in result:
        raise HTTPException(status_code=400, detail=result.get("error", "Git command failed"))


@app.get("/projects/{project_id}/git")
def get_project_git_status(project_id: str):
    """Return branch, upstream, pending commits, and staged paths of the project repository."""
    project = _coding_project_or_409(project_id)
    result = tools.git_branch_status(project["workspace"])
    if not result.get("ok"):
        raise HTTPException(status_code=500, detail=f"Git status failed: {result.get('error', '')}")
    return result


@app.post("/projects/{project_id}/git/commit")
def commit_project_changes(project_id: str, request: GitCommitRequest):
    """Commit the selected changed files and optionally push the branch afterwards."""
    project = _coding_project_or_409(project_id)
    if not request.message.strip():
        raise HTTPException(status_code=422, detail="Commit message is required")
    result = tools.git_commit_files(project["workspace"], request.paths, request.message)
    _git_failure(result)
    if result["ok"] and request.push:
        pushed = tools.git_push(project["workspace"])
        result["pushed"] = pushed["ok"]
        result["steps"] = result["steps"] + pushed.get("steps", [])
        if not pushed["ok"] and "steps" not in pushed:
            result["push_error"] = pushed.get("error", "Push failed")
    return result


@app.post("/projects/{project_id}/git/push")
def push_project_branch(project_id: str):
    """Push the current branch to its configured remote."""
    project = _coding_project_or_409(project_id)
    result = tools.git_push(project["workspace"])
    _git_failure(result)
    return result


# P05: global MCP server management. Every change is written straight to the
# central mcp.json; the next run reads it, while a running run keeps the
# definitions it captured at start.
class MCPServerRequest(BaseModel):
    config: dict
    previous_id: str | None = Field(default=None, min_length=1, max_length=200)


class MCPServerStateRequest(BaseModel):
    enabled: bool


def _replace_project_mcp_id(old_id: str, new_id: str | None) -> None:
    """Keep project selections consistent when a global server is renamed or removed."""
    try:
        for project in _store.list_projects():
            selected = project.get("mcp_servers") or []
            if old_id in selected:
                updated = [new_id if item == old_id else item for item in selected if new_id or item != old_id]
                _store.update_project(project["project_id"], mcp_servers=list(dict.fromkeys(updated)))
    except StorageError as exc:
        raise _storage_failure(exc) from exc


@app.get("/mcp/servers")
def list_mcp_servers():
    try:
        return mcp_client.list_servers()
    except mcp_client.MCPClientError as exc:
        raise _mcp_failure(exc) from exc


@app.put("/mcp/servers/{server_id}")
def save_mcp_server(server_id: str, request: MCPServerRequest):
    try:
        server = mcp_client.save_server(server_id, request.config, previous_id=request.previous_id)
    except mcp_client.MCPClientError as exc:
        raise _mcp_failure(exc) from exc
    if request.previous_id and request.previous_id != server_id:
        _replace_project_mcp_id(request.previous_id, server_id)
    return {"id": server_id, "transport": mcp_client.transport(server), "enabled": not server.get("disabled"),
            "config": server}


@app.patch("/mcp/servers/{server_id}")
def set_mcp_server_state(server_id: str, request: MCPServerStateRequest):
    try:
        _, servers = mcp_client._configuration()
        if server_id not in servers:
            raise HTTPException(status_code=404, detail="Unknown MCP server")
        server = dict(servers[server_id])
        server.pop("disabled", None)
        if not request.enabled:
            server["disabled"] = True
        mcp_client.save_server(server_id, server)
    except mcp_client.MCPClientError as exc:
        raise _mcp_failure(exc) from exc
    return {"id": server_id, "enabled": request.enabled}


@app.delete("/mcp/servers/{server_id}", status_code=204)
def delete_mcp_server(server_id: str):
    try:
        if not mcp_client.delete_server(server_id):
            raise HTTPException(status_code=404, detail="Unknown MCP server")
    except mcp_client.MCPClientError as exc:
        raise _mcp_failure(exc) from exc
    _replace_project_mcp_id(server_id, None)
    return Response(status_code=204)


@app.post("/mcp/servers/{server_id}/test")
def test_mcp_server(server_id: str):
    try:
        return mcp_client.check_server(server_id)
    except mcp_client.MCPClientError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


class ConversationRequest(BaseModel):
    workspace: str | None = Field(default=None, max_length=10_000)
    model: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=200)
    project_id: str | None = Field(default=None, min_length=1, max_length=64)


class MemoryRequest(BaseModel):
    content: str = Field(min_length=1, max_length=2_000)
    workspace: str | None = Field(default=None, max_length=10_000)
    project_id: str | None = Field(default=None, min_length=1, max_length=64)


@app.get("/conversations")
def list_conversations(project_id: str | None = None, legacy: bool = False):
    # legacy=true lists only chats without a project (the "Legacy-Chats" view);
    # without it, all conversations are listed as before.
    try:
        if project_id is not None:
            _project_or_404(project_id)
        return {"conversations": _store.list_conversations(project_id=project_id,
                                                           legacy_only=legacy and project_id is None)}
    except StorageError as exc:
        raise _storage_failure(exc) from exc


@app.post("/conversations", status_code=201)
def create_conversation(request: ConversationRequest):
    workspace, model = request.workspace, request.model
    if request.project_id:
        project = _project_or_404(request.project_id)
        if _is_coding(project):
            root = _validate_workspace(project["workspace"])
            if workspace and _validate_workspace(workspace) != root:
                raise HTTPException(status_code=422, detail="Conversation workspace must match its project workspace")
            workspace, model = str(root), project["model"]
        else:
            if workspace:
                raise HTTPException(status_code=422, detail="General chat projects have no workspace")
            model = project["model"]
    try:
        return _store.create_conversation(workspace=workspace, model=model, title=request.title, project_id=request.project_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc


@app.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: str):
    try:
        conversation = _store.get_conversation_detail(conversation_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    if conversation is None:
        raise HTTPException(status_code=404, detail="Unknown conversation")
    return conversation


@app.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: str):
    if conversation_id in _active_conversation_ids():
        raise HTTPException(status_code=409, detail="Conversation has an active run")
    try:
        if not _store.delete_conversation(conversation_id):
            raise HTTPException(status_code=404, detail="Unknown conversation")
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    return Response(status_code=204)


@app.delete("/conversations", status_code=204)
def delete_all_conversations(project_id: str | None = None):
    try:
        conversations = _store.list_conversations(project_id=project_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    active = _active_conversation_ids()
    if any(item.get("id") in active for item in conversations):
        raise HTTPException(status_code=409, detail="A conversation has an active run")
    try:
        _store.delete_conversations(project_id=project_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    return Response(status_code=204)


@app.get("/projects/{project_id}/conversations")
def list_project_conversations(project_id: str):
    _project_or_404(project_id)
    try:
        return {"conversations": _store.list_conversations(project_id=project_id)}
    except StorageError as exc:
        raise _storage_failure(exc) from exc


@app.get("/memory")
def list_memory(workspace: str | None = None, project_id: str | None = None, limit: int = Query(default=20, ge=1, le=500)):
    try:
        if project_id is not None:
            _project_or_404(project_id)
        return {"memory": _store.list_memory(workspace, limit, project_id=project_id)}
    except StorageError as exc:
        raise _storage_failure(exc) from exc


@app.post("/memory", status_code=201)
def add_memory(request: MemoryRequest):
    workspace = str(_validate_workspace(request.workspace)) if request.workspace else None
    if request.project_id:
        project = _project_or_404(request.project_id)
        project_workspace = str(_validate_workspace(project["workspace"])) if _is_coding(project) else None
        if workspace and workspace != project_workspace:
            raise HTTPException(status_code=422, detail="Project knowledge workspace must match its project workspace")
        workspace = project_workspace
    try:
        return _store.add_memory(content=request.content, kind="user_decision", workspace=workspace,
                                 project_id=request.project_id, verification="user_confirmed")
    except StorageError as exc:
        raise _storage_failure(exc) from exc


@app.get("/projects/{project_id}/memory")
def list_project_memory(project_id: str, limit: int = Query(default=20, ge=1, le=500)):
    _project_or_404(project_id)
    try:
        return {"memory": _store.list_memory(limit=limit, project_id=project_id)}
    except StorageError as exc:
        raise _storage_failure(exc) from exc


@app.post("/projects/{project_id}/memory", status_code=201)
def add_project_memory(project_id: str, request: MemoryRequest):
    project = _project_or_404(project_id)
    try:
        return _store.add_memory(content=request.content, kind="user_decision", workspace=project["workspace"],
                                 project_id=project_id, verification="user_confirmed")
    except StorageError as exc:
        raise _storage_failure(exc) from exc


class MemoryUpdateRequest(BaseModel):
    content: str = Field(min_length=1, max_length=2_000)


def _update_memory(memory_id: int, project_id: str | None, request: MemoryUpdateRequest) -> dict:
    try:
        item = _store.update_memory(memory_id, request.content, project_id=project_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    if item is None:
        raise HTTPException(status_code=404, detail="Unknown knowledge entry")
    return item


def _delete_memory(memory_id: int, project_id: str | None) -> dict:
    try:
        deleted = _store.delete_memory(memory_id, project_id=project_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Unknown knowledge entry")
    return {"deleted": memory_id}


@app.patch("/memory/{memory_id}")
def update_memory(memory_id: int, request: MemoryUpdateRequest):
    """Edit global (legacy-chat) knowledge; project entries are edited through their project."""
    return _update_memory(memory_id, None, request)


@app.delete("/memory/{memory_id}")
def delete_memory(memory_id: int):
    return _delete_memory(memory_id, None)


@app.patch("/projects/{project_id}/memory/{memory_id}")
def update_project_memory(project_id: str, memory_id: int, request: MemoryUpdateRequest):
    _project_or_404(project_id)
    return _update_memory(memory_id, project_id, request)


@app.delete("/projects/{project_id}/memory/{memory_id}")
def delete_project_memory(project_id: str, memory_id: int):
    _project_or_404(project_id)
    return _delete_memory(memory_id, project_id)


@app.post("/runs", status_code=202)
def start_run(request: StartRequest):
    return _start_run(request)


def _start_run(request: StartRequest, queue_task: dict | None = None):
    """Start one run; `queue_task` is the task-list task this run executes, if any."""
    global _active
    project: dict | None = None
    if request.project_id:
        project = _project_or_404(request.project_id)
        if not _is_coding(project) and request.workspace:
            raise HTTPException(status_code=422, detail="General chat projects have no workspace")
        root = _validate_workspace(project["workspace"]) if _is_coding(project) else _chat_workspace()
    elif request.workspace:
        root = _validate_workspace(request.workspace)
    else:
        # A legacy chat without a workspace is a general conversation.
        root = _chat_workspace()
    general_chat = not _is_coding(project) and not (project is None and request.workspace)
    if _is_coding(project) and root.is_dir():
        _refresh_index(project)
    # Resolve provider and model at the start of each run and record them with the run.
    # Never silently use another provider or model if the configured one is unavailable.
    provider_id = (project.get("provider") if project else None) or DEFAULT_PROVIDER
    provider_endpoint = project.get("provider_endpoint") if project else None
    provider_auth = project.get("provider_auth") if project else None
    provider = _provider_or_422(provider_id, provider_endpoint, auth=provider_auth, credential=True)
    # Recorded with the run (L09): recovery uses it, never the project's later choice.
    provider_auth = getattr(provider, "auth_method", None)
    # Record the actually resolved endpoint, so recovery is independent of later changes to the
    # project endpoint or the global default (Ollama: REAPER_OLLAMA_URL).
    provider_endpoint = provider.base_url
    if provider_id == _LOCAL.provider_id:
        # L15: a token only when one is bound to exactly this endpoint; the run records the mode and the
        # token's non-secret reference, never the token.
        token, local_reference = _local_token(provider_endpoint)
        provider_auth = _LOCAL.token_auth if token else None
        credentials = {_LOCAL.credential_env: token} if token else {}
    else:
        credentials = _run_credentials(provider_id, provider_auth)
    available, organization, capabilities = _run_models(provider_id, provider_endpoint, provider_auth, credentials)
    # The account the run is bound to: the ChatGPT account, or the API key's organization (v1.2.4).
    provider_account = _chatgpt_account() if provider_auth == "chatgpt" else organization
    if provider_id == _LOCAL.provider_id:
        provider_account = local_reference
    default = "qwen3.6:35b"
    model = project["model"] if project else request.model or default
    if model not in available:
        raise HTTPException(status_code=422, detail=f"Model not installed: {model}" if provider_id == DEFAULT_PROVIDER
                            else f"Model {model} is not available at {provider.label} ({provider_endpoint}); "
                            "nothing was started and no other provider or model is used")
    # The provider keeps its own parameters from the project (Ollama: its decision options and defaults).
    model_options = provider.model_options(project)
    _check_reported_capabilities(model, model_options, capabilities)
    project_system_prompt = project["system_prompt"] if project else ""
    run_id = uuid.uuid4().hex[:12]
    log_path = Path(tempfile.gettempdir()) / f"reaper-api-{run_id}.log"
    with _lock:
        if _active is not None:
            raise HTTPException(status_code=409, detail=f"Run {_active} is still active")
        try:
            if request.conversation_id:
                conversation = _store.get_conversation(request.conversation_id)
                if conversation is None:
                    raise HTTPException(status_code=404, detail="Unknown conversation")
            else:
                conversation = _store.create_conversation(
                    workspace=None if general_chat else str(root), model=model, title=request.task[:120],
                    project_id=request.project_id,
                )
            if request.project_id and conversation.get("project_id") != request.project_id:
                raise HTTPException(status_code=409, detail="Conversation belongs to a different or legacy project")
            prior_context = _store.relevant_context(conversation["id"])
            durable_memory = _store.relevant_memory(str(root), project_id=request.project_id)
            entry = {"run_id": run_id, "conversation_id": conversation["id"], "project_id": request.project_id,
                     "workspace": str(root), "provider": provider_id, "provider_endpoint": provider_endpoint,
                     "provider_auth": provider_auth, "provider_account": provider_account, "model": model, "model_options": model_options,
                     "project_system_prompt": project_system_prompt, "task": request.task, "timeout": request.timeout,
                     # L14: the project's run budget at start, recorded with the run (adjustable per run later).
                     "budget_usd": project.get("run_budget_usd") if project else None,
                     "status": "running",
                     "started_at": _utc(), "finished_at": None, "exit_code": None, "result": None,
                     "log_path": str(log_path)}
            _store.create_run(entry)
            _store.add_message(conversation["id"], role="user", content=request.task, run_id=run_id)
        except StorageError as exc:
            raise _storage_failure(exc) from exc
        engine_task = request.task
        if prior_context:
            engine_task += (
                "\n\nRelevant prior conversation context follows. It is limited to user intent and "
                "observed prior run records; re-check repository facts before relying on it.\n" + prior_context
            )
        if durable_memory:
            engine_task += (
                "\n\nRelevant durable memory follows. User decisions and observed results are advisory; "
                "re-check repository facts before relying on them.\n" + durable_memory
            )
        # The supervisor ends the engine when this API process ends, even when it is killed (L14 pre-check):
        # an orphaned engine would keep calling (and paying) the provider outside any control.
        cmd = [sys.executable, "-u", "-m", "reaper_ai.supervisor", "--workspace", str(root),
               "--task", engine_task, "--timeout", str(request.timeout), "--parent-pid", str(os.getpid())]
        try:
            with log_path.open("wb") as output:
                env = _engine_environment(provider_id, provider_endpoint, model, model_options, provider_auth,
                                          provider_account, credentials)
                env["REAPER_PROJECT_SYSTEM_PROMPT"] = project_system_prompt
                env["REAPER_API_RUN_ID"] = run_id
                env.update(_task_mode_environment(request.task, request.project_id, queue_task))
                if _is_coding(project):
                    # The repository index exists only for coding projects.
                    env["REAPER_PROJECT_ID"] = request.project_id
                _mcp_environment(env, project)
                env["PYTHONUNBUFFERED"] = "1"
                env["PYTHONUTF8"] = "1"
                env["PYTHONIOENCODING"] = "utf-8:backslashreplace"
                proc = subprocess.Popen(cmd, cwd=str(Path(__file__).resolve().parents[2]),
                                        stdout=output, stderr=subprocess.STDOUT, env=env)
        except OSError as exc:
            try:
                _store.complete_run(run_id, status="failed", finished_at=_utc(), exit_code=None,
                                    result={"status": "failed", "reason": f"Supervisor could not start: {exc}"})
            except StorageError:
                pass
            raise HTTPException(status_code=500, detail=f"Supervisor could not start: {exc}") from exc
        _runs[run_id] = entry
        _procs[run_id] = proc
        _active = run_id
    threading.Thread(target=_watch, args=(run_id, proc), daemon=True).start()
    return _public(_runs[run_id])


@app.get("/runs/active")
def get_active_run():
    with _lock:
        entry = _runs.get(_active) if _active else None
        return {"run": _public(entry) if entry is not None else None}


@app.get("/runs/{run_id}")
def get_run(run_id: str):
    return _public(_entry(run_id))


def _recovery_record(run_id: str) -> tuple[dict, dict | None, bool, str]:
    entry = _entry(run_id)
    try:
        checkpoint = _store.get_checkpoint(run_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    # L14: a run stopped by its cost budget resumes after the budget was adjusted or disabled.
    allowed = {"interrupted", "cancelled", "timed_out", "budget_exceeded"}
    if entry["status"] not in allowed:
        return entry, checkpoint, False, f"Run status {entry['status']} cannot be resumed"
    # An earlier attempt must not be continued once its conversation has moved on.
    if entry.get("conversation_id"):
        try:
            runs = _store.conversation_runs(entry["conversation_id"])
        except StorageError as exc:
            raise _storage_failure(exc) from exc
        if runs and runs[-1]["run_id"] != run_id:
            return entry, checkpoint, False, f"A newer run ({runs[-1]['run_id']}) exists in this conversation"
    if checkpoint is None:
        return entry, None, False, "No checkpoint was recorded before interruption"
    if not checkpoint.get("valid"):
        return entry, checkpoint, False, str(checkpoint.get("invalid_reason") or "Checkpoint is invalid")
    state = checkpoint.get("state")
    valid_stages = {"agent_prepare", "agent_decide", "agent_execute", "agent_observe"}
    if not isinstance(state, dict) or state.get("workspace") != entry["workspace"]:
        try:
            _store.invalidate_checkpoint(run_id, "Checkpoint workspace does not match the run")
        except StorageError as exc:
            raise _storage_failure(exc) from exc
        return entry, checkpoint, False, "Checkpoint workspace does not match the run"
    if checkpoint.get("next_stage") not in valid_stages:
        try:
            _store.invalidate_checkpoint(run_id, "Checkpoint has an unsupported next stage")
        except StorageError as exc:
            raise _storage_failure(exc) from exc
        return entry, checkpoint, False, "Checkpoint belongs to the retired static pipeline or has an unsupported next stage"
    return entry, checkpoint, True, "Explicit user action can resume at the next stage"


@app.get("/runs/{run_id}/usage")
def get_run_usage(run_id: str):
    """L08: every provider call of a run (all processes and recoveries) and their aggregated usage."""
    entry = _entry(run_id)
    try:
        summary = _store.usage_summary(run_id=run_id, group_by=_USAGE_GROUPS)
        calls = _store.list_provider_calls(run_id)
        budget = _store.budget_status(run_id=run_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    for call in calls:
        call["price"] = _store._decoded(call.pop("price_json", None))
    return {"run_id": run_id, "status": entry["status"], **summary, "budget": budget, "call_records": calls}


class BudgetRequest(BaseModel):
    """USD amounts as decimal strings (``"5.00"``); null or "" disables the budget (L14)."""
    budget_usd: str | int | None = None


class ProjectBudgetRequest(BaseModel):
    run_budget_usd: str | int | None = None
    project_budget_usd: str | int | None = None


def _budget_value(value: Any, field: str) -> str | None:
    try:
        return pricing.budget_amount(value, field)
    except pricing.PricingError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.put("/runs/{run_id}/budget")
def set_run_budget(run_id: str, request: BudgetRequest):
    """L14: adjust or disable one run's budget, e.g. before resuming a run stopped by its budget.

    Already used and reserved amounts stay counted; a resume never resets the run budget.
    """
    entry = _entry(run_id)
    if entry["status"] in ("running", "cancelling"):
        raise HTTPException(status_code=409, detail="The budget of a running run cannot be changed")
    budget = _budget_value(request.budget_usd, "budget_usd")
    try:
        _store.set_run_budget(run_id, budget)
        status = _store.budget_status(run_id=run_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    with _lock:
        if run_id in _runs:
            _runs[run_id]["budget_usd"] = budget
    return {"run_id": run_id, "budget_usd": budget, **status}


@app.get("/projects/{project_id}/budget")
def get_project_budget(project_id: str):
    project = _project_or_404(project_id)
    try:
        status = _store.budget_status(project_id=project_id)
        changes = _store.list_budget_changes(project_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    return {"project_id": project_id, "run_budget_usd": project.get("run_budget_usd"),
            "project_budget_usd": project.get("project_budget_usd"),
            "project_budget_since": project.get("project_budget_since"), **status, "changes": changes}


@app.put("/projects/{project_id}/budget")
def set_project_budget(project_id: str, request: ProjectBudgetRequest):
    """L14: optional run budget (for each new run) and cumulative project budget; both disabled by default.

    Enabling the project budget starts its scope now; earlier costs stay visible but are not counted.
    """
    _project_or_404(project_id)
    run_budget = _budget_value(request.run_budget_usd, "run_budget_usd")
    project_budget = _budget_value(request.project_budget_usd, "project_budget_usd")
    try:
        _store.set_project_budget(project_id, run_budget_usd=run_budget, project_budget_usd=project_budget)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    return get_project_budget(project_id)


@app.get("/prices")
def get_prices():
    """L14: the effective local model prices (official list prices of a release, replaced by local entries)."""
    try:
        return pricing.price_list()
    except pricing.PricingError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


class LocalPricesRequest(BaseModel):
    prices: list[dict[str, Any]] = Field(default_factory=list, max_length=500)


@app.put("/prices/local")
def set_local_prices(request: LocalPricesRequest):
    """Replace the user's local price entries; applies from the next provider call, never to recorded costs."""
    try:
        pricing.save_local_prices(request.prices)
        return pricing.price_list()
    except pricing.PricingError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/runs/{run_id}/recovery")
def get_recovery(run_id: str):
    entry, checkpoint, can_resume, reason = _recovery_record(run_id)
    summary = None
    if checkpoint is not None:
        summary = {key: checkpoint.get(key) for key in
                   ("format_version", "stage", "next_stage", "saved_at", "valid", "invalid_reason")}
    return {"run_id": run_id, "status": entry["status"], "can_resume": can_resume,
            "reason": reason, "checkpoint": summary}


@app.post("/runs/{run_id}/resume", status_code=202)
def resume_run(run_id: str):
    global _active
    entry, checkpoint, can_resume, reason = _recovery_record(run_id)
    if not can_resume:
        raise HTTPException(status_code=409, detail=f"Recovery is unavailable: {reason}")
    root = _validate_workspace(entry["workspace"])
    # Recovery uses the run's recorded provider configuration, never the project's current one.
    provider_id = entry.get("provider") or DEFAULT_PROVIDER
    # Historical OpenAI runs without a recorded method used an API key (persistence normalizes it).
    provider_auth = entry.get("provider_auth")
    provider = _provider_or_422(provider_id, entry.get("provider_endpoint"), auth=provider_auth, credential=True,
                                account=entry.get("provider_account"))
    if provider_id == _LOCAL.provider_id:
        credentials = _local_run_credentials(entry)
    else:
        credentials = _run_credentials(provider_id, provider_auth)
    available, organization, capabilities = _run_models(provider_id, entry.get("provider_endpoint"), provider_auth,
                                                        credentials)
    _check_run_organization(entry, organization)
    if entry["model"] not in available:
        raise HTTPException(status_code=422, detail=f"Model not installed: {entry['model']}" if provider_id ==
                            DEFAULT_PROVIDER else f"Model {entry['model']} is no longer available at the run's endpoint "
                            f"{entry.get('provider_endpoint')}; the checkpoint is kept and no other model or "
                            "provider is used")
    model_options = provider.model_options(entry.get("model_options"))
    _check_reported_capabilities(entry["model"], model_options, capabilities)
    try:
        project = _store.get_project(entry["project_id"]) if entry.get("project_id") else None
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    log_path = Path(tempfile.gettempdir()) / f"reaper-api-{run_id}-recovery.log"
    cmd = [sys.executable, "-u", "-m", "reaper_ai.supervisor", "--workspace", str(root),
           "--task", entry["task"], "--timeout", str(entry["timeout"]), "--parent-pid", str(os.getpid())]
    with _lock:
        if _active is not None:
            raise HTTPException(status_code=409, detail=f"Run {_active} is still active")
        try:
            _store.resume_run(run_id)
            with log_path.open("wb") as output:
                env = _engine_environment(provider_id, entry.get("provider_endpoint"), entry["model"], model_options,
                                          provider_auth, entry.get("provider_account"), credentials)
                env["REAPER_PROJECT_SYSTEM_PROMPT"] = entry.get("project_system_prompt") or ""
                env.update(_task_mode_environment(entry["task"], entry.get("project_id"),
                                                  _store.task_for_run(run_id)))
                env["REAPER_API_RUN_ID"] = run_id
                if entry.get("project_id"):
                    if project is None or _is_coding(project):
                        env["REAPER_PROJECT_ID"] = entry["project_id"]
                    # A deleted project keeps no MCP selection, so it gets no MCP servers.
                    _mcp_environment(env, project or {"mcp_servers": []})
                else:
                    _mcp_environment(env, None)
                env["REAPER_RESUME"] = "1"
                env["PYTHONUNBUFFERED"] = "1"
                env["PYTHONUTF8"] = "1"
                env["PYTHONIOENCODING"] = "utf-8:backslashreplace"
                proc = subprocess.Popen(cmd, cwd=str(Path(__file__).resolve().parents[2]),
                                        stdout=output, stderr=subprocess.STDOUT, env=env)
        except OSError as exc:
            try:
                _store.update_run_status(run_id, "interrupted")
            except StorageError:
                pass
            raise HTTPException(status_code=500, detail=f"Recovery supervisor could not start: {exc}") from exc
        entry.update({"workspace": str(root), "status": "running", "finished_at": None, "exit_code": None,
                      "result": None, "log_path": str(log_path), "recovery_checkpoint": checkpoint["saved_at"]})
        _runs[run_id] = entry
        _procs[run_id] = proc
        _active = run_id
    threading.Thread(target=_watch, args=(run_id, proc), daemon=True).start()
    return _public(entry)


@app.get("/runs/{run_id}/log")
def get_log(run_id: str):
    entry = _entry(run_id)
    path = entry.get("log_path")
    if not path:
        return {"run_id": run_id, "log": "", "truncated": False,
                "notice": "Raw supervisor logs are not retained after an API restart; use structured events and result."}
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - _MAX_LOG))
            output = f.read().decode("utf-8", "replace")
    except OSError:
        output = ""
    return {"run_id": run_id, "log": output, "truncated": size > _MAX_LOG if output else False}


@app.post("/runs/{run_id}/cancel", status_code=202)
def cancel_run(run_id: str):
    with _lock:
        if run_id not in _runs:
            # A stored run is historical; only a live in-memory process is cancellable.
            try:
                stored = _store.get_run(run_id)
            except StorageError as exc:
                raise _storage_failure(exc) from exc
            if stored is None:
                raise HTTPException(status_code=404, detail="Unknown run")
            raise HTTPException(status_code=409, detail="Run is no longer active")
        entry = _runs[run_id]
        proc = _procs.get(run_id)
        if proc is None or proc.poll() is not None:
            raise HTTPException(status_code=409, detail="Run is no longer active")
        if entry["status"] == "cancelling":
            return {"run_id": run_id, "status": "cancelling"}
        entry["status"] = "cancelling"
        try:
            _store.update_run_status(run_id, "cancelling")
        except StorageError as exc:
            entry["storage_error"] = str(exc)
    try:
        if _is_windows():
            # Closing the supervisor's Job Object terminates its child tree.
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/F", "/T"],
                           capture_output=True, timeout=15, check=False)
        else:
            # The POSIX supervisor handles SIGTERM, then terminates the engine
            # session and every process in that session before it exits.
            os.kill(proc.pid, signal.SIGTERM)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise HTTPException(status_code=500, detail=f"Cancellation failed: {exc}") from exc
    return {"run_id": run_id, "status": "cancelling"}


# Sequential task list of a coding project. A task is an ordinary run in its own
# conversation; the end of one task's run (in _watch) starts the next open task
# while the queue is running. A failed task halts the queue until the user
# resumes it, through checkpoint recovery when the run allows it.
_queue_lock = threading.RLock()


class TaskCreateRequest(BaseModel):
    title: str = Field(default="", max_length=200)
    prompt: str = Field(min_length=1, max_length=20_000)
    timeout: int = Field(default=660, ge=1, le=3600)


class TaskUpdateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    prompt: str | None = Field(default=None, min_length=1, max_length=20_000)
    timeout: int | None = Field(default=None, ge=1, le=3600)


class TaskOrderRequest(BaseModel):
    task_ids: list[str] = Field(max_length=1_000)


def _task_attempts(task: dict) -> list[dict]:
    """Every attempt of a task, oldest first: a retry or an edited prompt starts a new
    run in the task's own conversation, and recovery continues the same run."""
    runs = _store.conversation_runs(task["conversation_id"]) if task["conversation_id"] else []
    if task["run_id"] and all(run["run_id"] != task["run_id"] for run in runs):
        stored = _store.get_run(task["run_id"])
        if stored:
            runs.append({key: stored.get(key) for key in ("run_id", "status", "started_at", "finished_at")})
    for number, run in enumerate(runs, start=1):
        run.update(attempt=number, current=run["run_id"] == task["run_id"])
    return runs


def _with_attempts(task: dict) -> dict:
    return {**task, "attempts": _task_attempts(task)}


def _task_queue(project_id: str) -> dict:
    try:
        tasks = [_with_attempts(task) for task in _store.list_tasks(project_id)]
        state = _store.task_queue_state(project_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    active = next((task for task in tasks if task["status"] == "running"), None)
    with _lock:
        live = _runs.get(_active) if _active else None
    planning = live is not None and live.get("project_id") == project_id and _is_planning_task(live.get("task"))
    return {"project_id": project_id, "state": state, "tasks": tasks,
            "active_task_id": active["task_id"] if active else None,
            "planning_run_id": live["run_id"] if planning else None,
            "completed": sum(task["status"] == "completed" for task in tasks), "total": len(tasks)}


def _task_or_404(project_id: str, task_id: str) -> dict:
    try:
        task = _store.get_task(task_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    if task is None or task["project_id"] != project_id:
        raise HTTPException(status_code=404, detail="Unknown task")
    return task


def _next_task(project_id: str) -> dict | None:
    """Tasks run in list order; completed tasks are never executed again."""
    return next((task for task in _store.list_tasks(project_id) if task["status"] != "completed"), None)


def _launch_task(project: dict, task: dict) -> None:
    """Start one task as a normal run in its own conversation, or recover its interrupted run."""
    try:
        recoverable = bool(task["run_id"]) and _recovery_record(task["run_id"])[2]
    except HTTPException:
        recoverable = False
    try:
        if recoverable:
            run = resume_run(task["run_id"])
        else:
            conversation_id = task["conversation_id"]
            if conversation_id is None or _store.get_conversation(conversation_id) is None:
                conversation_id = _store.create_conversation(
                    workspace=project["workspace"], model=project["model"], title=task["title"],
                    project_id=project["project_id"])["id"]
            run = _start_run(StartRequest(project_id=project["project_id"], task=task["prompt"],
                                          timeout=task["timeout_seconds"], conversation_id=conversation_id),
                             queue_task=task)
        _store.update_task(task["task_id"], status="running", run_id=run["run_id"],
                           conversation_id=run["conversation_id"], error=None)
    except HTTPException as exc:
        _store.set_task_queue_state(project["project_id"], "stopped")
        if exc.status_code != 409:
            _store.update_task(task["task_id"], status="failed", error=f"Task could not start: {exc.detail}")
        raise
    except StorageError as exc:
        _store.set_task_queue_state(project["project_id"], "stopped")
        raise _storage_failure(exc) from exc


def _advance_queue(project_id: str, *, retry_failed: bool = False) -> None:
    with _queue_lock:
        if _store.task_queue_state(project_id) != "running":
            return
        task = _next_task(project_id)
        if task is None:
            _store.set_task_queue_state(project_id, "stopped")
            return
        if task["status"] == "running":
            return
        if task["status"] == "failed" and not retry_failed:
            _store.set_task_queue_state(project_id, "stopped")
            raise HTTPException(status_code=409, detail="A failed task blocks the list; resume it first")
        project = _store.get_project(project_id)
        if not _is_coding(project):
            _store.set_task_queue_state(project_id, "stopped")
            return
        _launch_task(project, task)


def _finish_task(entry: dict) -> None:
    """Record the run outcome on its task, then continue or halt the task list."""
    with _queue_lock:
        try:
            if _is_planning_task(entry.get("task")):
                _apply_task_plan(entry)
                return
            task = _store.task_for_run(entry["run_id"])
            if task is None or task["status"] != "running":
                return
            if entry["status"] == "completed":
                _store.update_task(task["task_id"], status="completed", error=None)
                _apply_task_updates(entry, task)
            else:
                reason = entry["result"].get("reason") if isinstance(entry.get("result"), dict) else None
                _store.update_task(task["task_id"], status="failed",
                                   error=f"Run {entry['run_id']} ended with status {entry['status']}"
                                         + (f": {str(reason)[:500]}" if reason else ""))
                _store.set_task_queue_state(task["project_id"], "stopped")
                return
            _advance_queue(task["project_id"])
        except (HTTPException, StorageError) as exc:
            # The failed task and the halted queue are already recorded.
            entry["task_error"] = str(getattr(exc, "detail", exc))


def _start_queue(project_id: str, *, retry_failed: bool) -> dict:
    _coding_project_or_409(project_id)
    try:
        _store.set_task_queue_state(project_id, "running")
        _advance_queue(project_id, retry_failed=retry_failed)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    return _task_queue(project_id)


# Task planning is a capability of the ordinary Sentinel run, not a separate engine:
# a planning run is an ordinary run whose final report carries a task list, and a
# task run of the running list may propose changes to the open tasks after it. Only
# open tasks that never ran can change; completed tasks and run history stay as they are.
_PLAN_HEADER = "Sentinel task planning: plan the development goal below as an ordered task list for this project. Write all task titles, prompts and verification steps in the language of the goal."
_PLAN_GOAL = "\n\nGoal:\n"


class TaskPlanRequest(BaseModel):
    goal: str = Field(min_length=1, max_length=4_000)


def _is_planning_task(text: object) -> bool:
    return isinstance(text, str) and text.startswith(_PLAN_HEADER)


def _editable_tasks(project_id: str, current_task_id: str | None) -> list[dict]:
    """Open tasks without any run: the only tasks Sentinel may change during the list."""
    return [task for task in _store.list_tasks(project_id)
            if task["status"] == "open" and not task["run_id"] and not task["conversation_id"]
            and task["task_id"] != current_task_id]


def _task_mode_environment(text: str, project_id: str | None, queue_task: dict | None) -> dict[str, str]:
    """Select Sentinel's task mode for one run: plan a goal, or execute a task of the running list."""
    env = {"REAPER_TASK_MODE": "", "REAPER_OPEN_TASKS": ""}
    if _is_planning_task(text):
        env["REAPER_TASK_MODE"] = "plan"
    elif project_id and queue_task and _store.task_queue_state(project_id) == "running":
        env["REAPER_TASK_MODE"] = "queue"
        env["REAPER_OPEN_TASKS"] = json.dumps(
            [{key: task[key] for key in ("task_id", "title", "prompt")}
             for task in _editable_tasks(project_id, queue_task["task_id"])], ensure_ascii=False)
    return env


def _task_note(entry: dict, text: str) -> None:
    if entry.get("conversation_id"):
        _store.add_message(entry["conversation_id"], role="assistant", content=text, run_id=entry["run_id"])


def _apply_task_plan(entry: dict) -> None:
    """Append the tasks of a finished planning run as open tasks; nothing starts automatically."""
    result = entry.get("result")
    plan = result.get("task_plan") if isinstance(result, dict) else None
    if not entry.get("project_id") or not isinstance(plan, list):
        return
    goal = entry["task"].split(_PLAN_GOAL, 1)[-1].strip()
    titles = []
    for item in plan[:20]:
        if isinstance(item, dict) and isinstance(item.get("prompt"), str) and item["prompt"].strip():
            prompt = f"{item['prompt'].strip()}\n\nOverall goal: {goal}"[:20_000]
            titles.append(_store.create_task(entry["project_id"], title=str(item.get("title") or ""),
                                             prompt=prompt)["title"])
    if titles:
        _task_note(entry, f"Sentinel added {len(titles)} open tasks to the task list: "
                          + "; ".join(f"{number}. {title}" for number, title in enumerate(titles, start=1)))


def _apply_task_updates(entry: dict, task: dict) -> None:
    """Apply the open-task changes a completed task run proposed, limited to editable tasks."""
    result = entry.get("result")
    updates = result.get("task_updates") if isinstance(result, dict) else None
    if not isinstance(updates, list) or not updates:
        return
    project_id = task["project_id"]
    notes = []
    for update in updates[:20]:
        if not isinstance(update, dict):
            continue
        editable = {item["task_id"]: item for item in _editable_tasks(project_id, task["task_id"])}
        op, target = update.get("op"), editable.get(update.get("task_id"))
        if op == "update" and target:
            changes = {key: update[key][:200 if key == "title" else 20_000] for key in ("title", "prompt")
                       if isinstance(update.get(key), str) and update[key].strip()}
            if changes:
                _store.update_task(target["task_id"], **changes)
                notes.append(f"updated \"{changes.get('title', target['title'])}\"")
        elif op == "delete" and target:
            _store.delete_task(target["task_id"])
            notes.append(f"removed \"{target['title']}\"")
        elif op == "add" and isinstance(update.get("prompt"), str) and update["prompt"].strip():
            added = _store.create_task(project_id, title=str(update.get("title") or ""),
                                       prompt=update["prompt"].strip()[:20_000])
            before = editable.get(update.get("before_task_id"))
            if before:
                order = [item["task_id"] for item in _store.list_tasks(project_id) if item["task_id"] != added["task_id"]]
                order.insert(order.index(before["task_id"]), added["task_id"])
                _store.reorder_tasks(project_id, order)
            notes.append(f"added \"{added['title']}\"" + (f" before \"{before['title']}\"" if before else ""))
    if notes:
        _task_note(entry, "Sentinel adjusted the open tasks: " + "; ".join(notes) + ".")


@app.post("/projects/{project_id}/tasks/plan", status_code=202)
def plan_tasks(project_id: str, request: TaskPlanRequest):
    """Start a Sentinel run that turns a goal into open tasks of this project."""
    project = _coding_project_or_409(project_id)
    goal = request.goal.strip()
    if not goal:
        raise HTTPException(status_code=422, detail="Describe the development goal")
    with _lock:
        if _active is not None:
            raise HTTPException(status_code=409, detail=f"Run {_active} is still active")
    try:
        if _store.task_queue_state(project_id) == "running":
            raise HTTPException(status_code=409, detail="Pause the task list before planning")
        conversation = _store.create_conversation(workspace=project["workspace"], model=project["model"],
                                                  title=f"Plan: {goal[:110]}", project_id=project_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    return _start_run(StartRequest(project_id=project_id, task=f"{_PLAN_HEADER}{_PLAN_GOAL}{goal}",
                                   timeout=600, conversation_id=conversation["id"]))


@app.get("/projects/{project_id}/tasks")
def list_tasks(project_id: str):
    _coding_project_or_409(project_id)
    return _task_queue(project_id)


@app.post("/projects/{project_id}/tasks", status_code=201)
def create_task(project_id: str, request: TaskCreateRequest):
    _coding_project_or_409(project_id)
    try:
        return _store.create_task(project_id, title=request.title, prompt=request.prompt, timeout=request.timeout)
    except StorageError as exc:
        raise _storage_failure(exc) from exc


@app.patch("/projects/{project_id}/tasks/{task_id}")
def update_task(project_id: str, task_id: str, request: TaskUpdateRequest):
    task = _task_or_404(project_id, task_id)
    if task["status"] in {"running", "completed"}:
        raise HTTPException(status_code=409, detail=f"A {task['status']} task cannot be edited")
    changes = request.model_dump(exclude_unset=True, exclude_none=True)
    if "timeout" in changes:
        changes["timeout_seconds"] = changes.pop("timeout")
    if task["status"] == "failed" and "prompt" in changes:
        # A changed assignment starts as a fresh run instead of recovering the old one.
        changes.update(status="open", run_id=None, error=None)
    try:
        return _store.update_task(task_id, **changes)
    except StorageError as exc:
        raise _storage_failure(exc) from exc


@app.delete("/projects/{project_id}/tasks/{task_id}", status_code=204)
def delete_task(project_id: str, task_id: str):
    task = _task_or_404(project_id, task_id)
    if task["status"] == "running":
        raise HTTPException(status_code=409, detail="A running task cannot be deleted")
    try:
        _store.delete_task(task_id)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    return Response(status_code=204)


@app.post("/projects/{project_id}/tasks/order")
def order_tasks(project_id: str, request: TaskOrderRequest):
    _coding_project_or_409(project_id)
    current = _task_queue(project_id)["tasks"]
    if sorted(request.task_ids) != sorted(task["task_id"] for task in current):
        raise HTTPException(status_code=422, detail="task_ids must list every task of the project once")
    try:
        _store.reorder_tasks(project_id, request.task_ids)
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    return _task_queue(project_id)


@app.post("/projects/{project_id}/tasks/start")
def start_tasks(project_id: str):
    return _start_queue(project_id, retry_failed=False)


@app.post("/projects/{project_id}/tasks/resume")
def resume_tasks(project_id: str):
    return _start_queue(project_id, retry_failed=True)


@app.post("/projects/{project_id}/tasks/pause")
def pause_tasks(project_id: str):
    """Halt after the running task; the existing cancel action stops a run immediately."""
    _coding_project_or_409(project_id)
    try:
        _store.set_task_queue_state(project_id, "stopped")
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    return _task_queue(project_id)


# Files a task's run wrote, for the Diff tab. The only source is the run's recorded
# write_file/apply_patch observations (path and content hash before/after): the
# result of a finished run, else the checkpoint of a running or aborted one. Shell
# and MCP tools record no file changes, so their effects cannot be attributed.
def _run_writes(run_id: str) -> tuple[dict[str, dict], list[str], str]:
    entry = _entry(run_id)
    result = entry.get("result") if isinstance(entry.get("result"), dict) else {}
    observations, source = result.get("checks"), "result"
    if not isinstance(observations, list) or not observations:
        try:
            checkpoint = _store.get_checkpoint(run_id)
        except StorageError as exc:
            raise _storage_failure(exc) from exc
        state = (checkpoint or {}).get("state")
        agent = state.get("agent") if isinstance(state, dict) else None
        observations = agent.get("observations") if isinstance(agent, dict) else None
        source = "checkpoint" if isinstance(observations, list) else "none"
    files: dict[str, dict] = {}
    untracked_tools: set[str] = set()
    for observation in observations if isinstance(observations, list) else []:
        if not isinstance(observation, dict):
            continue
        action = observation.get("action") if isinstance(observation.get("action"), dict) else {}
        outcome = observation.get("result") if isinstance(observation.get("result"), dict) else {}
        tool = action.get("tool")
        if isinstance(tool, str) and (tool == "shell" or tool.startswith("mcp:")) and outcome.get("ok"):
            untracked_tools.add(tool)
        for change in outcome.get("changes") or []:
            if not isinstance(change, dict) or not isinstance(change.get("path"), str):
                continue
            item = files.setdefault(change["path"], {"path": change["path"], "writes": 0,
                                                     "before_hash": change.get("before_hash")})
            item["writes"] += 1
            item["after_hash"] = change.get("after_hash")
    return files, sorted(untracked_tools), source


def _task_run_ids(task: dict) -> list[str]:
    return [attempt["run_id"] for attempt in task["attempts"]]


def _task_writes(run_ids: list[str]) -> tuple[dict[str, dict], list[str], list[dict]]:
    """Merge the writes of all attempts: the first recorded hash before, the last after."""
    files: dict[str, dict] = {}
    untracked_tools: set[str] = set()
    attempts = []
    for number, run_id in enumerate(run_ids, start=1):
        run_files, run_tools, source = _run_writes(run_id)
        entry = _entry(run_id)
        attempts.append({"attempt": number, "run_id": run_id, "status": entry.get("status"),
                         "started_at": entry.get("started_at"), "source": source, "files": sorted(run_files)})
        untracked_tools.update(run_tools)
        for path, written in run_files.items():
            item = files.get(path)
            if item is None:
                files[path] = {**written, "attempts": [number], "changed_between_attempts": False}
                continue
            # Someone edited the file between two attempts: the diff mixes that edit in.
            if written["before_hash"] != item["after_hash"]:
                item["changed_between_attempts"] = True
            item["writes"] += written["writes"]
            item["after_hash"] = written["after_hash"]
            item["attempts"].append(number)
    return files, sorted(untracked_tools), attempts


@app.get("/projects/{project_id}/tasks/{task_id}/changes")
def get_task_changes(project_id: str, task_id: str):
    """Attribute working-tree files to one task without a separate change history.

    All attempts of the task count. A file counts as the task's state only while its
    content hash still equals the hash the task's last write produced; later edits,
    edits between attempts and files that other tasks also wrote are reported, never
    silently attributed.
    """
    project = _coding_project_or_409(project_id)
    try:
        task = _with_attempts(_task_or_404(project_id, task_id))
    except StorageError as exc:
        raise _storage_failure(exc) from exc
    run_ids = _task_run_ids(task)
    if not run_ids:
        return {"task_id": task_id, "run_id": None, "status": task["status"], "files": [],
                "untracked_tools": [], "source": "none", "attempts": []}
    files, untracked_tools, attempts = _task_writes(run_ids)
    others: dict[str, list[str]] = {}
    for other in _task_queue(project_id)["tasks"]:
        if other["task_id"] == task_id:
            continue
        try:
            other_files = _task_writes(_task_run_ids(other))[0]
        except HTTPException:
            continue
        for path in other_files.keys() & files.keys():
            others.setdefault(path, []).append(other["title"])
    changes = tools.git_changes(project["workspace"], "worktree", untracked=True)
    pending = {item["path"] for item in changes.get("files", [])} if changes.get("ok") else set()
    # Git lists repository-relative paths; run paths are relative to the workspace.
    prefix = ""
    if changes.get("root"):
        try:
            prefix = Path(project["workspace"]).resolve().relative_to(Path(changes["root"]).resolve()).as_posix()
        except ValueError:
            prefix = ""
        prefix = "" if prefix == "." else prefix + "/" if prefix else ""
    for path, item in files.items():
        try:
            current = tools._sha256(tools._file(project["workspace"], path).read_text(encoding="utf-8"))
        except FileNotFoundError:
            current = None
        except (OSError, UnicodeError, ValueError):
            current = ""
        item["state"] = ("missing" if current is None else "as_left" if current == item["after_hash"]
                         else "changed_since")
        item["diff_path"] = prefix + path
        item["pending"] = item["diff_path"] in pending
        item["other_tasks"] = others.get(path, [])
    return {"task_id": task_id, "run_id": run_ids[-1], "status": task["status"], "source": attempts[-1]["source"],
            "attempts": attempts, "files": sorted(files.values(), key=lambda item: item["path"]),
            "untracked_tools": untracked_tools, "git": bool(changes.get("git"))}


# REAPER-AI A03 STRUCTURED EVENTS
# Stream only REAPER_EVENT JSON records generated by the engine, never
# infer progress from human-readable stdout/stderr. One reader per client;
# replay from the beginning is intentional for reconnecting local UI clients.
# A finished run replays its persisted events; a running run streams the events
# persisted by earlier (recovered) processes, then its live log. Both use the
# same sequence numbers and end with the same authoritative terminal event.
def _sse(sequence: int, event_type: str, payload: dict) -> str:
    return f"id: {sequence}\nevent: {event_type}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


@app.get("/runs/{run_id}/events")
async def stream_events(run_id: str, request: Request):
    entry = _entry(run_id)
    with _lock:
        # Read under the lock so a finishing run cannot persist this process's events in between.
        live = bool(entry.get("log_path")) and (entry.get("finished_at") is None or "storage_error" in entry)
        try:
            events = _store.list_events(run_id) if not entry.get("storage_error") else []
        except StorageError as exc:
            raise _storage_failure(exc) from exc

    def stored():
        for item in events:
            payload = item["payload"] if isinstance(item["payload"], dict) else {"payload": item["payload"]}
            payload["api_run_id"] = run_id
            yield _sse(item["sequence"], item["event_type"], payload)

    if not live:
        async def replay():
            for message in stored():
                yield message

        return StreamingResponse(replay(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
    path = Path(entry["log_path"])

    async def stream():
        for message in stored():
            yield message
        offset = 0
        pending = b""
        engine_status = None
        sequence = events[-1]["sequence"] if events else 0
        while True:
            if await request.is_disconnected():
                break
            # Do not hold the lock while accessing disk or yielding to clients.
            try:
                with path.open("rb") as f:
                    f.seek(offset)
                    chunk = f.read(64_000)
                    offset = f.tell()
            except OSError:
                chunk = b""
            if chunk:
                pending += chunk
                # Cap a malformed or enormous partial line.
                if len(pending) > 256_000:
                    pending = pending[-256_000:]
                while b"\n" in pending:
                    raw, pending = pending.split(b"\n", 1)
                    event = _parse_event(raw.decode("utf-8", "replace").strip())
                    if event is None:
                        continue
                    sequence += 1
                    if event["type"] == "run_completed":
                        engine_status = event.get("status")
                    # API run_id is authoritative for run lookup; engine has its own provenance ID.
                    event["api_run_id"] = run_id
                    yield _sse(sequence, event["type"], event)
            with _lock:
                run = dict(_runs.get(run_id, entry))
            if run["finished_at"] is not None and not chunk:
                terminal = _terminal_event(run, engine_status)
                if terminal is not None:
                    yield _sse(sequence + 1, "run_completed", terminal)
                break
            if not chunk:
                yield ": waiting\n\n"
                await asyncio.sleep(0.5)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

# REAPER-AI M4/U01 STATIC UI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

_UI_DIR = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=str(_UI_DIR)), name="static")

@app.get("/", include_in_schema=False)
def ui_index():
    return FileResponse(_UI_DIR / "index.html")

# REAPER-AI M4/U02: bounded, read-only Git diff for finished runs.
@app.get("/runs/{run_id}/diff")
def get_run_diff(run_id: str):
    entry = _entry(run_id)
    if entry["finished_at"] is None:
        raise HTTPException(status_code=409, detail="Run not finished")
    root = Path(entry["workspace"])
    result = entry.get("result") or {}
    paths = result.get("changed_files") or []
    if not isinstance(paths, list) or not paths:
        return {"run_id": run_id, "diff": "", "notice": "No recorded changed files."}
    if not all(isinstance(path, str) and path and not Path(path).is_absolute() and ".." not in Path(path).parts for path in paths):
        raise HTTPException(status_code=500, detail="Invalid paths in run result")
    try:
        proc = subprocess.run(["git", "--no-pager", "diff", "--no-ext-diff", "HEAD", "--", *paths],
                              cwd=root, capture_output=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise HTTPException(status_code=500, detail=f"Git diff unavailable: {exc}") from exc
    if proc.returncode:
        raise HTTPException(status_code=500, detail="Git diff failed")
    limit = 60000
    diff = proc.stdout[:limit].decode("utf-8", "replace")
    suffix = " (truncated)" if len(proc.stdout) > limit else ""
    return {"run_id": run_id, "diff": diff, "notice": "Live Git diff against HEAD, not an immutable snapshot; untracked files not included" + suffix}
